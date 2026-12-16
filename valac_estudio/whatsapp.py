from __future__ import annotations

import hashlib
import hmac
import html
import logging
import re
import smtplib
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any
from urllib.parse import quote

import requests

from .blocks import Block, package_blocks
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


def wa_link(text: str, phone: str | None = None) -> str:
    """Link click-to-chat (como la app de cobranza): abre WhatsApp con el texto listo para enviar.

    Sin teléfono, WhatsApp deja elegir el contacto. Un número de 10 dígitos se asume de México (52).
    """
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 10:
        digits = "52" + digits
    return f"https://wa.me/{digits}?text={quote(text, safe='')}"


def verify_signature(raw_body: bytes, header: str | None, app_secret: str) -> bool:
    if not app_secret or not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header[len("sha256="):].strip())


class CloudTransport:
    """WhatsApp Cloud API de Meta (Graph). Fuera de la ventana de 24 h exige plantilla aprobada."""

    requires_template = True

    def __init__(self, cfg: Config, http: Any) -> None:
        self.cfg = cfg
        self.http = http

    def send(self, body: dict[str, Any]) -> dict[str, Any]:
        if not (self.cfg.whatsapp_token and self.cfg.whatsapp_phone_number_id and self.cfg.gil_whatsapp):
            raise WhatsAppError("Faltan WHATSAPP_TOKEN, WHATSAPP_PHONE_NUMBER_ID o GIL_WHATSAPP")
        response = self.http.post(
            f"https://graph.facebook.com/{self.cfg.graph_version}/{self.cfg.whatsapp_phone_number_id}/messages",
            json=body, headers={"Authorization": f"Bearer {self.cfg.whatsapp_token}"}, timeout=30,
        )
        if response.status_code >= 300:
            try:
                error = response.json().get("error", {})
                detail = f"{error.get('code')} {error.get('message')}"
            except ValueError:
                detail = response.text[:200]
            raise WhatsAppError(f"WhatsApp respondió {response.status_code}: {detail}")
        return response.json()


class DryRunTransport:
    """Imprime en consola; se comporta como Cloud (respeta la ventana de 24 h) para probar ese flujo."""

    requires_template = True

    def send(self, body: dict[str, Any]) -> dict[str, Any]:
        print(f"[WhatsApp dry-run] {_preview(body)}", flush=True)
        return {"dry_run": True}


class SimulatedTransport:
    """Bandeja persistente (estudio.outbox) que el admin muestra como chat en /admin/contenido/whatsapp.

    Sirve para operar y probar sin Meta. Cualquier canal sin ventana de 24 h (p. ej. el método propio de Gil)
    implementa esta misma interfaz: `requires_template` y `send(body) -> dict`.
    """

    requires_template = False

    def __init__(self, repo: Any) -> None:
        self.repo = repo

    def send(self, body: dict[str, Any]) -> dict[str, Any]:
        self.repo.add_outbox("out", body)
        return {"simulated": True}


