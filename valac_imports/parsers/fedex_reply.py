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
# Propuesta de despacho con agente externo (formatos reales: "Carta tránsito", "Carta general de
# especificaciones", DICEX). "Ya se enviaron al agente aduanal" NO cuenta: es el agente de FedEx.
EXTERNAL_AGENT_RE = re.compile(
    r"carta (?:de )?tr[aá]nsito|carta general de especificaciones|DICEX|agente (?:aduanal )?externo",
    re.IGNORECASE)
# Aviso de llegada: "notificarle el arribo de la guía a Toluca" / "el arribo a Toluca del embarque".
ARRIVAL_RE = re.compile(r"\barribo\b|lleg[oó] a (?:Toluca|M[eé]xico)|se encuentra en (?:la )?aduana",
                        re.IGNORECASE)
# Solo marcan acción los mensajes que piden algo; "Confirmo de recibido…" queda en el historial.
REQUEST_RE = re.compile(
    r"favor de|por favor|apoy(?:o|arme|arnos)|necesit|requier|requisit|solicit|faltan?te|"
    r"env[ií](?:e|ar|arnos)\b|adjunt(?:e|ar)\b|compart(?:a|ir|iendo)\b|proporcion(?:e|ar)\b|"
    r"comprobante|\bINE\b|\bCSF\b|\bcarta\b|firmad|retorno|abandono|impuesto|si cuenta con|\?",
    re.IGNORECASE)
NO_ACTION_RE = re.compile(r"caso omiso", re.IGNORECASE)
# Cierre del mensaje: lo que sigue es firma/aviso legal y no se usa para decidir.
CLOSING_RE = re.compile(
    r"^(?:saludos|quedo (?:pendiente|atent)|cualquier duda|atentamente|un saludo|sin m[aá]s|gracias[!.]*$)",
    re.IGNORECASE)
GREETING_RE = re.compile(r"^(?:buen|hola|estimad)", re.IGNORECASE)


def request_text(body: str, limit: int = 600) -> str:
    lines = []
    for line in body.splitlines():
        if QUOTE_MARKERS.match(line.strip()):
            break
        lines.append(line.rstrip())
    return "\n".join(lines).strip()[:limit]


def trackings_in(subject: str) -> list[str]:
    return list(dict.fromkeys(TRACKING_IN_TEXT_RE.findall(subject)))


def core_lines(text: str) -> list[str]:
    """Líneas del mensaje sin saludo ni firma (corta en 'Saludos', 'Quedo pendiente…')."""
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if CLOSING_RE.match(line):
            break
        if not GREETING_RE.match(line):
            out.append(line)
    return out


def classify_reply(text: str) -> dict:
    lines = core_lines(text)
    core = "\n".join(lines)
    arrival = bool(ARRIVAL_RE.search(core))
    external = bool(EXTERNAL_AGENT_RE.search(core))
    needs = (arrival or external or bool(REQUEST_RE.search(core))) and not NO_ACTION_RE.search(core)
    request_line = next((ln for ln in lines if REQUEST_RE.search(ln) and not ARRIVAL_RE.search(ln)), None)
    return {"arrival": arrival, "external_agent": external, "needs_action": needs,
            "request_line": (request_line or (lines[0] if lines else ""))[:160]}


def commercial_events(parser: Parser, email: Email, trackings: list[str]) -> list[Event]:
    """COMMERCIAL_INVOICE por cada factura comercial PDF adjunta (datos de la carta Art. 54)."""
    from valac_imports.documents.commercial_invoice import parse_commercial_invoice
    from valac_imports.documents.pdf_text import is_pdf, pdf_text

    events, seen = [], set()
    for att in email.attachments:
        if not (att.data and is_pdf(att.filename, att.mime_type)):
            continue
        text = pdf_text(att.data)
        info = parse_commercial_invoice(text)
        if info is None or info["number"] in seen:
            continue
        seen.add(info["number"])
        in_pdf = [t for t in trackings if t in text]
        events.append(parser.event(email, states.COMMERCIAL_INVOICE,
                                   {**info, "trackings": in_pdf or trackings, "filename": att.filename},
                                   suffix=f":ci:{info['number']}"))
    return events


@register
class FedexReplyParser(Parser):
    name = "fedex_reply"
    sender_pattern = re.compile(r"@fedex\.com$")
    subject_pattern = TRACKING_IN_TEXT_RE
    wants_attachments = True

    def parse(self, email: Email) -> list[Event]:
        trackings = trackings_in(email.subject)
        text = request_text(email.body)
        if not text:
            raise ParseError(f"{self.name}: no encontré el texto del requerimiento")
        info = classify_reply(text)
        data = {"trackings": trackings, "text": text, "external_agent": info["external_agent"],
                "needs_action": info["needs_action"], "request_line": info["request_line"],
                "attachments": [a.filename for a in email.attachments]}
        # Primero la factura comercial: así la carta tiene sus datos cuando el arribo arma el paquete.
        events = commercial_events(self, email, trackings)
        if info["arrival"]:
            events += [self.event(email, states.FX_AT_CUSTOMS,
                                  {"tracking": t, "description": "FedEx avisa arribo (correo)", "via": "fedex_mail"},
                                  suffix=f":arrival:{t}") for t in trackings]
        return events + [self.event(email, states.FEDEX_REQUEST, data)]


@register
class OwnDocsSentParser(Parser):
    name = "own_docs_sent"
    sender_pattern = re.compile(r".*")
    subject_pattern = TRACKING_IN_TEXT_RE
    wants_attachments = True

    def matches(self, email: Email) -> bool:
        return email.is_sent_by_me and bool(email.attachments) and super().matches(email)

    def parse(self, email: Email) -> list[Event]:
        trackings = trackings_in(email.subject)
        data = {"trackings": trackings, "attachments": [a.filename for a in email.attachments]}
        return commercial_events(self, email, trackings) + [self.event(email, states.DOCS_SENT_EVT, data)]
