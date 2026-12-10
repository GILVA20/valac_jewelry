from __future__ import annotations

import hashlib
import hmac
import logging
import re
from datetime import UTC, datetime, timedelta
from typing import Any

import requests

from .blocks import package_blocks
from .config import Config
from .pipeline import date_es
from .repo import PackageRec, utcnow

log = logging.getLogger(__name__)

MAX_TEXT = 4000
MAX_CAPTION = 1024
WINDOW = timedelta(hours=24)
LAST_INBOUND_KEY = "last_inbound_at"
PENDING_KEY = "pending_delivery"
DM_TIMES_KEY = "dm_check_times"


class WhatsAppError(RuntimeError):
    pass


def normalize_number(number: str) -> str:
    """Solo dígitos; México: Meta envía 521XXXXXXXXXX y se manda a 52XXXXXXXXXX. Se comparan iguales."""
    digits = re.sub(r"\D", "", number or "")
    if digits.startswith("521") and len(digits) == 13:
        digits = "52" + digits[3:]
    return digits


def split_text(text: str, limit: int = MAX_TEXT) -> list[str]:
    text = text.strip()
    if len(text) <= limit:
        return [text] if text else []
    chunks: list[str] = []
    current = ""
    for paragraph in re.split(r"\n\s*\n", text):
        pieces = [paragraph] if len(paragraph) <= limit else _split_long(paragraph, limit)
        for piece in pieces:
            candidate = f"{current}\n\n{piece}" if current else piece
            if len(candidate) <= limit:
                current = candidate
            else:
                chunks.append(current)
                current = piece
    if current:
        chunks.append(current)
    return chunks


def _split_long(paragraph: str, limit: int) -> list[str]:
    parts: list[str] = []
    current = ""
    for line in paragraph.split("\n"):
        while len(line) > limit:
            cut = line.rfind(" ", 0, limit)
            cut = cut if cut > 0 else limit
            if current:
                parts.append(current)
                current = ""
            parts.append(line[:cut].rstrip())
            line = line[cut:].lstrip()
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) <= limit:
            current = candidate
        else:
            parts.append(current)
            current = line
    if current:
        parts.append(current)
    return parts


def package_to_messages(package: PackageRec, cfg: Config, dm_times: str | None = None) -> list[dict[str, str]]:
    messages: list[dict[str, str]] = []
    for block in package_blocks(package, cfg, dm_times):
        if block.kind == "header":
            messages += [{"type": "text", "body": c} for c in split_text(f"{block.label}\n{block.text}")]
        elif block.kind == "image":
            caption = block.label + (f" · {block.warning}" if block.warning else "")
            messages.append({"type": block.media, "url": block.url or "", "caption": caption[:MAX_CAPTION]})
        elif block.kind == "note":
            messages += [{"type": "text", "body": c} for c in split_text(f"{block.label}\n{block.text}")]
        else:
            messages.append({"type": "text", "body": block.label})
            messages += [{"type": "text", "body": c} for c in split_text(block.text)]
    return messages


def verify_signature(raw_body: bytes, header: str | None, app_secret: str) -> bool:
    if not app_secret or not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header[len("sha256="):].strip())


