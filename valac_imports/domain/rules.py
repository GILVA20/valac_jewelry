"""Reglas puras: descripción de la mercancía, package_ready() y alertas por valor.

Sin I/O: reciben datos y devuelven decisiones.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

# Documentos obligatorios del .zip (arquitectura §8.2). La proforma nunca entra.
REQUIRED_STONE_DOCS = {
    "nivoda_invoice": "factura Nivoda",
    "commercial_invoice": "factura comercial",
    "certificate": "certificado",
    "payment_receipt": "comprobante de pago",
}
REQUIRED_STATIC = {"ine": "INE", "csf": "CSF"}

GOODS_NAME = {
    "natural": "Diamante natural tallado y pulido, sin montar ni engarzar",
    "lab_grown": "Diamante sintético (cultivado en laboratorio) tallado y pulido, sin montar ni engarzar",
}
GOODS_USE = "Insumo para la fabricación y comercialización de joyería (uso no industrial)"


def needs_art54(stone: dict) -> bool:
    return stone.get("origin") == "natural" or bool(stone.get("art54_requested"))


def fedex_tracking_url(tracking: str | None) -> str | None:
    """Página pública de rastreo de FedEx para la guía (lo que ves en fedex.com)."""
    return f"https://www.fedex.com/fedextrack/?trknbr={tracking}" if tracking else None


def describe(stone: dict) -> str | None:
    """Descripción de la mercancía; None si falta algún dato (no se adivina)."""
    base = GOODS_NAME.get(stone.get("origin") or "")
    if not base or not all(stone.get(k) for k in ("shape", "carat", "lab", "cert_number")):
        return None
    return (f"{base}. Forma {stone['shape']}, {Decimal(stone['carat']):.2f} ct, "
            f"certificado {stone['lab']} {stone['cert_number']}")


@dataclass(frozen=True)
class PackageCheck:
    missing: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.missing

    @property
    def reason(self) -> str:
        return "Falta: " + ", ".join(self.missing) if self.missing else ""


def package_ready(stone: dict, documents: list[dict], static_present: set[str],
                  art54_missing: list[str] | None = None) -> PackageCheck:
    """Revisa obligatorios y que paid_total == invoice_total (arquitectura §8.2)."""
    kinds = {d["kind"] for d in documents}
    missing = [label for kind, label in REQUIRED_STONE_DOCS.items() if kind not in kinds]
    missing += [label for kind, label in REQUIRED_STATIC.items() if kind not in static_present]
    for key, label in (("tracking_number", "guía"), ("shape", "forma"), ("carat", "quilates"),
                       ("lab", "laboratorio"), ("cert_number", "número de certificado")):
        if not stone.get(key):
            missing.append(label)
    if not stone.get("origin"):
        missing.append("origen natural/laboratorio sin confirmar")
    total, paid = stone.get("invoice_total"), stone.get("paid_total") or Decimal("0.00")
    if total is None:
        missing.append("total de factura")
    elif paid != total:
        missing.append(f"pagos (USD {paid} de USD {total})")
    if needs_art54(stone):
        missing += [f"carta Art. 54: {m}" for m in (art54_missing or [])]
    return PackageCheck(missing)


def value_limit_warning(stone: dict, limit: Decimal | None) -> str | None:
    """Aviso si el valor se acerca (≥90%) o pasa el límite del despacho simplificado."""
    total = stone.get("invoice_total")
    if limit is None or total is None:
        return None
    if total > limit:
        return f"USD {total} pasa el límite del despacho simplificado (USD {limit})"
    if total >= limit * Decimal("0.9"):
        return f"USD {total} está cerca del límite del despacho simplificado (USD {limit})"
    return None
