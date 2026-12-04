"""Factura comercial (COMMERCIAL INVOICE de FedEx/Nivoda, NL-MX…).

Es el documento que la aduana compara con la carta Art. 54: número, fecha,
valor de la mercancía y país de origen salen de aquí, tal cual.

Llega como adjunto del correo de arribo de FedEx (showWindowAwbCi_<guía>.pdf)
o en los correos que Gil manda a FedEx (COMMERCIAL_INVOICE_*.pdf,
Factura_Comercial_NL-MX….pdf). Formato real (nov–dic 2026):

    1 1.00 0.01 PCS Polished Natural Diamond OVAL 0.8 Ct 71023910 IN 1,164.500000 1,164.50
    ...
    26 Nov, 2026 ... NL-MX26112602253 ... USD
"""
from __future__ import annotations

import re
from datetime import date

from valac_imports.domain.models import to_decimal
from valac_imports.parsers.base import ParseError, parse_date_dmy

MARKER_RE = re.compile(r"COMMERCIAL INVOICE", re.IGNORECASE)
NUMBER_RE = re.compile(r"\b(NL-MX\d{6,})\b")
ITEM_RE = re.compile(
    r"\bPCS\s+(?P<desc>[\s\S]{3,160}?)\s+(?P<hs>\d{8,10})\s+(?P<country>[A-Z]{2})\s+"
    r"(?P<unit>[\d,]+\.\d{2,6})\s+(?P<total>[\d,]+\.\d{2})\b")
DATE_RE = re.compile(r"\b(\d{1,2} (?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*,? \d{4})\b")
CARAT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*Ct\b", re.IGNORECASE)

# País de origen tal como lo escribe Gil en la carta. Un código fuera de la lista no se traduce
# (la carta queda pendiente con "país de origen").
COUNTRY_NAMES = {
    "IN": "INDIA", "BE": "BÉLGICA", "IL": "ISRAEL", "US": "ESTADOS UNIDOS", "CN": "CHINA",
    "HK": "HONG KONG", "AE": "EMIRATOS ÁRABES UNIDOS", "TH": "TAILANDIA", "NL": "PAÍSES BAJOS",
    "BW": "BOTSUANA", "ZA": "SUDÁFRICA", "NA": "NAMIBIA", "CA": "CANADÁ", "AU": "AUSTRALIA",
    "LK": "SRI LANKA", "RU": "RUSIA",
}


def is_commercial_invoice(text: str) -> bool:
    return bool(MARKER_RE.search(text) and NUMBER_RE.search(text))


def parse_commercial_invoice(text: str) -> dict | None:
    """Campos de una factura comercial; None si el texto no es una. Una sola partida por guía."""
    if not is_commercial_invoice(text):
        return None
    # FedEx manda a veces la misma página dos veces: partidas idénticas (fracción, país, valor) cuentan como una.
    unique = {(m.group("hs"), m.group("country"), m.group("total")): m for m in ITEM_RE.finditer(text)}
    items = list(unique.values())
    if len(items) != 1:
        raise ParseError(f"factura comercial con {len(items)} partidas: revisar a mano")
    m = items[0]
    raw_date = DATE_RE.search(text)
    invoice_date: date | None = parse_date_dmy(raw_date.group(1).replace(",", "")) if raw_date else None
    desc = " ".join(m.group("desc").split())
    carat = CARAT_RE.search(desc)
    return {
        "number": NUMBER_RE.search(text).group(1),
        "invoice_date": invoice_date,
        "description": desc,
        "carat": to_decimal(carat.group(1)) if carat else None,
        "hs_code": m.group("hs"),
        "country": m.group("country"),
        "value": to_decimal(m.group("total")),
        "currency": "USD" if re.search(r"\bUSD\b", text) else None,
    }


def hs_matches_origin(hs: str, origin: str | None) -> bool:
    """71023910 / 7102.39.01 → natural; 7104910000 / 7104.91.01 → laboratorio."""
    digits = hs.replace(".", "")
    return (origin == "natural" and digits.startswith("710239")) or (
        origin == "lab_grown" and digits.startswith("710491"))