class WhatsApp:
    def __init__(self, cfg: Config, http: Any = None) -> None:
        self.cfg = cfg
        self.http = http or requests.Session()
        self.sent: list[dict[str, Any]] = []

    @property
    def _base(self) -> str:
        return f"https://graph.facebook.com/{self.cfg.graph_version}"

    @property
    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.cfg.whatsapp_token}"}

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        body = {"messaging_product": "whatsapp", "to": normalize_number(self.cfg.gil_whatsapp), **payload}
        self.sent.append(body)
        if self.cfg.whatsapp_dry_run:
            print(f"[WhatsApp dry-run] {_preview(payload)}", flush=True)
            return {"dry_run": True}
        if not (self.cfg.whatsapp_token and self.cfg.whatsapp_phone_number_id and self.cfg.gil_whatsapp):
            raise WhatsAppError("Faltan WHATSAPP_TOKEN, WHATSAPP_PHONE_NUMBER_ID o GIL_WHATSAPP")
        response = self.http.post(
            f"{self._base}/{self.cfg.whatsapp_phone_number_id}/messages", json=body, headers=self._headers, timeout=30
        )
        if response.status_code >= 300:
            try:
                error = response.json().get("error", {})
                detail = f"{error.get('code')} {error.get('message')}"
            except ValueError:
                detail = response.text[:200]
            raise WhatsAppError(f"WhatsApp respondió {response.status_code}: {detail}")
        return response.json()

    def send_text(self, body: str) -> None:
        for chunk in split_text(body):
            self._post({"type": "text", "text": {"body": chunk, "preview_url": False}})

    def send_image(self, url: str, caption: str = "") -> None:
        self._post({"type": "image", "image": {"link": url, "caption": caption[:MAX_CAPTION]}})

    def send_video(self, url: str, caption: str = "") -> None:
        self._post({"type": "video", "video": {"link": url, "caption": caption[:MAX_CAPTION]}})

    def send_template(self, name: str, lang: str, params: list[str]) -> None:
        self._post({
            "type": "template",
            "template": {
                "name": name,
                "language": {"code": lang},
                "components": [{"type": "body", "parameters": [{"type": "text", "text": p} for p in params]}],
            },
        })

    def send_messages(self, messages: list[dict[str, str]]) -> None:
        for message in messages:
            if message["type"] == "text":
                self.send_text(message["body"])
            elif message["type"] == "video":
                self.send_video(message["url"], message.get("caption", ""))
            else:
                self.send_image(message["url"], message.get("caption", ""))

    def download_media(self, media_id: str) -> tuple[bytes, str]:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", media_id or ""):
            raise WhatsAppError("media_id inválido")
        meta = self.http.get(f"{self._base}/{media_id}", headers=self._headers, timeout=30)
        if meta.status_code >= 300:
            raise WhatsAppError(f"No pude leer el media {media_id}: {meta.status_code}")
        info = meta.json()
        url = info.get("url") or ""
        if not url.startswith("https://"):
            raise WhatsAppError("Meta no devolvió una URL de descarga válida")
        file = self.http.get(url, headers=self._headers, timeout=120)
        if file.status_code >= 300:
            raise WhatsAppError(f"No pude descargar el media {media_id}: {file.status_code}")
        return file.content, info.get("mime_type") or file.headers.get("Content-Type", "")


def _preview(payload: dict[str, Any]) -> str:
    kind = payload.get("type")
    if kind == "text":
        return f"TEXTO\n{payload['text']['body']}\n"
    if kind in {"image", "video"}:
        return f"{kind.upper()} {payload[kind]['link']} · {payload[kind]['caption']}"
    return f"PLANTILLA {payload['template']['name']} {payload['template']['components'][0]['parameters']}"


def mark_inbound(repo: Any, when: datetime | None = None) -> None:
    repo.set_setting(LAST_INBOUND_KEY, (when or utcnow()).isoformat())


def window_open(repo: Any, now: datetime | None = None) -> bool:
    raw = repo.get_setting(LAST_INBOUND_KEY)
    if not raw:
        return False
    last = datetime.fromisoformat(raw)
    if last.tzinfo is None:
        last = last.replace(tzinfo=UTC)
    return (now or utcnow()) - last < WINDOW


def send_package(services: Any, package: PackageRec) -> None:
    repo = services.repo
    services.wa.send_messages(package_to_messages(package, services.cfg, repo.get_setting(DM_TIMES_KEY)))
    stored = repo.get_package(package.date)
    if stored is not None:
        stored.status = "delivered"
        stored.delivered_at = utcnow()
        repo.save_package(stored)
    if repo.get_setting(PENDING_KEY) == package.date.isoformat():
        repo.set_setting(PENDING_KEY, None)


def deliver(services: Any, package: PackageRec, now: datetime | None = None) -> str:
    """Dentro de la ventana de 24 h manda todo; fuera, la plantilla aprobada y queda pendiente de 'VER'."""
    if window_open(services.repo, now):
        send_package(services, package)
        return "sent"
    services.wa.send_template(
        services.cfg.whatsapp_template_name, services.cfg.whatsapp_template_lang, [date_es(package.date, False)]
    )
    services.repo.set_setting(PENDING_KEY, package.date.isoformat())
    return "template"
