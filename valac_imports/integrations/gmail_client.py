"""Cliente Gmail. Lectura por defecto; los borradores solo con ALLOW_GMAIL_DRAFTS=1.

Nunca usa gmail.send.
"""
from __future__ import annotations

import base64
import logging
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Iterator

from valac_imports.config import Settings
from valac_imports.domain.models import Attachment, Email

log = logging.getLogger(__name__)

SCOPE_READONLY = "https://www.googleapis.com/auth/gmail.readonly"
SCOPE_COMPOSE = "https://www.googleapis.com/auth/gmail.compose"
TOKEN_URI = "https://oauth2.googleapis.com/token"

NIVODA_QUERY = "from:nivoda.com"
DEFAULT_QUERY = "from:(nivoda.com OR fedex.com) newer_than:3d"


class DraftsDisabledError(RuntimeError):
    pass


def build_service(settings: Settings):
    settings.require("Gmail OAuth", "gmail_client_id", "gmail_client_secret", "gmail_refresh_token")
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    creds = Credentials(
        token=None,
        refresh_token=settings.gmail_refresh_token,
        client_id=settings.gmail_client_id,
        client_secret=settings.gmail_client_secret,
        token_uri=TOKEN_URI,
    )
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def _b64decode(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def _walk_parts(part: dict) -> Iterator[dict]:
    yield part
    for sub in part.get("parts", []) or []:
        yield from _walk_parts(sub)


def message_to_email(msg: dict) -> Email:
    payload = msg.get("payload", {})
    headers = {h["name"].lower(): h["value"] for h in payload.get("headers", [])}
    plain, html = [], []
    attachments = []
    for part in _walk_parts(payload):
        mime = part.get("mimeType", "")
        body = part.get("body", {}) or {}
        filename = part.get("filename") or ""
        if filename:
            attachments.append(Attachment(filename=filename, mime_type=mime,
                                          attachment_id=body.get("attachmentId"),
                                          size=int(body.get("size", 0) or 0)))
        elif mime == "text/plain" and body.get("data"):
            plain.append(_b64decode(body["data"]).decode("utf-8", errors="replace"))
        elif mime == "text/html" and body.get("data"):
            html.append(_b64decode(body["data"]).decode("utf-8", errors="replace"))
    text = "\n".join(plain) if plain else _html_to_text("\n".join(html))
    if headers.get("date"):
        date = parsedate_to_datetime(headers["date"])
    else:
        date = datetime.fromtimestamp(int(msg.get("internalDate", "0")) / 1000, tz=timezone.utc)
    return Email(
        message_id=msg["id"], thread_id=msg.get("threadId", ""), sender=headers.get("from", ""),
        to=headers.get("to", ""), subject=headers.get("subject", ""), date=date, body=text,
        label_ids=tuple(msg.get("labelIds", []) or ()), attachments=tuple(attachments),
        rfc_message_id=headers.get("message-id"),
    )


def _html_to_text(html: str) -> str:
    import html as htmllib
    import re

    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", html)
    text = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|li|h\d)>", "\n", text)
    text = re.sub(r"(?i)</t[dh]>", " | ", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = htmllib.unescape(text)
    return "\n".join(re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines() if line.strip())


class GmailClient:
    def __init__(self, service, allow_drafts: bool = False):
        self._svc = service
        self._allow_drafts = allow_drafts

    @classmethod
    def from_settings(cls, settings: Settings) -> "GmailClient":
        return cls(build_service(settings), allow_drafts=settings.allow_gmail_drafts)

    def profile(self) -> dict:
        return self._svc.users().getProfile(userId="me").execute()

    def list_message_ids(self, query: str, max_results: int = 500) -> list[str]:
        ids: list[str] = []
        req = self._svc.users().messages().list(userId="me", q=query, maxResults=min(max_results, 500))
        while req is not None and len(ids) < max_results:
            resp = req.execute()
            ids.extend(m["id"] for m in resp.get("messages", []))
            req = self._svc.users().messages().list_next(req, resp)
        return ids[:max_results]

    def get_subject(self, message_id: str) -> str:
        msg = self._svc.users().messages().get(
            userId="me", id=message_id, format="metadata", metadataHeaders=["Subject"]).execute()
        for h in msg.get("payload", {}).get("headers", []):
            if h["name"].lower() == "subject":
                return h["value"]
        return ""

    def get_email(self, message_id: str) -> Email:
        msg = self._svc.users().messages().get(userId="me", id=message_id, format="full").execute()
        return message_to_email(msg)

    def get_attachment(self, message_id: str, attachment_id: str) -> bytes:
        resp = self._svc.users().messages().attachments().get(
            userId="me", messageId=message_id, id=attachment_id).execute()
        return _b64decode(resp["data"])

    def thread_messages(self, thread_id: str) -> list[Email]:
        t = self._svc.users().threads().get(userId="me", id=thread_id, format="full").execute()
        return [message_to_email(m) for m in t.get("messages", [])]

    def history_message_ids(self, start_history_id: str) -> tuple[list[str], str | None]:
        """IDs de mensajes nuevos desde start_history_id. Lanza si el historyId caducó."""
        ids, latest = [], None
        req = self._svc.users().history().list(userId="me", startHistoryId=start_history_id,
                                               historyTypes=["messageAdded"])
        while req is not None:
            resp = req.execute()
            latest = resp.get("historyId", latest)
            for h in resp.get("history", []):
                for added in h.get("messagesAdded", []):
                    ids.append(added["message"]["id"])
            req = self._svc.users().history().list_next(req, resp)
        return list(dict.fromkeys(ids)), latest

    def create_draft(self, raw_mime: bytes, thread_id: str | None) -> dict:
        if not self._allow_drafts:
            raise DraftsDisabledError("ALLOW_GMAIL_DRAFTS no está activo: el borrador no se creó.")
        body: dict = {"message": {"raw": base64.urlsafe_b64encode(raw_mime).decode()}}
        if thread_id:
            body["message"]["threadId"] = thread_id
        return self._svc.users().drafts().create(userId="me", body=body).execute()