class EmailTransport:
    """Autocorreo (mismo SMTP que cobranza) + bandeja del admin. Sin ventana de 24 h.

    - El paquete del día llega en UN correo, con botones wa.me para lo que se manda por WhatsApp.
    - Las respuestas a comandos (que se escriben en el chat del admin) solo quedan en la bandeja.
    - Los avisos (fallas del cron) sí llegan por correo.
    """

    requires_template = False

    def __init__(self, cfg: Config, repo: Any, smtp_factory: Callable[..., Any] | None = None) -> None:
        self.cfg = cfg
        self.repo = repo
        self.smtp_factory = smtp_factory

    def send(self, body: dict[str, Any]) -> dict[str, Any]:
        self.repo.add_outbox("out", body)
        return {"outbox": True}

    def send_package(self, package: PackageRec, blocks: list[Block], bodies: list[dict[str, Any]]) -> None:
        for body in bodies:
            self.repo.add_outbox("out", body)
        subject = f"Tu paquete VALAC · {date_es(package.date)} · {package.keyword or ''}".strip(" ·")
        self.email(subject, render_package_email(package, blocks, self.cfg), _plain(blocks))

    def notify(self, text: str) -> None:
        self.repo.add_outbox("out", {"type": "text", "text": {"body": text}})
        self.email("VALAC · aviso del Estudio", f"<p>{html.escape(text)}</p>"
                   f'<p><a href="{self.cfg.panel_url}">Abrir el panel</a></p>', text)

    def email(self, subject: str, html_body: str, text_body: str) -> None:
        cfg = self.cfg
        if not (cfg.mail_server and cfg.mail_sender and cfg.email_to):
            raise WhatsAppError("Faltan MAIL_SERVER, MAIL_SENDER o ESTUDIO_EMAIL_TO para el autocorreo")
        msg = MIMEMultipart("alternative")
        msg["Subject"], msg["From"], msg["To"] = subject, cfg.mail_sender, cfg.email_to
        msg.attach(MIMEText(text_body, "plain", "utf-8"))
        msg.attach(MIMEText(html_body, "html", "utf-8"))
        factory = self.smtp_factory or (smtplib.SMTP_SSL if cfg.mail_port == 465 else smtplib.SMTP)
        with factory(cfg.mail_server, cfg.mail_port, timeout=30) as server:
            if cfg.mail_port != 465 and cfg.mail_use_tls:
                server.starttls()
            if cfg.mail_password:
                server.login(cfg.mail_sender, cfg.mail_password)
            server.sendmail(cfg.mail_sender, [cfg.email_to], msg.as_string())


GEMINI_CHAT_URL = "https://gemini.google.com/app"


def _plain(blocks: list[Block]) -> str:
    parts = []
    for b in blocks:
        parts.append(b.label + (f"\n{b.url}" if b.url else "") + (f"\n{b.text}" if b.text else ""))
    return "\n\n".join(parts)


def render_package_email(package: PackageRec, blocks: list[Block], cfg: Config) -> str:
    """HTML simple y compatible con Gmail: cada texto en su caja; WhatsApp del día y DMs con botón wa.me."""
    esc = html.escape
    panel = f"{cfg.panel_url}/p/{package.date.isoformat()}"
    rows = [
        '<div style="font-family:Arial,sans-serif;max-width:600px;margin:auto;color:#0f1830">',
        f'<p><a href="{esc(panel)}" style="background:#8f6c35;color:#fff;padding:10px 16px;border-radius:8px;'
        'text-decoration:none">Abrir en el panel (botones Copiar)</a></p>',
    ]
    for b in blocks:
        title = f'<p style="font-weight:bold;margin:18px 0 6px">{esc(b.label)}</p>'
        if b.kind == "image" and b.url:
            media = (f'<p><a href="{esc(b.url)}">Ver video</a></p>' if b.media == "video"
                     else f'<img src="{esc(b.url)}" alt="{esc(b.label)}" style="max-width:100%;border-radius:8px">')
            warn = f'<p style="color:#9b1c1c">⚠ {esc(b.warning)}</p>' if b.warning else ""
            rows.append(title + media + f'<p><a href="{esc(b.url)}">Descargar</a></p>' + warn)
        elif b.kind == "copy":
            share = (f'<p><a href="{esc(wa_link(b.text))}" style="background:#25d366;color:#fff;padding:8px 14px;'
                     'border-radius:8px;text-decoration:none">Enviar por WhatsApp</a></p>') if b.meta.get("share") else ""
            if b.meta.get("gemini"):
                share = (f'<p><a href="{GEMINI_CHAT_URL}" style="background:#1f2937;color:#fff;padding:8px 14px;'
                         'border-radius:8px;text-decoration:none">Abrir Gemini y pegar el prompt</a></p>')
            rows.append(title + '<pre style="white-space:pre-wrap;font-family:Arial,sans-serif;background:#f4efe6;'
                        f'padding:12px;border-radius:8px">{esc(b.text)}</pre>' + share)
        else:
            size = "20px" if b.kind == "header" else "14px"
            rows.append(f'<p style="font-weight:bold;font-size:{size};margin:18px 0 6px">{esc(b.label)}</p>'
                        f'<pre style="white-space:pre-wrap;font-family:Arial,sans-serif">{esc(b.text)}</pre>')
    rows.append("</div>")
    return "\n".join(rows)


