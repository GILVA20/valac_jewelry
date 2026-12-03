"""Registro de parsers e interfaz común (arquitectura §7).

Un parser se elige por remitente + asunto, extrae campos con regex y emite
eventos; nunca cambia estados. Si falta un campo obligatorio lanza ParseError
(nunca rellena con '' o 0).
"""
from __future__ import annotations

import re
from abc import ABC, abstractmethod
from datetime import date, datetime
from decimal import Decimal

from valac_imports.domain.models import Email, Event, to_decimal


class ParseError(Exception):
    """El correo es del tipo esperado pero falta o no cuadra un campo."""


class NotSupportedYet(Exception):
    """Parser pendiente (p. ej. bbva_transfer sin correo real): el correo se marca 'ignored'."""


class Parser(ABC):
    name: str
    sender_pattern: re.Pattern
    subject_pattern: re.Pattern | None = None

    def matches(self, email: Email) -> bool:
        if not self.sender_pattern.search(email.sender_address):
            return False
        return self.subject_pattern is None or bool(self.subject_pattern.search(email.subject.strip()))

    @abstractmethod
    def parse(self, email: Email) -> list[Event]: ...

    # ---- helpers
    def event(self, email: Email, type_: str, data: dict, suffix: str = "") -> Event:
        return Event(type=type_, source="gmail", ref_id=f"{email.message_id}{suffix}",
                     occurred_at=email.date, data={"message_id": email.message_id,
                                                    "thread_id": email.thread_id, **data})

    def subject_match(self, email: Email) -> re.Match:
        m = self.subject_pattern.search(email.subject.strip()) if self.subject_pattern else None
        if not m:
            raise ParseError(f"{self.name}: el asunto no coincide")
        return m


def require(pattern: re.Pattern | str, text: str, field: str, parser: str, group: int = 1) -> str:
    m = re.search(pattern, text) if isinstance(pattern, str) else pattern.search(text)
    if not m:
        raise ParseError(f"{parser}: no encontré '{field}' en el correo")
    return m.group(group).strip()


def optional(pattern: re.Pattern | str, text: str, group: int = 1) -> str | None:
    m = re.search(pattern, text) if isinstance(pattern, str) else pattern.search(text)
    return m.group(group).strip() if m else None


def require_money(pattern: re.Pattern | str, text: str, field: str, parser: str) -> Decimal:
    raw = require(pattern, text, field, parser)
    try:
        return to_decimal(raw)
    except ValueError as exc:
        raise ParseError(f"{parser}: monto inválido en '{field}'") from exc


def parse_date_dmy(raw: str | None) -> date | None:
    if not raw:
        return None
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw.strip(), fmt).date()
        except ValueError:
            continue
    raise ParseError(f"fecha inválida: {raw!r}")


# Patrones compartidos
ORDER_RE = re.compile(r"\b(NIV-\d{4}-\d+(?:-\d+)?)\b")
INVOICE_RE = re.compile(r"\b(NL-\d{6,})\b")
COMMERCIAL_INVOICE_RE = re.compile(r"\b(NL-MX\d{6,})\b")
PROFORMA_RE = re.compile(r"\b(PF-\d{6,})\b")
CERT_RE = re.compile(r"\b(GIA|IGI|HRD)\s*(?:#|No\.?|:)?\s*(LG\d{6,}|\d{6,12})\b")
TRACKING_IN_TEXT_RE = re.compile(r"(?<!\d)(\d{8,15})(?!\d)")
NIVODA_SENDER = re.compile(r"@nivoda\.com$")


_REGISTRY: list[Parser] = []


def register(parser_cls: type[Parser]) -> type[Parser]:
    _REGISTRY.append(parser_cls())
    return parser_cls


def registry() -> list[Parser]:
    # Importa los módulos para poblar el registro (orden = prioridad).
    from valac_imports.parsers import (  # noqa: F401
        bbva_transfer, fedex_reply, nivoda_invoice, nivoda_order, nivoda_qc, nivoda_shipping,
    )
    return list(_REGISTRY)


def find_parser(email: Email) -> Parser | None:
    for parser in registry():
        if parser.matches(email):
            return parser
    return None
