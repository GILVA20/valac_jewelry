from datetime import datetime, timedelta, timezone

import pytest

from valac_imports.domain import states as S
from valac_imports.domain.fedex_rules import classify_scan
from valac_imports.domain.models import Event
from valac_imports.integrations.fedex_client import FedexClient, parse_track_response
from valac_imports.integrations.repository import InMemoryRepo
from valac_imports.jobs.engine import CollectingAlerts, Engine
from valac_imports.jobs.poll_fedex import is_due, poll_fedex
from valac_imports.scripts.fixtures import load_dir

from .conftest import FIXTURES

TRK = "385527340823"
SCANS = [
    ("2026-11-30T18:00:00-06:00", "PU", "Picked up", "MUMBAI", "IN"),
    ("2026-12-01T02:00:00-06:00", "DP", "Left FedEx origin facility", "MUMBAI", "IN"),
    ("2026-12-01T20:00:00-06:00", "AR", "Arrived at FedEx location", "MEMPHIS", "US"),
    ("2026-12-02T08:00:00-06:00", "AR", "Arrived at FedEx location", "TOLUCA", "MX"),
    ("2026-12-02T12:00:00-06:00", "CD", "Clearance delay - Import", "TOLUCA", "MX"),
    ("2026-12-03T10:00:00-06:00", "CC", "International shipment release – Import", "TOLUCA", "MX"),
    ("2026-12-04T09:00:00-06:00", "OD", "On FedEx vehicle for delivery", "PACHUCA", "MX"),
    ("2026-12-04T15:00:00-06:00", "DL", "Delivered", "PACHUCA", "MX"),
]


def track_payload(scans, tracking=TRK, eta="2026-12-04T20:00:00-06:00"):
    events = [{"date": d, "eventType": c, "eventDescription": desc, "derivedStatusCode": c,
               "scanLocation": {"city": city, "countryCode": cc}} for d, c, desc, city, cc in reversed(scans)]
    return {"output": {"completeTrackResults": [{"trackingNumber": tracking, "trackResults": [{
        "scanEvents": events, "dateAndTimes": [{"type": "ESTIMATED_DELIVERY", "dateTime": eta}],
        "latestStatusDetail": {"description": scans[-1][2] if scans else ""}}]}]}}


class FakeFedex:
    def __init__(self):
        self.payload = None
        self.calls = []

    def track(self, numbers):
        self.calls.append(list(numbers))
        return parse_track_response(self.payload)


@pytest.fixture
def engine():
    eng = Engine(InMemoryRepo(), CollectingAlerts(), customs_port="Toluca")
    for email in load_dir(FIXTURES):
        eng.process_email(email)
    return eng


def _oval(engine):
    return engine.repo.find_stone("tracking_number", TRK)


def _now(i):
    return datetime(2026, 12, 5, tzinfo=timezone.utc) + timedelta(hours=3 * i)


@pytest.mark.parametrize("code,desc,city,expected", [
    ("PU", "Picked up", "MUMBAI", S.FX_IN_TRANSIT),
    ("AR", "Arrived at FedEx location", "MEMPHIS", S.FX_IN_TRANSIT),
    ("AR", "Arrived at FedEx location", "TOLUCA", S.FX_AT_CUSTOMS),
    ("AR", "Llegó a las instalaciones de FedEx", "Toluca de Lerdo", S.FX_AT_CUSTOMS),
    ("SF", "At destination sort facility", "MEXICO CITY", S.FX_AT_CUSTOMS),
    ("CD", "Clearance delay - Import", "TOLUCA", S.FX_CUSTOMS_HOLD),
    ("SE", "International shipment release - Import pending", "TOLUCA", S.FX_CUSTOMS_HOLD),
    ("SE", "Importer ID required", "TOLUCA", S.FX_CUSTOMS_HOLD),
    ("CC", "International shipment release – Import", "TOLUCA", S.FX_RELEASED),
    ("XX", "International shipment release - Import", "TOLUCA", S.FX_RELEASED),
    ("OD", "On FedEx vehicle for delivery", "PACHUCA", S.FX_OUT_FOR_DELIVERY),
    ("DL", "Delivered", "PACHUCA", S.FX_DELIVERED),
    ("OC", "Shipment information sent to FedEx", "", S.FX_UNMAPPED),
])
def test_fedex_rules(code, desc, city, expected):
    assert classify_scan(code, desc, "", city, "Toluca") == expected


