"""nivoda_qc: "ACCIÓN REQUERIDA - Confirmación de Control de Calidad…" → QC_ACTION."""
from __future__ import annotations

import re

from valac_imports.domain import states
from valac_imports.domain.models import Email, Event
from valac_imports.parsers.base import NIVODA_SENDER, ORDER_RE, Parser, optional, register


@register
class NivodaQcParser(Parser):
    name = "nivoda_qc"
    sender_pattern = NIVODA_SENDER
    subject_pattern = re.compile(
        r"^ACCI[OÓ]N REQUERIDA - Confirmaci[oó]n de Control de Calidad.*?(LG\d+|\d{9,10})\b",
        re.IGNORECASE,
    )

    def parse(self, email: Email) -> list[Event]:
        cert = self.subject_match(email).group(1)
        return [self.event(email, states.QC_ACTION, {"cert": cert, "order": optional(ORDER_RE, email.body)})]
