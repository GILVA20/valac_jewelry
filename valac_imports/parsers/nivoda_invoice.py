"""Facturación y pagos de Nivoda.

Los correos de factura/proforma traen poco en el cuerpo; el detalle va en el PDF
adjunto (wants_attachments=True: el engine descarga los PDF antes de parsear).
Del PDF salen además las piedras (ORDER_CREATED), por si no llegó el correo de pedido.
"""
from __future__ import annotations

import re

from valac_imports.domain import states
from valac_imports.domain.models import Email, Event
from valac_imports.parsers.base import (
    DATE_PATTERN, INVOICE_RE, ITEM_REF_RE, NIVODA_SENDER, PROFORMA_RE, ParseError, Parser, links,
    optional, optional_money, parse_date_dmy, register, require,
)
from valac_imports.parsers.nivoda_order import TOTAL_RE, item_events, pdf_items

AMOUNT_RE = re.compile(
    r"\b(?:Importe total a pagar|Total|Importe|Monto|Amount due)\b[^\n]*?(?:USD|US\$|\$)\s*([\d,]+\.\d{2})",
    re.IGNORECASE)
PENDING_RE = re.compile(r"(?:pendiente|adeudado|por pagar)[^\n]*?USD\s*([\d,]+\.\d{2})", re.IGNORECASE)
DUE_RE = re.compile(rf"(?:vence el|vencimiento:?|due date:?)\s*({DATE_PATTERN})", re.IGNORECASE)
INVOICE_DATE_RE = re.compile(
    rf"(?:Fecha de (?:la )?factura|Invoice date|Fecha de emisi[oó]n|Issue date):?\s*({DATE_PATTERN})",
    re.IGNORECASE)
PAID_RE = re.compile(r"\bFactura Pagada\b", re.IGNORECASE)


def _pdf_amount(text: str):
    """Prefiere 'Importe total a pagar' (PDF) sobre cualquier otra línea con 'Total'."""
    return optional_money(r"Importe total a pagar\s+\$([\d,]+\.\d{2})", text) or optional_money(AMOUNT_RE, text)


@register
class NivodaProformaParser(Parser):
    name = "nivoda_proforma"
    sender_pattern = NIVODA_SENDER
    subject_pattern = re.compile(r"^Factura proforma generada", re.IGNORECASE)
    wants_attachments = True

    def parse(self, email: Email) -> list[Event]:
        text = self.full_text(email)
        items = pdf_items(text)
        data = {"proforma": require(PROFORMA_RE, text, "número PF-", self.name),
                "amount": _pdf_amount(text), "due_date": parse_date_dmy(optional(DUE_RE, text)),
                **links(text)}
        return item_events(self, email, items) + [self.event(email, states.PROFORMA_ISSUED, data)]


@register
class NivodaPayReminderParser(Parser):
    name = "nivoda_pay_reminder"
    sender_pattern = NIVODA_SENDER
    subject_pattern = re.compile(r"^Atenci[oó]n\s*[—–-]\s*pague la factura", re.IGNORECASE)

    def parse(self, email: Email) -> list[Event]:
        text = f"{email.subject}\n{email.body}"
        invoice, proforma = optional(INVOICE_RE, text), optional(PROFORMA_RE, text)
        if not (invoice or proforma):
            raise ParseError(f"{self.name}: no encontré factura NL- ni proforma PF-")
        data = {"invoice": invoice, "proforma": proforma,
                "amount_pending": optional_money(PENDING_RE, text),
                "due_date": parse_date_dmy(optional(DUE_RE, text)), **links(text)}
        return [self.event(email, states.PAYMENT_REMINDER, data)]


@register
class NivodaInvoiceParser(Parser):
    name = "nivoda_invoice"
    sender_pattern = NIVODA_SENDER
    subject_pattern = re.compile(r"^Factura (NL-\d+) de Nivoda")
    wants_attachments = True

    def parse(self, email: Email) -> list[Event]:
        invoice = self.subject_match(email).group(1)
        text = self.full_text(email)
        paid = bool(PAID_RE.search(text))
        data = {"invoice": invoice, "paid": paid,
                "amount": _pdf_amount(text),
                "due_date": parse_date_dmy(optional(DUE_RE, text)),
                "invoice_date": parse_date_dmy(optional(INVOICE_DATE_RE, text)), **links(text)}
        main = self.event(email, states.INVOICE_PAID if paid else states.INVOICE_ISSUED, data)
        return item_events(self, email, pdf_items(text)) + [main]


@register
class NivodaPaymentReceivedParser(Parser):
    """'Pedido de Nivoda: Pago recibido: NIV-…' → PAYMENT_CONFIRMED por artículo."""

    name = "nivoda_payment_received"
    sender_pattern = NIVODA_SENDER
    subject_pattern = re.compile(r"^Pedido de Nivoda: Pago recibido:\s*(NIV-\d{4}-\d+)", re.IGNORECASE)

    def parse(self, email: Email) -> list[Event]:
        order = self.subject_match(email).group(1)
        refs = list(dict.fromkeys(ITEM_REF_RE.findall(email.body))) or [order]
        total = optional_money(TOTAL_RE, email.body)
        return [self.event(email, states.PAYMENT_CONFIRMED, {"order": ref, "amount": total}, suffix=f":{ref}")
                for ref in refs]
