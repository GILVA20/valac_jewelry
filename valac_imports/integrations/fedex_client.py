"""FedEx Track API (arquitectura §6.2). OAuth client credentials, token cacheado.

Docs: https://developer.fedex.com/api/en-us/catalog/track/v1/docs.html
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import datetime

import requests

from valac_imports.config import Settings

log = logging.getLogger(__name__)

BASE_URLS = {"sandbox": "https://apis-sandbox.fedex.com", "production": "https://apis.fedex.com"}
MAX_PER_CALL = 30


class FedexError(RuntimeError):
    pass


def _error_detail(resp) -> str:
    """Código y mensaje de error de FedEx (p. ej. FORBIDDEN.ERROR); nunca incluye credenciales."""
    try:
        errors = resp.json().get("errors") or []
    except ValueError:
        return ""
    return "; ".join(f"{e.get('code', '')}: {e.get('message', '')}"[:200] for e in errors[:2])


@dataclass(frozen=True)
class Scan:
    tracking: str
    at: datetime
    event_type: str
    description: str
    exception: str
    city: str
    state: str
    country: str
    derived_code: str

    @property
    def ref_id(self) -> str:
        return f"{self.tracking}:{self.at.isoformat()}:{self.event_type}"

    @property
    def location(self) -> str:
        return ", ".join(x for x in (self.city.title() if self.city else "", self.state, self.country) if x)

    def as_payload(self) -> dict:
        return {"tracking": self.tracking, "at": self.at.isoformat(), "event_type": self.event_type,
                "description": self.description, "exception": self.exception,
                "location": self.location, "derived_code": self.derived_code}


@dataclass
class TrackInfo:
    tracking: str
    scans: list[Scan] = field(default_factory=list)
    estimated_delivery: datetime | None = None
    latest_description: str | None = None
    error: str | None = None


def _dt(raw: str | None) -> datetime | None:
    if not raw:
        return None
    return datetime.fromisoformat(raw.replace("Z", "+00:00"))


def parse_track_response(payload: dict) -> dict[str, TrackInfo]:
    out: dict[str, TrackInfo] = {}
    for complete in payload.get("output", {}).get("completeTrackResults", []):
        number = complete.get("trackingNumber", "")
        for result in complete.get("trackResults", []) or []:
            info = TrackInfo(tracking=number)
            if result.get("error"):
                err = result["error"]
                info.error = f"{err.get('code')}: {err.get('message')}"
            for ev in result.get("scanEvents", []) or []:
                at = _dt(ev.get("date"))
                if at is None:
                    continue
                loc = ev.get("scanLocation") or {}
                info.scans.append(Scan(
                    tracking=number, at=at, event_type=ev.get("eventType") or "",
                    description=ev.get("eventDescription") or "",
                    exception=ev.get("exceptionDescription") or "",
                    city=loc.get("city") or "", state=loc.get("stateOrProvinceCode") or "",
                    country=loc.get("countryCode") or "", derived_code=ev.get("derivedStatusCode") or "",
                ))
            info.scans.sort(key=lambda s: s.at)
            for d in result.get("dateAndTimes", []) or []:
                if d.get("type") == "ESTIMATED_DELIVERY":
                    info.estimated_delivery = _dt(d.get("dateTime"))
            window = (result.get("estimatedDeliveryTimeWindow") or {}).get("window") or {}
            info.estimated_delivery = info.estimated_delivery or _dt(window.get("ends"))
            latest = result.get("latestStatusDetail") or {}
            info.latest_description = latest.get("description") or latest.get("statusByLocale")
            out[number] = info
    return out


class FedexClient:
    def __init__(self, api_key: str, secret_key: str, env: str = "sandbox",
                 session: requests.Session | None = None, clock=time.monotonic) -> None:
        if env not in BASE_URLS:
            raise FedexError(f"FEDEX_ENV inválido: {env}")
        self.base = BASE_URLS[env]
        self._key, self._secret = api_key, secret_key
        self.session = session or requests.Session()
        self._clock = clock
        self._token: str | None = None
        self._expires = 0.0

    @classmethod
    def from_settings(cls, settings: Settings) -> "FedexClient":
        settings.require("FedEx Track API", "fedex_api_key", "fedex_secret_key")
        return cls(settings.fedex_api_key, settings.fedex_secret_key, settings.fedex_env)

    def token(self) -> str:
        if self._token and self._clock() < self._expires - 60:
            return self._token
        resp = self.session.post(f"{self.base}/oauth/token", timeout=20, data={
            "grant_type": "client_credentials", "client_id": self._key, "client_secret": self._secret})
        if resp.status_code != 200:
            raise FedexError(f"OAuth FedEx falló: HTTP {resp.status_code} {_error_detail(resp)}".rstrip())
        body = resp.json()
        self._token = body["access_token"]
        self._expires = self._clock() + int(body.get("expires_in", 3600))
        return self._token

    def track(self, numbers: list[str]) -> dict[str, TrackInfo]:
        out: dict[str, TrackInfo] = {}
        for i in range(0, len(numbers), MAX_PER_CALL):
            batch = numbers[i:i + MAX_PER_CALL]
            body = {"includeDetailedScans": True,
                    "trackingInfo": [{"trackingNumberInfo": {"trackingNumber": n}} for n in batch]}
            resp = self.session.post(f"{self.base}/track/v1/trackingnumbers", json=body, timeout=30,
                                     headers={"Authorization": f"Bearer {self.token()}",
                                              "X-locale": "en_US", "Content-Type": "application/json"})
            if resp.status_code == 401:
                self._token = None
                raise FedexError("FedEx devolvió 401 (token inválido)")
            if resp.status_code != 200:
                raise FedexError(f"Track API: HTTP {resp.status_code} {_error_detail(resp)}".rstrip())
            out.update(parse_track_response(resp.json()))
        return out
