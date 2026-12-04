"""Alta de piedras desde correos de pedido de Nivoda y desde los PDF de proforma/factura.

Formatos reales (nov–dic 2026):
- "Orden de compra de Nivoda: NIV-AAMM-XXXXXXXX" y "Solicitud de pedido de pago
  anticipado recibida": detalle + precio + envío + total en el cuerpo.
- "NIV-AAMM-XXXXXXXX - Confirmación": detalle + precio (sin envío ni total).
- PDF de proforma (PF-…) y factura (NL-…): "Natural Diamond …" / "CVD Labgrown
  Diamond …", certificado, precio por artículo, envío y total.

Cada piedra se identifica por su referencia de artículo NIV-AAMM-XXXXXXXX-N.
"""
from __future__ import annotations

import re

from valac_imports.domain import states
from valac_imports.domain.models import Email, Event, to_decimal
from valac_imports.parsers.base import (
    CERT_RE, ITEM_REF_RE, NIVODA_SENDER, ParseError, Parser, optional, optional_money, register,
    require_money,
)

HS_CODES = {"natural": "7102.39.01", "lab_grown": "7104.91.01"}

CLARITY = r"FL|IF|VVS1|VVS2|VS1|VS2|SI1|SI2|SI3|I1|I2|I3"
COLOR = r"[D-Z](?:-[D-Z])?|Fancy(?:\s+[A-Z][a-z]+)+?"
STONE_RE = (rf"(?P<shape>[A-Za-z][A-Za-z ]*?)\s+(?P<carat>\d+(?:\.\d+)?)\s*ct\s+"
            rf"(?P<color>{COLOR})\s+(?P<clarity>{CLARITY})\b")
STONE_LINE_RE = re.compile(rf"^\s*{STONE_RE}", re.MULTILINE)
# Después de la pureza: "- EX VG None" (fantasía: pulido, simetría, fluor.) o "EX EX EX None" (redondo: corte también).
GRADE_TOKEN = r"(?:EX|VG|GD|G|F|P|ID)"
FLUOR = r"(?:None|Negligible|Faint|Slight|Medium|Strong|Very Strong|NON|FNT|MED|STG|VST)"
GRADING_RE = re.compile(rf"\A[ \t]*-?\s*((?:{GRADE_TOKEN}\s+){{1,3}}{FLUOR})\b")


def grading_after(text: str, pos: int) -> str | None:
    m = GRADING_RE.match(text[pos:pos + 60])
    return " ".join(m.group(1).split()) if m else None
PRICE_RE = re.compile(r"(?:Precio total|PRECIO ENTREGADO)[\s\S]{0,60}?(?:USD|\$)\s*([\d,]+\.\d{2})",
                      re.IGNORECASE)
SHIPPING_RE = re.compile(r"Gastos de env[ií]o:?[^\n]*?USD\s*([\d,]+\.\d{2})", re.IGNORECASE)
TOTAL_RE = re.compile(r"^\s*Total:?\s*\|?\s*USD\s*([\d,]+\.\d{2})", re.MULTILINE)

PDF_ITEM_RE = re.compile(
    rf"(?P<ref>NIV-\d{{4}}-\d+-\d+)\s*\n\s*(?P<kind>[A-Za-z -]*?Diamond)\s+{STONE_RE}"
    rf"[\s\S]*?(?P<lab>GIA|IGI|HRD):\s*(?P<cert>LG\d{{6,}}|\d{{6,12}})"
    rf"[\s\S]*?\n\s*\d+\s+[\d.]+\s+\$[\d,]+\.\d{{2}}\s+\d+%\s+\$(?P<line_total>[\d,]+\.\d{{2}})",
)
PDF_SHIPPING_RE = re.compile(r"Env[ií]o y tarifas\s+\$([\d,]+\.\d{2})")
PDF_TOTAL_RE = re.compile(r"Importe total a pagar\s+\$([\d,]+\.\d{2})")


def origin_from_cert(lab: str, cert: str) -> str | None:
    """LG… → laboratorio; GIA sin prefijo LG → natural; otro caso: no adivinar (None)."""
    if cert.upper().startswith("LG"):
        return "lab_grown"
    if lab == "GIA":
        return "natural"
    return None


