from __future__ import annotations

import http.client
import ipaddress
import re
import socket
import ssl
import time
from html.parser import HTMLParser
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

MAX_PDF_BYTES = 15 * 1024 * 1024
ALLOWED_HOSTS = frozenset({
    "nivoda.com", "www.nivoda.com", "app.nivoda.com",
    "api.nivoda.com", "platform.nivoda.com",
    "gia.edu", "www.gia.edu", "reportcheck.gia.edu", "disk2.gia.edu",
    "igi.org", "www.igi.org", "igi.org.cn", "www.igi.org.cn",
})
_URL = re.compile(r"https?://[^\s<>\"']+", re.I)
_SENSITIVE = re.compile(r"\b(?:ine|csf|firma|signature|passport)\b", re.I)


class DocumentDownloadError(ValueError):
    pass


def redacted_url(url: str) -> str:
    try:
        p = urlsplit(url)
        return urlunsplit((p.scheme, p.hostname or "", p.path, "", ""))
    except ValueError:
        return "[invalid URL]"


def validate_url(url: str) -> str:
    try:
        p = urlsplit(url)
        valid = (
            p.scheme == "https" and p.hostname in ALLOWED_HOSTS
            and p.username is None and p.password is None and p.port in (None, 443)
            and not re.search(r"[\x00-\x20\x7f\\]", url)
        )
    except ValueError:
        valid = False
    if not valid:
        raise DocumentDownloadError("url_not_allowed")
    if _SENSITIVE.search(unquote(p.path).replace("_", " ")):
        raise DocumentDownloadError("manual_document_only")
    return urlunsplit((p.scheme, p.netloc, p.path or "/", p.query, ""))


def validate_pdf(data: bytes, mime: str) -> None:
    if len(data) > MAX_PDF_BYTES:
        raise DocumentDownloadError("pdf_too_large")
    if mime.split(";", 1)[0].strip().lower() != "application/pdf":
        raise DocumentDownloadError("not_pdf_mime_or_login_verification")
    if not data.startswith(b"%PDF-"):
        raise DocumentDownloadError("not_pdf_signature_or_login_verification")


class _PinnedHTTPS(http.client.HTTPSConnection):
    def connect(self) -> None:
        addresses = socket.getaddrinfo(self.host, 443, type=socket.SOCK_STREAM)
        if not addresses or any(
            not ipaddress.ip_address(a[4][0]).is_global for a in addresses
        ):
            raise DocumentDownloadError("private_address")
        # Connect to the checked address, not a second DNS lookup of the hostname.
        sock = socket.create_connection((addresses[0][4][0], 443), self.timeout)
        try:
            self.sock = ssl.create_default_context().wrap_socket(sock, server_hostname=self.host)
        except Exception:
            sock.close()
            raise


def download_pdf(url: str) -> bytes:
    deadline = time.monotonic() + 45
    for _ in range(4):
        url = validate_url(url)
        p = urlsplit(url)
        conn = _PinnedHTTPS(p.hostname, timeout=min(15, max(1, deadline - time.monotonic())))
        try:
            # No shared Gmail session, OAuth headers, cookies, proxy or Referer.
            conn.request("GET", urlunsplit(("", "", p.path, p.query, "")),
                         headers={"Accept": "application/pdf", "Accept-Encoding": "identity"})
            response = conn.getresponse()
            if response.status in (301, 302, 303, 307, 308):
                location = response.getheader("Location")
                if not location:
                    raise DocumentDownloadError("redirect_without_location")
                url = validate_url(urljoin(url, location))
                continue
            if response.status != 200:
                raise DocumentDownloadError(f"http_{response.status}_manual_download_required")
            mime = response.getheader("Content-Type", "")
            if mime.split(";", 1)[0].strip().lower() != "application/pdf":
                raise DocumentDownloadError("not_pdf_mime_or_login_verification")
            length = response.getheader("Content-Length")
            if length and (not length.isdigit() or int(length) > MAX_PDF_BYTES):
                raise DocumentDownloadError("pdf_too_large_or_invalid_length")
            if response.getheader("Content-Encoding", "identity").lower() != "identity":
                raise DocumentDownloadError("encoded_response_not_supported")
            chunks, size = [], 0
            while True:
                if time.monotonic() >= deadline:
                    raise DocumentDownloadError("download_timeout")
                chunk = response.read(min(65536, MAX_PDF_BYTES + 1 - size))
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
                if size > MAX_PDF_BYTES:
                    raise DocumentDownloadError("pdf_too_large")
            data = b"".join(chunks)
            validate_pdf(data, mime)
            return data
        except DocumentDownloadError:
            raise
        except (OSError, http.client.HTTPException, ValueError):
            raise DocumentDownloadError("document_network_error") from None
        finally:
            conn.close()
    raise DocumentDownloadError("too_many_redirects")


class _PDFLinks(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[str] = []
        self.href = ""
        self.text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "a":
            self.href = dict(attrs).get("href") or ""
            self.text = []

    def handle_data(self, data: str) -> None:
        if self.href:
            self.text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self.href:
            label = " ".join(self.text)
            if ".pdf" in self.href.lower() or re.search(r"\bPDF\b", label, re.I):
                self.links.append(self.href)
            self.href = ""
            self.text = []


def html_pdf_links(html: str) -> list[str]:
    parser = _PDFLinks()
    parser.feed(html)
    return list(dict.fromkeys(parser.links))


def email_pdf_links(body: str) -> list[str]:
    explicit = re.findall(r"^PDF_LINK: (\S+)$", body, re.M)
    urls = [m.group().rstrip(").,;]") for m in _URL.finditer(body)]
    return list(dict.fromkeys(explicit + [u for u in urls if ".pdf" in u.lower()]))
