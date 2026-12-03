"""Tipos de dominio compartidos: correos, eventos, dinero."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

_MONEY_RE = re.compile(r"^-?\d+(\.\d+)?$")


def to_decimal(value: Any) -> Decimal | None:
    """Convierte montos ('1,189.49', 1189.49, Decimal) a Decimal con 2 decimales.

    None → None. Nunca pasa por float: los floats que vienen de PostgREST se
    convierten vía str().
    """
    if value is None or value == "":
        return None
    if isinstance(value, Decimal):
        return value.quantize(Decimal("0.01"))
    text = str(value).replace(",", "").strip()
    if not _MONEY_RE.match(text):
        raise ValueError(f"monto inválido: {value!r}")
    try:
        return Decimal(text).quantize(Decimal("0.01"))
    except InvalidOperation as exc:
        raise ValueError(f"monto inválido: {value!r}") from exc


@dataclass(frozen=True)
class Attachment:
    filename: str
    mime_type: str
    attachment_id: str | None = None
    size: int = 0
    data: bytes | None = None  # fixtures / tests


@dataclass(frozen=True)
class Email:
    message_id: str
    thread_id: str
    sender: str
    subject: str
    date: datetime
    body: str
    to: str = ""
    label_ids: tuple[str, ...] = ()
    attachments: tuple[Attachment, ...] = ()
    rfc_message_id: str | None = None  # header Message-ID (para In-Reply-To)

    @property
    def sender_address(self) -> str:
        m = re.search(r"<([^>]+)>", self.sender)
        return (m.group(1) if m else self.sender).strip().lower()

    @property
    def is_sent_by_me(self) -> bool:
        return "SENT" in self.label_ids


@dataclass(frozen=True)
class Event:
    """Algo que pasó. Los parsers y FedEx emiten eventos; solo el engine cambia estados."""

    type: str
    source: str  # gmail | fedex_api | manual | system
    ref_id: str | None
    occurred_at: datetime | None
    data: dict[str, Any] = field(default_factory=dict)
