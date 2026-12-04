"""poll_gmail: lee correos nuevos (Nivoda, FedEx, BBVA y enviados propios con adjuntos).

Usa messages.list con ventana de 3 días; la idempotencia la da
processed_messages evita repetir eventos; documentos se recuperan también en correos vistos.
"""
from __future__ import annotations

import logging

from valac_imports.jobs.engine import Engine

log = logging.getLogger(__name__)

QUERIES = (
    "from:(nivoda.com OR fedex.com) newer_than:3d",
    "from:bbva newer_than:3d",
    "in:sent to:fedex.com has:attachment newer_than:3d",
)


def poll_gmail(engine: Engine, gmail, queries=QUERIES, max_per_query: int = 200) -> dict:
    counts: dict[str, int] = {}
    ids: list[str] = []
    for q in queries:
        ids.extend(gmail.list_message_ids(q, max_results=max_per_query))
    pending = [i for i in dict.fromkeys(ids)
               if engine.documents is not None or not engine.repo.is_processed(i)]
    emails = sorted((gmail.get_email(i) for i in pending), key=lambda e: e.date)
    for email in emails:
        res = engine.process_email(email, gmail.get_attachment)
        counts[res.result] = counts.get(res.result, 0) + 1
    if counts:
        log.info("poll_gmail: %s", counts)
    return counts