def origin_from_kind(kind: str) -> str | None:
    """Texto del PDF: 'Natural Diamond' / 'CVD Labgrown Diamond' / 'HPHT Lab Grown Diamond'."""
    k = kind.lower().replace("-", " ")
    if "natural" in k:
        return "natural"
    if "lab" in k or "cvd" in k or "hpht" in k:
        return "lab_grown"
    return None


def _stone_fields(m: re.Match) -> dict:
    return {"shape": m.group("shape").strip().title(), "carat": to_decimal(m.group("carat")),
            "color": " ".join(m.group("color").split()), "clarity": m.group("clarity"),
            "grading": grading_after(m.string, m.end("clarity"))}


def _with_origin(data: dict, origin: str | None) -> dict:
    warnings = list(data.get("warnings") or [])
    if origin is None:
        warnings.append("origen sin confirmar: revisar factura")
    return {**data, "origin": origin, "hs_code": HS_CODES.get(origin), "warnings": warnings}


def pdf_items(text: str) -> list[dict]:
    """Artículos de un PDF de proforma/factura de Nivoda, con origen según el PDF."""
    items = []
    for m in PDF_ITEM_RE.finditer(text):
        origin = origin_from_kind(m.group("kind")) or origin_from_cert(m.group("lab"), m.group("cert"))
        data = {"order": m.group("ref"), **_stone_fields(m), "lab": m.group("lab"),
                "cert": m.group("cert"), "price_usd": to_decimal(m.group("line_total")),
                "shipping_usd": None, "invoice_total": None, "origin_source": "pdf"}
        items.append(_with_origin(data, origin))
    if len(items) == 1:
        items[0]["shipping_usd"] = optional_money(PDF_SHIPPING_RE, text)
        items[0]["invoice_total"] = optional_money(PDF_TOTAL_RE, text)
    return items


def item_events(parser: Parser, email: Email, items: list[dict]) -> list[Event]:
    return [parser.event(email, states.ORDER_CREATED, it, suffix=f":item:{it['order']}") for it in items]


@register
class NivodaOrderParser(Parser):
    name = "nivoda_order"
    sender_pattern = NIVODA_SENDER
    subject_pattern = re.compile(
        r"^(?:Orden de compra de Nivoda:\s*(NIV-\d{4}-\d+(?:-\d+)?)"
        r"|Solicitud de pedido de pago anticipado recibida"
        r"|(NIV-\d{4}-\d+(?:-\d+)?) - Confirmaci[oó]n)",
        re.IGNORECASE,
    )

    def parse(self, email: Email) -> list[Event]:
        sm = self.subject_match(email)
        confirmation = sm.group(2) is not None
        fallback_order = sm.group(1) or sm.group(2) or optional(r"Pedido#\s*(NIV-\d{4}-\d+)", email.body)
        body = email.body
        lines = list(STONE_LINE_RE.finditer(body))
        if not lines:
            raise ParseError(f"{self.name}: no encontré la línea forma/ct/color/pureza")
        events = []
        for i, m in enumerate(lines):
            block = body[m.start(): lines[i + 1].start() if i + 1 < len(lines) else len(body)]
            ref = optional(ITEM_REF_RE, block) or (fallback_order if len(lines) == 1 else None)
            if not ref:
                raise ParseError(f"{self.name}: no encontré la referencia de artículo")
            cm = CERT_RE.search(block)
            if not cm:
                raise ParseError(f"{self.name}: no encontré laboratorio y número de certificado")
            lab, cert = cm.group(1), cm.group(2)
            data = {"order": ref, **_stone_fields(m), "lab": lab, "cert": cert,
                    "price_usd": require_money(PRICE_RE, block, "precio total", self.name),
                    "shipping_usd": None, "invoice_total": None, "warnings": []}
            events.append(data)
        if not confirmation:
            shipping = require_money(SHIPPING_RE, body, "gastos de envío", self.name)
            total = require_money(TOTAL_RE, body, "total", self.name)
            if len(events) == 1:
                d = events[0]
                d.update(shipping_usd=shipping, invoice_total=total)
                if d["price_usd"] + shipping != total:
                    d["warnings"].append(f"precio {d['price_usd']} + envío {shipping} ≠ total {total}")
        items = [_with_origin(d, origin_from_cert(d["lab"], d["cert"])) for d in events]
        return item_events(self, email, items)
