"""Rastreo FedEx vía 17TRACK API v2.2 (no requiere cuenta FedEx).

17TRACK consulta a FedEx cada 6–12 h por cada guía registrada. Leer resultados
(gettrackinfo) no gasta cupo; registrar una guía gasta 1 (cuentas nuevas: 200
gratis de una vez). La guía se registra sola la primera vez que se consulta.
Los eventos traen el texto original de FedEx, así que fedex_rules aplica igual.

Docs: https://asset.17track.net/api/document/v2.2_en/index.html
"""
from __future__ import annotations

import logging
from datetime import datetime

import requests

from valac_imports.config import Settings
from valac_imports.integrations.fedex_client import FedexError, Scan, TrackInfo

log = logging.getLogger(__name__)

BASE_URL = "https://api.17track.net/track/v2.2"
FEDEX_CARRIER = 100003
MAX_PER_CALL = 40
ALREADY_REGISTERED = -18019901
NOT_REGISTERED = -18019902
NO_INFO_YET = -18019909
# Sub-estatus de 17TRACK → código FedEx equivalente (el resto se clasifica por el texto de FedEx).
SUB_STATUS_CODES = {"Delivered_Other": "DL", "OutForDelivery_Other": "OD", "InTransit_PickedUp": "PU"}


def _dt(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def parse_track_item(item: dict) -> TrackInfo:
    """Elemento de data.accepted de gettrackinfo → TrackInfo."""
    number = item.get("number", "")
    info = TrackInfo(tracking=number)
    track_info = item.get("track_info") or {}
    seen: dict[tuple, Scan] = {}
    for provider in (track_info.get("tracking") or {}).get("providers") or []:
        for ev in provider.get("events") or []:
            at = _dt(ev.get("time_iso")) or _dt(ev.get("time_utc"))
            if at is None:
                continue
            addr = ev.get("address") or {}
            sub = ev.get("sub_status") or ""
            desc = ev.get("description") or ""
            seen.setdefault((at, desc), Scan(
                tracking=number, at=at, event_type=SUB_STATUS_CODES.get(sub, ""), description=desc,
                exception="", city=addr.get("city") or ev.get("location") or "",
                state=addr.get("state") or "", country=addr.get("country") or "", derived_code=sub))
    info.scans = sorted(seen.values(), key=lambda s: s.at)
    eta = (track_info.get("time_metrics") or {}).get("estimated_delivery_date") or {}
    info.estimated_delivery = _dt(eta.get("to")) or _dt(eta.get("from"))
    latest = track_info.get("latest_event") or {}
    info.latest_description = latest.get("description") or (track_info.get("latest_status") or {}).get("status")
    return info


def _error(rejected: dict) -> tuple[int | None, str]:
    err = rejected.get("error") or {}
    return err.get("code"), f"17TRACK {err.get('code')}: {err.get('message')}"


class Track17Client:
    def __init__(self, token: str, session: requests.Session | None = None,
                 carrier: int = FEDEX_CARRIER) -> None:
        self._token = token
        self.session = session or requests.Session()
        self.carrier = carrier

    @classmethod
    def from_settings(cls, settings: Settings) -> "Track17Client":
        settings.require("rastreo 17TRACK", "track17_token")
        return cls(settings.track17_token)

    def _post(self, endpoint: str, numbers: list[str]) -> dict:
        resp = self.session.post(f"{BASE_URL}/{endpoint}", timeout=30,
                                 json=[{"number": n, "carrier": self.carrier} for n in numbers],
                                 headers={"17token": self._token, "Content-Type": "application/json"})
        if resp.status_code != 200:
            raise FedexError(f"17TRACK {endpoint}: HTTP {resp.status_code}")
        body = resp.json()
        data = body.get("data") or {}
        errors = data.get("errors") or []
        if body.get("code") != 0 or errors:
            first = errors[0] if errors else {}
            raise FedexError(f"17TRACK {endpoint}: {first.get('code', body.get('code'))} {first.get('message', '')}".rstrip())
        return data

    def track(self, numbers: list[str]) -> dict[str, TrackInfo]:
        unique = list(dict.fromkeys(numbers))
        out: dict[str, TrackInfo] = {}
        for i in range(0, len(unique), MAX_PER_CALL):
            batch = unique[i:i + MAX_PER_CALL]
            data = self._post("gettrackinfo", batch)
            for item in data.get("accepted") or []:
                out[item["number"]] = parse_track_item(item)
            to_register = []
            for rej in data.get("rejected") or []:
                code, msg = _error(rej)
                if code == NOT_REGISTERED:
                    to_register.append(rej["number"])
                elif code == NO_INFO_YET:
                    out[rej["number"]] = TrackInfo(rej["number"], latest_description="17TRACK aún sin datos de FedEx")
                else:
                    out[rej["number"]] = TrackInfo(rej["number"], error=msg)
            if to_register:
                out.update(self._register(to_register))
        return out

    def _register(self, numbers: list[str]) -> dict[str, TrackInfo]:
        """Gasta 1 del cupo por guía. Los primeros datos llegan en minutos (siguiente poll)."""
        data = self._post("register", numbers)
        out: dict[str, TrackInfo] = {}
        for acc in data.get("accepted") or []:
            log.info("guía %s registrada en 17TRACK", acc["number"])
            out[acc["number"]] = TrackInfo(acc["number"], latest_description="registrada en 17TRACK; datos en unos minutos")
        for rej in data.get("rejected") or []:
            code, msg = _error(rej)
            out[rej["number"]] = (TrackInfo(rej["number"], latest_description="17TRACK aún sin datos de FedEx")
                                  if code == ALREADY_REGISTERED else TrackInfo(rej["number"], error=msg))
        return out