def build_transport(cfg: Config, repo: Any, http: Any) -> Any:
    if cfg.whatsapp_mode == "simulado":
        return SimulatedTransport(repo)
    if cfg.whatsapp_mode == "correo":
        return EmailTransport(cfg, repo)
    if cfg.whatsapp_mode == "dry_run":
        return DryRunTransport()
    return CloudTransport(cfg, http)


class WhatsApp:
    def __init__(self, cfg: Config, http: Any = None, transport: Any = None) -> None:
        self.cfg = cfg
        self.http = http or requests.Session()
        self.transport = transport or (DryRunTransport() if cfg.whatsapp_dry_run else CloudTransport(cfg, self.http))
        self.sent: list[dict[str, Any]] = []

    @property
    def requires_template(self) -> bool:
        return bool(getattr(self.transport, "requires_template", True))

    @property
    def _base(self) -> str:
        return f"https://graph.facebook.com/{self.cfg.graph_version}"

    @property
    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.cfg.whatsapp_token}"}

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        body = self._body(payload)
        self.sent.append(body)
        return self.transport.send(body)

    def _body(self, payload: dict[str, Any]) -> dict[str, Any]:
        return {"messaging_product": "whatsapp", "to": normalize_number(self.cfg.gil_whatsapp), **payload}

    def notify(self, text: str) -> None:
        """Avisos para Gil (fallas del cron/jobs): por el canal que sí le llega aunque no esté en el admin."""
        if hasattr(self.transport, "notify"):
            self.sent.append(self._body({"type": "text", "text": {"body": text}}))
            self.transport.notify(text)
        else:
            self.send_text(text)

    def deliver_package(self, package: PackageRec, messages: list[dict[str, str]], blocks: list[Block]) -> None:
        if hasattr(self.transport, "send_package"):
            bodies = [self._body(_payload(m)) for m in messages]
            self.sent.extend(bodies)
            self.transport.send_package(package, blocks, bodies)
        else:
            self.send_messages(messages)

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
            self._post(_payload(message))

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


def _payload(message: dict[str, str]) -> dict[str, Any]:
    """Mensaje de package_to_messages (textos ya partidos a 4000) → payload de la Graph API."""
    if message["type"] == "text":
        return {"type": "text", "text": {"body": message["body"], "preview_url": False}}
    kind = "video" if message["type"] == "video" else "image"
    return {"type": kind, kind: {"link": message["url"], "caption": message.get("caption", "")[:MAX_CAPTION]}}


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
    dm_times = repo.get_setting(DM_TIMES_KEY)
    services.wa.deliver_package(package, package_to_messages(package, services.cfg, dm_times),
                                package_blocks(package, services.cfg, dm_times))
    stored = repo.get_package(package.date)
    if stored is not None:
        stored.status = "delivered"
        stored.delivered_at = utcnow()
        repo.save_package(stored)
    if repo.get_setting(PENDING_KEY) == package.date.isoformat():
        repo.set_setting(PENDING_KEY, None)


def deliver(services: Any, package: PackageRec, now: datetime | None = None) -> str:
    """Dentro de la ventana de 24 h (o con un canal sin esa regla) manda todo; si no, plantilla y 'VER'."""
    if not services.wa.requires_template or window_open(services.repo, now):
        send_package(services, package)
        return "sent"
    services.wa.send_template(
        services.cfg.whatsapp_template_name, services.cfg.whatsapp_template_lang, [date_es(package.date, False)]
    )
    services.repo.set_setting(PENDING_KEY, package.date.isoformat())
    return "template"
