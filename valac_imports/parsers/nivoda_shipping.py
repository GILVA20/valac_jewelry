"""Envíos de Nivoda.

- "Confirmación de envío directo - DD-MM-AAAA <guía FedEx>" → SHIPPED (guía final).
- "Actualización de envío de Nivoda - FEDEX <guía>" → SHIPPED + estatus de FedEx
  citado entre comillas ("…awaiting customs clearance…"), clasificado con fedex_rules.
- "Confirmación de envío internacional - … <código>" → HUB_SHIPPED: tramo a la oficina
  de Amsterdam (Ferrari, Malca-Amit…). NO es guía FedEx: no se rastrea con la API.
- "En oficina de Nivoda Amsterdam" → HUB_ARRIVED.
- "Cambio de número de seguimiento - A a B" → TRACKING_CHANGED.
- "Orden de compra de Nivoda no disponible" → ORDER_CANCELLED.
"""
from __future__ import annotations

import re

from valac_imports.domain import states
from valac_imports.domain.fedex_rules import classify_scan
from valac_imports.domain.models import Email, Event
from valac_imports.parsers.base import (
    NIVODA_SENDER, Parser, item_refs, links, optional, parse_date_dmy, register,
)

CARRIER_RE = re.compile(r"c[oó]digo de seguimiento de ([A-Za-z][\w&.-]*(?: [A-Z][\w-]*)?)\s*:", re.IGNORECASE)
ETA_RE = re.compile(r"fecha de entrega (?:final )?estimada(?: final)? es\s*(\d{1,2}-\d{1,2}-\d{4})", re.IGNORECASE)
QUOTED_STATUS_RE = re.compile(r"[\"“]([^\"”]{15,400})[\"”]")


def per_item(parser: Parser, email: Email, type_: str, data: dict) -> list[Event]:
    """Un evento por referencia de artículo (varias piedras pueden venir en el mismo correo)."""
    refs = item_refs(email.body)
    if len(refs) <= 1:
        return [parser.event(email, type_, {**links(email.body), **data})]
    return [parser.event(email, type_, {"order": r, "cert": None, **data}, suffix=f":{r}") for r in refs]


@register
class NivodaShipDirectParser(Parser):
    name = "nivoda_ship_direct"
    sender_pattern = NIVODA_SENDER
    subject_pattern = re.compile(r"^Confirmaci[oó]n de env[ií]o directo - ([\d-]+) (\d{8,15})\b")

    def parse(self, email: Email) -> list[Event]:
        m = self.subject_match(email)
        data = {"tracking": m.group(2), "ship_date": parse_date_dmy(m.group(1)),
                "eta": parse_date_dmy(optional(ETA_RE, email.body))}
        return per_item(self, email, states.SHIPPED_EVT, data)


@register
class NivodaShipUpdateParser(Parser):
    name = "nivoda_ship_update"
    sender_pattern = NIVODA_SENDER
    subject_pattern = re.compile(r"^Actualizaci[oó]n de env[ií]o de Nivoda - FEDEX (\d{8,15})\b")

    def parse(self, email: Email) -> list[Event]:
        tracking = self.subject_match(email).group(1)
        events = per_item(self, email, states.SHIPPED_EVT, {"tracking": tracking})
        quoted = QUOTED_STATUS_RE.search(email.body)
        if quoted:
            status = quoted.group(1).strip()
            fx = classify_scan("", status, "", "", None)
            if fx != states.FX_UNMAPPED:
                events.append(self.event(email, fx, {"tracking": tracking, "description": status,
                                                     "via": "nivoda"}, suffix=":status"))
        return events


@register
class NivodaShipInternationalParser(Parser):
    name = "nivoda_ship_international"
    sender_pattern = NIVODA_SENDER
    subject_pattern = re.compile(r"^Confirmaci[oó]n de env[ií]o internacional - ([\d-]+) (\S+)")

    def parse(self, email: Email) -> list[Event]:
        m = self.subject_match(email)
        data = {"hub_tracking": m.group(2), "carrier": optional(CARRIER_RE, email.body),
                "eta": parse_date_dmy(optional(ETA_RE, email.body))}
        return per_item(self, email, states.HUB_SHIPPED, data)


@register
class NivodaHubArrivalParser(Parser):
    name = "nivoda_hub_arrival"
    sender_pattern = NIVODA_SENDER
    subject_pattern = re.compile(r"^En oficina de Nivoda", re.IGNORECASE)

    def parse(self, email: Email) -> list[Event]:
        return per_item(self, email, states.HUB_ARRIVED, {"eta": parse_date_dmy(optional(ETA_RE, email.body))})


@register
class NivodaTrackingChangeParser(Parser):
    name = "nivoda_tracking_change"
    sender_pattern = NIVODA_SENDER
    subject_pattern = re.compile(r"^Cambio de n[uú]mero de seguimiento - (\S+) a (\S+)")

    def parse(self, email: Email) -> list[Event]:
        m = self.subject_match(email)
        return per_item(self, email, states.TRACKING_CHANGED,
                        {"old_tracking": m.group(1), "tracking": m.group(2)})


@register
class NivodaUnavailableParser(Parser):
    name = "nivoda_unavailable"
    sender_pattern = NIVODA_SENDER
    subject_pattern = re.compile(r"^Orden de compra de Nivoda no disponible", re.IGNORECASE)

    def parse(self, email: Email) -> list[Event]:
        return per_item(self, email, states.ORDER_CANCELLED, {"reason": "Nivoda: diamante no disponible"})
