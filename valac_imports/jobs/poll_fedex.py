"""poll_fedex: consulta la Track API para guías activas y alimenta el engine.

Frecuencia por piedra: cada 2 h; cada 20 min de la aduana a la entrega
(AT_CUSTOMS, DOCS_*, CUSTOMS_HOLD, RELEASED, OUT_FOR_DELIVERY).
Cada scan se registra una sola vez (ref_id = guía:fecha:código). Los scans
tardíos que no avanzan quedan registrados sin cambiar el estado.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from valac_imports.domain import states as S
from valac_imports.domain.fedex_rules import classify_scan
from valac_imports.domain.models import Event
from valac_imports.integrations.fedex_client import FedexError, TrackInfo
from valac_imports.jobs.engine import Engine

log = logging.getLogger(__name__)

SLOW = timedelta(hours=2)
FAST = timedelta(minutes=20)


def is_due(stone: dict, now: datetime) -> bool:
    if stone["status"] not in S.TRACKABLE_STATES or not stone.get("tracking_number"):
        return False
    last = stone.get("fedex_polled_at")
    interval = FAST if stone["status"] in S.FAST_POLL_STATES else SLOW
    return last is None or now - last >= interval


def apply_track_info(engine: Engine, stone: dict, info: TrackInfo, now: datetime) -> dict:
    repo = engine.repo
    if info.error:
        log.warning("FedEx %s: %s", stone["tracking_number"], info.error)
        repo.add_event(stone["id"], "FX_ERROR", stone["status"], None, "fedex_api",
                       f"error:{now.date().isoformat()}:{info.error[:40]}", {"error": info.error}, now)
        return repo.update_stone(stone["id"], {"fedex_polled_at": now})
    for scan in info.scans:
        if repo.has_event(stone["id"], "fedex_api", scan.ref_id):
            continue
        ev_type = classify_scan(scan.event_type, scan.description, scan.exception, scan.city,
                                stone.get("customs_port"))
        stone = engine.transition(repo.get_stone(stone["id"]),
                                  Event(ev_type, "fedex_api", scan.ref_id, scan.at, scan.as_payload()))
    updates: dict = {"fedex_polled_at": now}
    if info.scans:
        last = info.scans[-1]
        updates.update(last_scan_desc=last.description or last.exception or last.event_type,
                       last_scan_location=last.location or None, last_scan_at=last.at)
    if info.estimated_delivery:
        updates["estimated_delivery"] = info.estimated_delivery
    return repo.update_stone(stone["id"], updates)


def poll_fedex(engine: Engine, client, now: datetime, force: bool = False) -> dict:
    stones = [s for s in engine.repo.list_stones()
              if (force and s["status"] in S.TRACKABLE_STATES and s.get("tracking_number")) or is_due(s, now)]
    if not stones:
        return {"polled": 0}
    try:
        results = client.track([s["tracking_number"] for s in stones])
    except FedexError as exc:
        log.error("poll_fedex: %s", exc)
        return {"polled": 0, "error": str(exc)}
    updated = 0
    for stone in stones:
        info = results.get(stone["tracking_number"])
        if info is None:
            continue
        apply_track_info(engine, stone, info, now)
        updated += 1
    return {"polled": updated}
