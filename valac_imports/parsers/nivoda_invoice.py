"""Facturación de Nivoda: proforma, recordatorio de pago y factura NL-…"""
from __future__ import annotations

import re

from valac_imports.domain import states
from valac_imports.domain.models import Email, Event
from valac_imports.parsers.base import (
    CERT_RE, INVOICE_RE, NIVODA_SENDER, ORDER_RE, PROFORMA_RE, Parser, optional, parse_date_dmy,
    register, require, require_money,
)

AMOUNT_RE = re.compile(r"(?:Total|Importe|Monto)[^\n]*?USD\s*([\d,]+\.\d{2})", re.IGNORECASE)
PENDING_RE = re.compile(r"(?:pendiente|adeudado|por pagar)[^\n]*?USD\s*([\d,]+\.\d{2})", re.IGNORECASE)
DUE_RE = re.compile(r"(?:vence el|vencimiento:?)\s*(\d{1,2}[/-]\d{1,2}[/-]\d{4})", re.IGNORECASE)
INVOICE_DATE_RE = re.compile(r"Fecha de (?:la )?factura:?\s*(\d{1,2}[/-]\d{1,2}[/-]\d{4})", re.IGNORECASE)
PAID_RE = re.compile(r"\bFactura Pagada\b", re.IGNORECASE)


def _links(body: str) -> dict:
    cert = CERT_RE.search(body)
    return {"order": optional(ORDER_RE, body), "cert": cert.group(2) if cert else None}


@register
class NivodaProformaParser(Parser):
    name = "nivoda_proforma"
    sender_pattern = NIVODA_SENDER
    subject_pattern = re.compile(r"^Factura proforma generada", re.IGNORECASE)

    def parse(self, email: Email) -> list[Event]:
        body = email.body
        data = {"proforma": require(PROFORMA_RE, body, "número PF-", self.name),
                "amount": require_money(AMOUNT_RE, body, "monto", self.name), **_links(body)}
        return [self.event(email, states.PROFORMA_ISSUED, data)]


@register
class NivodaPayReminderParser(Parser):
    name = "nivoda_pay_reminder"
    sender_pattern = NIVODA_SENDER
    subject_pattern = re.compile(r"^Atenci[oó]n\s*[—–-]\s*pague la factura", re.IGNORECASE)

    def parse(self, email: Email) -> list[Event]:
        body = email.body
        invoice = optional(INVOICE_RE, email.subject) or require(INVOICE_RE, body, "factura NL-", self.name)
        data = {"invoice": invoice,
                "amount_pending": require_money(PENDING_RE, body, "monto pendiente", self.name),
                "due_date": parse_date_dmy(optional(DUE_RE, body)), **_links(body)}
        return [self.event(email, states.PAYMENT_REMINDER, data)]


@register
class NivodaInvoiceParser(Parser):
    name = "nivoda_invoice"
    sender_pattern = NIVODA_SENDER
    subject_pattern = re.compile(r"^Factura (NL-\d+) de Nivoda")

    def parse(self, email: Email) -> list[Event]:
        invoice = self.subject_match(email).group(1)
        body = email.body
        paid = bool(PAID_RE.search(body))
        data = {"invoice": invoice, "paid": paid,
                "amount": require_money(AMOUNT_RE, body, "total", self.name),
                "due_date": parse_date_dmy(optional(DUE_RE, body)),
                "invoice_date": parse_date_dmy(optional(INVOICE_DATE_RE, body)), **_links(body)}
        return [self.event(email, states.INVOICE_PAID if paid else states.INVOICE_ISSUED, data)]
