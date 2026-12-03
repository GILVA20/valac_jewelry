"""Envíos de Nivoda: confirmación directa, actualización FedEx y cambio de guía."""
from __future__ import annotations

import re

from valac_imports.domain import states
from valac_imports.domain.models import Email, Event
from valac_imports.parsers.base import (
    CERT_RE, NIVODA_SENDER, ORDER_RE, Parser, optional, parse_date_dmy, register,
)


def _links(body: str) -> dict:
    cert = CERT_RE.search(body)
    return {"order": optional(ORDER_RE, body), "cert": cert.group(2) if cert else None}


@register
class NivodaShipDirectParser(Parser):
    name = "nivoda_ship_direct"
    sender_pattern = NIVODA_SENDER
    subject_pattern = re.compile(r"^Confirmaci[oó]n de env[ií]o directo - ([\d-]+) (\d{8,15})\b")

    def parse(self, email: Email) -> list[Event]:
        m = self.subject_match(email)
        data = {"tracking": m.group(2), "ship_date": parse_date_dmy(m.group(1)), **_links(email.body)}
        return [self.event(email, states.SHIPPED_EVT, data)]


@register
class NivodaShipUpdateParser(Parser):
    name = "nivoda_ship_update"
    sender_pattern = NIVODA_SENDER
    subject_pattern = re.compile(r"^Actualizaci[oó]n de env[ií]o de Nivoda - FEDEX (\d{8,15})\b")

    def parse(self, email: Email) -> list[Event]:
        m = self.subject_match(email)
        return [self.event(email, states.SHIPPED_EVT, {"tracking": m.group(1), **_links(email.body)})]


@register
class NivodaTrackingChangeParser(Parser):
    name = "nivoda_tracking_change"
    sender_pattern = NIVODA_SENDER
    subject_pattern = re.compile(r"^Cambio de n[uú]mero de seguimiento - (\S+) a (\S+)")

    def parse(self, email: Email) -> list[Event]:
        m = self.subject_match(email)
        data = {"old_tracking": m.group(1), "tracking": m.group(2), **_links(email.body)}
        return [self.event(email, states.TRACKING_CHANGED, data)]
