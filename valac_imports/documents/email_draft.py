"""Borrador de correo a FedEx en el hilo de la guía (arquitectura §8.3).

Solo crea borradores (gmail.compose) y solo con ALLOW_GMAIL_DRAFTS=1.
Nunca envía.
"""
from __future__ import annotations

import io
import logging
import zipfile
from email.message import EmailMessage
from email.utils import getaddresses

from jinja2 import Environment, StrictUndefined

from valac_imports.domain.models import Email
from valac_imports.domain.rules import describe
from valac_imports.integrations.gmail_client import DraftsDisabledError

log = logging.getLogger(__name__)

MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024

BODY_TEMPLATE = """Buen día,

Adjunto la documentación para el despacho de la guía {{ tracking }}:

- Mercancía: {{ description }}
- {{ value_label }}: USD {{ value }}
- Factura: {{ invoice }}
- RFC del importador: {{ rfc }}

Archivos adjuntos:
{% for f in files %}  - {{ f }}
{% endfor %}
Solicito de la manera más atenta el despacho simplificado de este envío.

Quedo atento a cualquier requerimiento.

Saludos cordiales,
{{ name }}
"""

_env = Environment(undefined=StrictUndefined, autoescape=False, keep_trailing_newline=True)


class DraftError(Exception):
    pass


def render_body(stone: dict, files: list[str], importer_name: str, importer_rfc: str) -> str:
    description = describe(stone)
    if not (description and importer_rfc and importer_name):
        raise DraftError("faltan descripción, RFC o nombre del importador para el correo")
    if stone.get("commercial_value_usd") is not None:
        value_label, value = "Valor (factura comercial)", stone["commercial_value_usd"]
    else:
        value_label, value = "Total factura Nivoda", stone["invoice_total"]
    invoice = stone.get("commercial_invoice") or stone.get("nivoda_invoice")
    return _env.from_string(BODY_TEMPLATE).render(
        tracking=stone["tracking_number"], description=description, value_label=value_label,
        value=value, invoice=invoice, rfc=importer_rfc, files=files, name=importer_name)


def _reply_target(thread: list[Email], default_to: str) -> tuple[str, str, str | None, str | None]:
    """(to, subject, in_reply_to, references) usando el último mensaje de FedEx del hilo."""
    from_fedex = [m for m in thread if m.sender_address.endswith("@fedex.com")]
    last = (from_fedex or thread or [None])[-1]
    if last is None:
        return default_to, "", None, None
    to = last.sender_address if last.sender_address.endswith("@fedex.com") else default_to
    if not from_fedex and last.to:
        addrs = [a for _, a in getaddresses([last.to]) if a]
        to = addrs[0] if addrs else default_to
    subject = last.subject if last.subject.lower().startswith("re:") else f"Re: {last.subject}"
    refs = [m.rfc_message_id for m in thread if m.rfc_message_id]
    return to, subject, last.rfc_message_id, " ".join(refs) or None


def build_mime(stone: dict, zip_name: str, zip_bytes: bytes, files: list[str], *, sender: str | None,
               importer_name: str, importer_rfc: str, default_to: str,
               thread: list[Email] | None = None) -> EmailMessage:
    msg = EmailMessage()
    to, subject, in_reply_to, references = _reply_target(thread or [], default_to)
    msg["To"] = to
    if sender:
        msg["From"] = sender
    msg["Subject"] = subject or stone["tracking_number"]
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = references or in_reply_to
    msg.set_content(render_body(stone, files, importer_name, importer_rfc))
    if len(zip_bytes) <= MAX_ATTACHMENT_BYTES:
        msg.add_attachment(zip_bytes, maintype="application", subtype="zip", filename=zip_name)
    else:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            for name in zf.namelist():
                main, sub = ("application", "pdf") if name.endswith(".pdf") else (
                    ("image", "jpeg") if name.lower().endswith((".jpg", ".jpeg")) else ("text", "plain"))
                msg.add_attachment(zf.read(name), maintype=main, subtype=sub, filename=name)
    return msg


class GmailDraftCreator:
    """Implementa DraftCreator para build_package."""

    def __init__(self, gmail, *, importer_name: str, importer_rfc: str, default_to: str,
                 sender: str | None = None) -> None:
        self.gmail = gmail
        self.importer_name = importer_name
        self.importer_rfc = importer_rfc
        self.default_to = default_to
        self.sender = sender

    def create_for_package(self, stone: dict, zip_name: str, zip_bytes: bytes, files: list[str]) -> str | None:
        thread_id = stone.get("fedex_thread_id")
        thread = self.gmail.thread_messages(thread_id) if thread_id else []
        msg = build_mime(stone, zip_name, zip_bytes, files, sender=self.sender,
                         importer_name=self.importer_name, importer_rfc=self.importer_rfc,
                         default_to=self.default_to, thread=thread)
        try:
            draft = self.gmail.create_draft(msg.as_bytes(), thread_id)
        except DraftsDisabledError as exc:
            log.info("borrador no creado para %s: %s", stone["tracking_number"], exc)
            return None
        return draft.get("id")
