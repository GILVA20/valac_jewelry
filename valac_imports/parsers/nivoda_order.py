"""nivoda_order: "Orden de compra de Nivoda: NIV-AAMM-XXXXXXXX" → ORDER_CREATED."""
from __future__ import annotations

import re

from valac_imports.domain import states
from valac_imports.domain.models import Email, Event, to_decimal
from valac_imports.parsers.base import (
    CERT_RE, NIVODA_SENDER, ParseError, Parser, register, require_money,
)

HS_CODES = {"natural": "7102.39.01", "lab_grown": "7104.91.01"}

CLARITY = r"FL|IF|VVS1|VVS2|VS1|VS2|SI1|SI2|SI3|I1|I2|I3"
STONE_LINE_RE = re.compile(
    rf"^\s*(?P<shape>[A-Za-z][A-Za-z ]*?)\s+(?P<carat>\d+(?:\.\d+)?)\s*ct\s+"
    rf"(?P<color>[D-Z](?:-[D-Z])?)\s+(?P<clarity>{CLARITY})\b",
    re.MULTILINE,
)
PRICE_RE = re.compile(r"Precio total[^\n]*?USD\s*([\d,]+\.\d{2})", re.IGNORECASE)
SHIPPING_RE = re.compile(r"Gastos de env[ií]o:?[^\n]*?USD\s*([\d,]+\.\d{2})", re.IGNORECASE)
TOTAL_RE = re.compile(r"^\s*Total:?\s*\|?\s*USD\s*([\d,]+\.\d{2})", re.MULTILINE)


def origin_from_cert(lab: str, cert: str) -> str | None:
    """LG… → laboratorio; GIA sin prefijo LG → natural; otro caso: no adivinar (None)."""
    if cert.upper().startswith("LG"):
        return "lab_grown"
    if lab == "GIA":
        return "natural"
    return None


@register
class NivodaOrderParser(Parser):
    name = "nivoda_order"
    sender_pattern = NIVODA_SENDER
    subject_pattern = re.compile(r"^Orden de compra de Nivoda:\s*(NIV-\d{4}-\d+(?:-\d+)?)")

    def parse(self, email: Email) -> list[Event]:
        order = self.subject_match(email).group(1)
        body = email.body
        m = STONE_LINE_RE.search(body)
        if not m:
            raise ParseError(f"{self.name}: no encontré la línea forma/ct/color/pureza")
        cm = CERT_RE.search(body)
        if not cm:
            raise ParseError(f"{self.name}: no encontré laboratorio y número de certificado")
        lab, cert = cm.group(1), cm.group(2)
        price = require_money(PRICE_RE, body, "precio total", self.name)
        shipping = require_money(SHIPPING_RE, body, "gastos de envío", self.name)
        total = require_money(TOTAL_RE, body, "total", self.name)
        warnings = []
        if price + shipping != total:
            warnings.append(f"precio {price} + envío {shipping} ≠ total {total}")
        origin = origin_from_cert(lab, cert)
        if origin is None:
            warnings.append("origen sin confirmar: revisar factura comercial")
        data = {
            "order": order, "shape": m.group("shape").strip().title(),
            "carat": to_decimal(m.group("carat")),
            "color": m.group("color"), "clarity": m.group("clarity"),
            "lab": lab, "cert": cert, "origin": origin, "hs_code": HS_CODES.get(origin),
            "price_usd": price, "shipping_usd": shipping, "invoice_total": total,
            "warnings": warnings,
        }
        return [self.event(email, states.ORDER_CREATED, data)]