def test_shipped_to_delivered_with_customs_hold_and_late_scans(engine):
    fx = FakeFedex()
    # 1) en camino → llega a Toluca
    fx.payload = track_payload(SCANS[:4])
    poll_fedex(engine, fx, _now(0))
    stone = _oval(engine)
    assert stone["status"] == S.AT_CUSTOMS and stone["action_required"]
    assert stone["last_scan_location"] == "Toluca, MX"
    assert stone["estimated_delivery"] == datetime.fromisoformat("2026-12-04T20:00:00-06:00")
    # 2) Gil manda documentos; FedEx retiene después (excepción: DOCS_SENT → CUSTOMS_HOLD)
    engine.transition(_oval(engine), Event(S.DOCS_SENT_EVT, "gmail", "sent-1", _now(1)))
    fx.payload = track_payload(SCANS[:5])
    poll_fedex(engine, fx, _now(1))
    assert _oval(engine)["status"] == S.CUSTOMS_HOLD
    # 3) liberado
    fx.payload = track_payload(SCANS[:6])
    poll_fedex(engine, fx, _now(2))
    stone = _oval(engine)
    assert stone["status"] == S.RELEASED and not stone["action_required"]
    # 4) scan tardío (anterior, nuevo para nosotros) no regresa el estado
    late = ("2026-12-02T09:00:00-06:00", "AR", "Arrived at FedEx location", "TOLUCA", "MX")
    fx.payload = track_payload(SCANS[:4] + [late] + SCANS[4:6])
    poll_fedex(engine, fx, _now(3))
    assert _oval(engine)["status"] == S.RELEASED
    late_events = [e for e in engine.repo.list_events(stone["id"]) if e["ref_id"] and "09:00" in e["ref_id"]]
    assert late_events and late_events[0]["to_status"] is None
    # 5) en ruta → entregado
    fx.payload = track_payload(SCANS)
    poll_fedex(engine, fx, _now(4))
    stone = _oval(engine)
    assert stone["status"] == S.DELIVERED and stone["last_scan_desc"] == "Delivered"
    path = [e["to_status"] for e in engine.repo.list_events(stone["id"]) if e["to_status"]]
    assert path == [S.ORDERED, S.PAID, S.SHIPPED, S.IN_TRANSIT, S.AT_CUSTOMS, S.DOCS_SENT,
                    S.CUSTOMS_HOLD, S.RELEASED, S.OUT_FOR_DELIVERY, S.DELIVERED]
    # alertas: llegada a aduana y retención
    reasons = {r for _, r, _ in engine.alerts.sent}
    assert {"at_customs", "customs_hold"} <= reasons


def test_scans_are_not_duplicated(engine):
    fx = FakeFedex()
    fx.payload = track_payload(SCANS[:4])
    poll_fedex(engine, fx, _now(0))
    n = len(engine.repo.events)
    poll_fedex(engine, fx, _now(1), force=True)
    assert len(engine.repo.events) == n


def test_poll_frequency(engine):
    stone = _oval(engine)
    now = _now(0)
    assert is_due(stone, now)
    assert not is_due({**stone, "fedex_polled_at": now - timedelta(hours=1)}, now)
    assert is_due({**stone, "status": S.AT_CUSTOMS, "fedex_polled_at": now - timedelta(minutes=31)}, now)
    assert not is_due({**stone, "status": S.DELIVERED}, now)


def test_tracking_error_does_not_crash(engine):
    fx = FakeFedex()
    fx.payload = {"output": {"completeTrackResults": [{"trackingNumber": TRK, "trackResults": [
        {"error": {"code": "TRACKING.TRACKINGNUMBER.NOTFOUND", "message": "not found"}}]}]}}
    poll_fedex(engine, fx, _now(0))
    stone = _oval(engine)
    assert stone["status"] == S.SHIPPED and stone["fedex_polled_at"] == _now(0)


class FakeResp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


class FakeSession:
    def __init__(self):
        self.posts = []

    def post(self, url, **kw):
        self.posts.append((url, kw))
        if url.endswith("/oauth/token"):
            return FakeResp(200, {"access_token": "tok", "expires_in": 3600})
        numbers = [t["trackingNumberInfo"]["trackingNumber"] for t in kw["json"]["trackingInfo"]]
        return FakeResp(200, {"output": {"completeTrackResults": [
            {"trackingNumber": n, "trackResults": [{"scanEvents": []}]} for n in numbers]}})


def test_fedex_client_caches_token_and_batches_by_30():
    session = FakeSession()
    client = FedexClient("k", "s", "sandbox", session=session, clock=lambda: 1000.0)
    numbers = [str(100000000000 + i) for i in range(45)]
    assert set(client.track(numbers)) == set(numbers)
    urls = [u for u, _ in session.posts]
    assert urls.count("https://apis-sandbox.fedex.com/oauth/token") == 1
    assert urls.count("https://apis-sandbox.fedex.com/track/v1/trackingnumbers") == 2
    track_call = session.posts[1][1]
    assert track_call["json"]["includeDetailedScans"] is True
    assert track_call["headers"]["Authorization"] == "Bearer tok"
