"""bbva_transfer: stub hasta tener el primer correo real de BBVA (arquitectura §6.4)."""
from __future__ import annotations

import re

from valac_imports.domain.models import Email, Event
from valac_imports.parsers.base import NotSupportedYet, Parser, register


@register
class BbvaTransferParser(Parser):
    name = "bbva_transfer"
    sender_pattern = re.compile(r"bbva", re.IGNORECASE)
    subject_pattern = None

    def parse(self, email: Email) -> list[Event]:
        raise NotSupportedYet("bbva_transfer: falta un correo real de BBVA para definir el formato")
