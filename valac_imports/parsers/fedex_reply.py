"""Hilo de la guía con FedEx.

- fedex_reply: FedEx (*@fedex.com) responde en el hilo → FEDEX_REQUEST.
- own_docs_sent: Gil manda un mensaje con adjuntos en el hilo → DOCS_SENT
  (arquitectura §4.4).
"""
from __future__ import annotations

import re

from valac_imports.domain import states
from valac_imports.domain.models import Email, Event
from valac_imports.parsers.base import TRACKING_IN_TEXT_RE, ParseError, Parser, register

QUOTE_MARKERS = re.compile(
    r"^(>|El .+ escribi[oó]:|On .+ wrote:|De:\s|From:\s|-----Original Message-----|_{5,})",
    re.IGNORECASE,
)
EXTERNAL_AGENT_RE = re.compile(r"agente (aduanal|externo)|DICEX|carta de tr[aá]nsito", re.IGNORECASE)
# Primer correo de FedEx en el hilo: "notificarle el arribo de la guía a Toluca" (+ pide INE, CSF, factura).
ARRIVAL_RE = re.compile(r"arribo de la gu[ií]a|lleg[oó] a (?:Toluca|M[eé]xico)|se encuentra en (?:la )?aduana",
                        re.IGNORECASE)


def request_text(body: str, limit: int = 600) -> str:
    lines = []
    for line in body.splitlines():
        if QUOTE_MARKERS.match(line.strip()):
            break
        lines.append(line.rstrip())
    return "\n".join(lines).strip()[:limit]


def trackings_in(subject: str) -> list[str]:
    return list(dict.fromkeys(TRACKING_IN_TEXT_RE.findall(subject)))


@register
class FedexReplyParser(Parser):
    name = "fedex_reply"
    sender_pattern = re.compile(r"@fedex\.com$")
    subject_pattern = TRACKING_IN_TEXT_RE

    def parse(self, email: Email) -> list[Event]:
        trackings = trackings_in(email.subject)
        text = request_text(email.body)
        if not text:
            raise ParseError(f"{self.name}: no encontré el texto del requerimiento")
        data = {"trackings": trackings, "text": text,
                "external_agent": bool(EXTERNAL_AGENT_RE.search(text)),
                "attachments": [a.filename for a in email.attachments]}
        events = []
        if ARRIVAL_RE.search(text):
            events += [self.event(email, states.FX_AT_CUSTOMS,
                                  {"tracking": t, "description": "FedEx avisa arribo (correo)", "via": "fedex_mail"},
                                  suffix=f":arrival:{t}") for t in trackings]
        return events + [self.event(email, states.FEDEX_REQUEST, data)]


@register
class OwnDocsSentParser(Parser):
    name = "own_docs_sent"
    sender_pattern = re.compile(r".*")
    subject_pattern = TRACKING_IN_TEXT_RE

    def matches(self, email: Email) -> bool:
        return email.is_sent_by_me and bool(email.attachments) and super().matches(email)

    def parse(self, email: Email) -> list[Event]:
        data = {"trackings": trackings_in(email.subject),
                "attachments": [a.filename for a in email.attachments]}
        return [self.event(email, states.DOCS_SENT_EVT, data)]
