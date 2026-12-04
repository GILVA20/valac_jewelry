"""Tabla de reglas: scan de FedEx → evento del sistema (arquitectura §7.3).

Reglas en orden de prioridad; la primera que coincide gana. FedEx cambia sus
textos: agrega reglas aquí (no ifs sueltos) y guarda los scans en payload.
Códigos de evento FedEx: DL entregado, OD en ruta de entrega, CD retraso de
despacho, CC despachado, CP despacho en proceso, AR llegó, DP salió, PU
recolectado, IT en tránsito, SE excepción…
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from valac_imports.domain import states as S


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in text if not unicodedata.combining(c)).lower()


@dataclass(frozen=True)
class Rule:
    event: str
    codes: frozenset[str] = frozenset()
    pattern: re.Pattern | None = None
    at_customs_city: bool = False  # además exige que el scan sea en la ciudad de la aduana

    def matches(self, code: str, text: str, city_is_port: bool) -> bool:
        hit = (code in self.codes) or bool(self.pattern and self.pattern.search(text))
        return hit and (city_is_port or not self.at_customs_city)


def _re(p: str) -> re.Pattern:
    return re.compile(p, re.IGNORECASE)


RULES: tuple[Rule, ...] = (
    Rule(S.FX_DELIVERED, frozenset({"DL"}), _re(r"\bdelivered\b|\bentregado\b")),
    Rule(S.FX_OUT_FOR_DELIVERY, frozenset({"OD"}), _re(r"on fedex vehicle for delivery|out for delivery|en (el )?vehiculo .*entrega")),
    # "International shipment release - Export" (sale del país de origen) usa el mismo código CC: no es liberación.
    Rule(S.FX_IN_TRANSIT, pattern=_re(r"release[\s\-–—]*export|liberacion .*exportacion")),
    Rule(S.FX_CUSTOMS_HOLD, frozenset({"CD"}),
         _re(r"clearance delay|import pending|importer id|retraso en (la )?(liberacion|despacho)|"
             r"pendiente de importacion|se requiere .*importador|held .*customs|retenido")),
    Rule(S.FX_RELEASED, frozenset({"CC"}),
         _re(r"international shipment release[\s\-–—]*import\b(?![\s\-–—]*pending)|\breleased\b|liberado|"
             r"liberacion internacional .*importacion")),
    Rule(S.FX_AT_CUSTOMS, frozenset({"CP"}), _re(r"clearance in progress|despacho en proceso|"
                                                 r"available for clearance|disponible para (?:el )?despacho")),
    # Texto que Nivoda reenvía en "Actualización de envío" (dic 2026).
    Rule(S.FX_AT_CUSTOMS, pattern=_re(r"awaiting (?:customs )?clearance|arrived at the destination|"
                                      r"en espera de(?:l)? despacho")),
    Rule(S.FX_AT_CUSTOMS, frozenset({"AR", "AF", "FD", "SF", "PL"}),
         _re(r"arrived at|at destination sort facility|llego a|en instalaciones"), at_customs_city=True),
    Rule(S.FX_AT_CUSTOMS, pattern=_re(r"at destination sort facility")),
    Rule(S.FX_IN_TRANSIT, frozenset({"PU", "DP", "IT", "AR", "AF", "LO", "PL", "PF", "EA", "OF", "SF", "AA", "IX"}),
         _re(r"picked up|left fedex|departed|in transit|on the way|arrived at|en transito|en camino|recolectado|salio")),
)


def classify_scan(event_type: str, description: str, exception: str, city: str,
                  customs_port: str | None) -> str:
    text = normalize(f"{description} {exception}")
    city_is_port = bool(customs_port) and normalize(customs_port) in normalize(city)
    for rule in RULES:
        if rule.matches((event_type or "").upper(), text, city_is_port):
            return rule.event
    return S.FX_UNMAPPED
