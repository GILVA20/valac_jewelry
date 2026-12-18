import io
import logging
import re
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from flask import Flask
from flask_login import LoginManager, UserMixin

from valac_imports.config import load_settings
from valac_imports.documents.package import PackageError
from valac_imports.domain import states as S
from valac_imports.integrations.notify import Notifier
from valac_imports.integrations.repository import InMemoryRepo
from valac_imports.jobs.daily import daily_digest, digest_text
from valac_imports.jobs.engine import CollectingAlerts, Engine
from valac_imports.jobs.poll_gmail import poll_gmail
from valac_imports.scripts.fixtures import load_dir
from valac_imports.services import build_demo_runtime
from valac_imports.web.dashboard import EXT_KEY, bp

from .conftest import FIXTURES


class User(UserMixin):
    def __init__(self, uid, admin=True):
        self.id, self._admin = uid, admin

    @property
    def is_admin(self):
        return self._admin


@pytest.fixture
def demo(settings):
    return build_demo_runtime(settings)


def make_app(runtime=None):
    app = Flask(__name__)
    app.secret_key = "test"
    lm = LoginManager(app)
    lm.user_loader(lambda uid: User(uid, admin=(uid == "1")))
    app.register_blueprint(bp)
    if runtime is not None:
        app.extensions[EXT_KEY] = runtime
    return app


@pytest.fixture
def client(demo, monkeypatch):
    monkeypatch.setattr("valac_imports.web.dashboard._now",
                        lambda: datetime(2026, 12, 4, 18, tzinfo=timezone.utc))
    app = make_app(demo)
    c = app.test_client()
    with c.session_transaction() as s:
        s["_user_id"] = "1"
        s["_fresh"] = True
    return c


def _csrf(client, url):
    html = client.get(url).get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def _id(demo, tracking):
    return demo.repo.find_stone("tracking_number", tracking)["id"]


def test_requires_login(demo):
    assert make_app(demo).test_client().get("/admin/envios/").status_code == 401


def test_non_admin_forbidden(demo):
    c = make_app(demo).test_client()
    with c.session_transaction() as s:
        s["_user_id"] = "2"
    assert c.get("/admin/envios/").status_code == 403


def test_missing_config_shows_setup(monkeypatch):
    monkeypatch.delenv("IMPORTS_DEMO", raising=False)
    c = make_app().test_client()
    with c.session_transaction() as s:
        s["_user_id"] = "1"
    resp = c.get("/admin/envios/")
    assert resp.status_code == 503
    assert "SUPABASE_SERVICE_ROLE_KEY" in resp.get_data(as_text=True)


def test_index_lists_backfill_stones_action_first(client):
    html = client.get("/admin/envios/").get_data(as_text=True)
    assert "/static/css/admin-workspaces.css" in html
    for path in ("/admin/", "/admin/contenido/", "/admin/studio/", "/admin/cobranza/"):
        assert f'href="{path}"' in html
    for tracking in ("385527340823", "385753121814", "22348922"):
        assert tracking in html
    assert html.index("385753121814") < html.index("22348922")  # acción antes que entregada
    assert "Requieren acción" in html and "Toluca, MX" in html


def test_index_filters(client):
    html = client.get("/admin/envios/?status=DELIVERED").get_data(as_text=True)
    assert "22348922" in html and "385527340823" not in html


def test_detail_shows_checklist_payments_and_timeline(client, demo):
    html = client.get(f"/admin/envios/{_id(demo, '385527340823')}").get_data(as_text=True)
    assert 'href="/admin/envios/"' in html and "Regresar a envíos" in html
    assert "Checklist del paquete" in html
    assert "USD 1189.49 / 1189.49" in html
    assert "saldo a favor de pedido anterior" in html
    assert "Toluca, MX" in html and "Arrived at FedEx location" in html


def test_detail_unknown_id_404(client):
    assert client.get("/admin/envios/not-a-uuid").status_code == 404


def test_post_without_csrf_is_rejected(client, demo):
    sid = _id(demo, "385527340823")
    assert client.post(f"/admin/envios/{sid}/action", data={"what": "mark_sent"}).status_code == 400


@pytest.mark.parametrize("status", [S.AT_CUSTOMS, S.CUSTOMS_HOLD, S.DOCS_PENDING])
def test_rebuild_reports_missing_documents_without_success(client, demo, status):
    sid = _id(demo, "385753121814")
    demo.repo.update_stone(sid, {"status": status})
    before = demo.repo.list_documents(sid)
    token = _csrf(client, f"/admin/envios/{sid}")
    response = client.post(f"/admin/envios/{sid}/action", follow_redirects=True,
                           data={"csrf_token": token, "what": "rebuild"})
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "No se pudo armar el paquete" in html
    assert "Falta: factura comercial" in html
    assert "Hecho. Estado:" not in html
    assert demo.repo.get_stone(sid)["status"] == status
    assert demo.repo.list_documents(sid) == before


def test_rebuild_reports_package_error(client, demo, monkeypatch):
    sid = _id(demo, "385527340823")
    token = _csrf(client, f"/admin/envios/{sid}")

    def fail_retry(stone_id):
        raise PackageError("faltan documentos obligatorios")

    monkeypatch.setattr(demo.builder, "retry", fail_retry)
    response = client.post(f"/admin/envios/{sid}/action", follow_redirects=True,
                           data={"csrf_token": token, "what": "rebuild"})
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "No se pudo armar el paquete" in html
    assert "Hecho. Estado:" not in html


def test_rebuild_complete_package_still_succeeds(client, demo):
    sid = _id(demo, "385527340823")
    token = _csrf(client, f"/admin/envios/{sid}")
    response = client.post(f"/admin/envios/{sid}/action", follow_redirects=True,
                           data={"csrf_token": token, "what": "rebuild"})
    assert response.status_code == 200
    assert "Hecho. Estado: En aduana" in response.get_data(as_text=True)
    assert any(d["kind"] == "zip_package" for d in demo.repo.list_documents(sid))


def test_upload_proforma_keeps_invoice_missing(client, demo):
    sid = _id(demo, "385753121814")
    token = _csrf(client, f"/admin/envios/{sid}")
    response = client.post(f"/admin/envios/{sid}/upload", follow_redirects=True,
                           content_type="multipart/form-data", data={
                               "csrf_token": token, "kind": "proforma",
                               "file": (io.BytesIO(b"%PDF-1.4 dummy"), "proforma.pdf"),
                           })
    assert response.status_code == 200
    assert "Proforma guardado" in response.get_data(as_text=True)
    assert any(d["kind"] == "proforma" for d in demo.repo.list_documents(sid))
    assert "factura comercial" in demo.builder.check(demo.repo.get_stone(sid)).missing


@pytest.mark.parametrize("logger_name", ["hpack.hpack", "httpcore.http2", "httpx"])
def test_service_client_prevents_transport_debug_leaks(settings, monkeypatch, caplog, logger_name):
    from valac_imports.integrations import supabase_client

    client = object()
    monkeypatch.setattr(supabase_client, "_client", lambda *_: client)
    caplog.set_level(logging.DEBUG)
    for name in ("hpack", "httpcore", "httpx", logger_name):
        caplog.set_level(logging.NOTSET, logger=name)
    configured = replace(settings, supabase_url="https://example.invalid",
                         supabase_service_role_key="synthetic-service-credential")
    assert supabase_client.service_client(configured) is client
    logger = logging.getLogger(logger_name)
    logger.debug("authorization: Bearer synthetic-credential-marker")
    logger.info("GET https://example.invalid/private-resource")
    logger.warning("Transport warning remains visible")
    assert "synthetic-credential-marker" not in caplog.text
    assert "/private-resource" not in caplog.text
    assert "Transport warning remains visible" in caplog.text


def test_upload_receipt_records_payment(client, demo):
    sid = _id(demo, "385753121814")
    token = _csrf(client, f"/admin/envios/{sid}")
    resp = client.post(f"/admin/envios/{sid}/upload", content_type="multipart/form-data", data={
        "csrf_token": token, "kind": "payment_receipt", "amount": "666.99", "paid_at": "2026-11-28",
        "file": (io.BytesIO(b"%PDF-1.4 dummy"), "comprobante.pdf")})
    assert resp.status_code == 302
    assert demo.repo.get_stone(sid)["paid_total"] == Decimal("666.99")


@pytest.mark.parametrize("data,msg", [
    ({"kind": "certificate", "file": (io.BytesIO(b"x"), "virus.exe")}, "solo PDF"),
    ({"kind": "payment_receipt", "amount": "-5", "paid_at": "2026-11-28",
      "file": (io.BytesIO(b"x"), "c.pdf")}, "mayor a 0"),
    ({"kind": "otro", "file": (io.BytesIO(b"x"), "c.pdf")}, "tipo de documento"),
])
def test_upload_validation(client, demo, data, msg):
    sid = _id(demo, "385753121814")
    token = _csrf(client, f"/admin/envios/{sid}")
    resp = client.post(f"/admin/envios/{sid}/upload", content_type="multipart/form-data",
                       data={"csrf_token": token, **data}, follow_redirects=True)
    assert msg in resp.get_data(as_text=True)


def test_commercial_data_validation(client, demo):
    sid = _id(demo, "385753121814")
    token = _csrf(client, f"/admin/envios/{sid}")
    resp = client.post(f"/admin/envios/{sid}/commercial", follow_redirects=True, data={
        "csrf_token": token, "invoice_date": "2026-11-21", "commercial_value_usd": "abc"})
    assert "monto inválido" in resp.get_data(as_text=True)
    assert demo.repo.get_stone(sid)["commercial_value_usd"] is None


def test_mark_sent_moves_to_docs_sent(client, demo):
    sid = _id(demo, "385527340823")
    assert demo.repo.get_stone(sid)["status"] == S.AT_CUSTOMS
    token = _csrf(client, f"/admin/envios/{sid}")
    client.post(f"/admin/envios/{sid}/action", data={"csrf_token": token, "what": "mark_sent"})
    assert demo.repo.get_stone(sid)["status"] == S.DOCS_SENT


def test_download_zip(client, demo):
    sid = _id(demo, "385527340823")
    zdoc = [d for d in demo.repo.list_documents(sid) if d["kind"] == "zip_package"][0]
    resp = client.get(f"/admin/envios/{sid}/doc/{zdoc['id']}")
    assert resp.status_code == 200 and resp.data[:2] == b"PK"
    assert "385527340823_Oval_0.80ct_GIA-2567717179.zip" in resp.headers["Content-Disposition"]


def test_config_page_and_static_upload_validation(client):
    html = client.get("/admin/envios/config").get_data(as_text=True)
    assert "INE" in html and "Correos a revisar" in html
    token = _csrf(client, "/admin/envios/config")
    resp = client.post("/admin/envios/config", content_type="multipart/form-data", follow_redirects=True,
                       data={"csrf_token": token, "kind": "firma", "file": (io.BytesIO(b"x"), "firma.jpg")})
    assert "PNG" in resp.get_data(as_text=True)


# ------------------------------------------------------------------ jobs

def test_digest_and_hold_reminder():
    repo = InMemoryRepo()
    alerts = CollectingAlerts()
    now = datetime(2026, 12, 5, 14, 30, tzinfo=timezone.utc)
    repo.create_stone({"nivoda_order": "NIV-1", "tracking_number": "111", "status": S.CUSTOMS_HOLD,
                       "action_required": True, "action_reason": "FedEx retuvo el envío en aduana",
                       "status_changed_at": now - timedelta(days=2, hours=1)})
    repo.create_stone({"nivoda_order": "NIV-2", "status": S.DELIVERED, "status_changed_at": now - timedelta(days=1)})
    text = daily_digest(repo, alerts, now)
    assert "Requieren acción" in text and "111: CUSTOMS_HOLD día 3" in text
    assert "Entregadas este mes: 1" in text
    assert any(r.startswith("hold_reminder:") and "día 3 en aduana" in m for _, r, m in alerts.sent)


def test_digest_value_limit_warning():
    repo = InMemoryRepo()
    alerts = CollectingAlerts()
    repo.create_stone({"nivoda_order": "NIV-3", "invoice_total": Decimal("2400.00")})
    daily_digest(repo, alerts, datetime(2026, 12, 5, tzinfo=timezone.utc), simplified_limit="2500")
    assert any(r == "value_limit" and "cerca del límite" in m for _, r, m in alerts.sent)


def test_digest_with_no_stones():
    assert "Sin piedras activas" in digest_text([], datetime(2026, 12, 5, tzinfo=timezone.utc))


class FakeSession:
    def __init__(self):
        self.posts = []

    def post(self, url, **kw):
        self.posts.append((url, kw))

        class R:
            def raise_for_status(self):
                return None
        return R()


def test_notifier_dry_run_and_dedupe(monkeypatch):
    repo = InMemoryRepo()
    session = FakeSession()
    n = Notifier(load_settings(), repo, session)
    t0 = datetime(2026, 12, 5, tzinfo=timezone.utc)
    assert n.dry_run
    assert n.alert("s1", "at_customs", "llegó", now=t0)
    assert not n.alert("s1", "at_customs", "llegó", now=t0 + timedelta(hours=11))
    assert n.alert("s1", "at_customs", "llegó", now=t0 + timedelta(hours=13))
    assert session.posts == []


def test_notifier_posts_to_ntfy_when_enabled(monkeypatch):
    monkeypatch.setenv("NTFY_TOPIC", "valac-test-topic")
    monkeypatch.setenv("NOTIFY_DRY_RUN", "0")
    session = FakeSession()
    n = Notifier(load_settings(), InMemoryRepo(), session)
    n.alert("s1", "qc", "Nivoda pide QC")
    url, kw = session.posts[0]
    assert url == "https://ntfy.sh/valac-test-topic" and kw["data"] == "Nivoda pide QC".encode()


class FakeGmail:
    def __init__(self):
        self.emails = {e.message_id: e for e in load_dir(FIXTURES)}
        self.fetched = []

    def list_message_ids(self, query, max_results=200):
        return list(self.emails) if "nivoda" in query else []

    def get_email(self, mid):
        self.fetched.append(mid)
        return self.emails[mid]

    def get_attachment(self, mid, aid):
        raise AssertionError("los fixtures traen los bytes")


def test_poll_gmail_processes_once():
    engine = Engine(InMemoryRepo(), CollectingAlerts(), customs_port="Toluca")
    gmail = FakeGmail()
    first = poll_gmail(engine, gmail)
    assert first.get("ok", 0) >= 15 and len(engine.repo.list_stones()) == 3
    gmail.fetched.clear()
    assert poll_gmail(engine, gmail) == {}
    assert gmail.fetched == []  # ya procesados: ni se descargan


def test_payment_split_across_two_stones():
    engine = Engine(InMemoryRepo(), CollectingAlerts())
    a = engine.repo.create_stone({"nivoda_order": "NIV-A", "invoice_total": Decimal("800.00")})
    b = engine.repo.create_stone({"nivoda_order": "NIV-B", "invoice_total": Decimal("389.49")})
    payment = engine.repo.add_payment(Decimal("1189.49"), None, "Nivoda Limited", None, None)
    engine.allocate_payment(payment["id"], a["id"], "800.00", None)
    engine.allocate_payment(payment["id"], b["id"], "389.49", "resto de la transferencia")
    assert engine.repo.get_stone(a["id"])["paid_total"] == Decimal("800.00")
    assert engine.repo.get_stone(b["id"])["paid_total"] == Decimal("389.49")


def test_worker_schedules_jobs_and_retries_pending(settings):
    from valac_imports import worker

    rt = build_demo_runtime(settings)
    sched = worker.build_scheduler(rt)
    assert {j.id for j in sched.get_jobs()} == {"poll_gmail", "poll_fedex", "build_package", "daily_digest"}
    princess = rt.repo.find_stone("tracking_number", "385753121814")
    assert princess["status"] == S.DOCS_PENDING
    worker.job_build_pending(rt)  # sigue incompleto → no cambia ni truena
    assert rt.repo.get_stone(princess["id"])["status"] == S.DOCS_PENDING


def test_worker_without_supabase_exits_clearly(capsys):
    from valac_imports import worker

    assert worker.main(["--once"]) == 2
    assert "SUPABASE_SERVICE_ROLE_KEY" in capsys.readouterr().err


def test_notification_opens_fedex_tracking_and_dashboard(monkeypatch):
    monkeypatch.setenv("NTFY_TOPIC", "valac-test-topic")
    monkeypatch.setenv("NOTIFY_DRY_RUN", "0")
    monkeypatch.setenv("IMPORTS_PUBLIC_URL", "https://www.valacjoyas.com/")
    repo = InMemoryRepo()
    stone = repo.create_stone({"nivoda_order": "NIV-1", "tracking_number": "385866802913"})
    session = FakeSession()
    Notifier(load_settings(), repo, session).alert(stone["id"], "at_customs", "llegó a Toluca")
    headers = session.posts[0][1]["headers"]
    assert headers["Click"] == "https://www.fedex.com/fedextrack/?trknbr=385866802913"
    assert headers["Actions"] == ("view, Ver en FedEx, https://www.fedex.com/fedextrack/?trknbr=385866802913; "
                                  f"view, Abrir en VALAC, https://www.valacjoyas.com/admin/envios/{stone['id']}")


def test_detail_guia_links_to_fedex(client, demo):
    html = client.get(f"/admin/envios/{_id(demo, '385527340823')}").get_data(as_text=True)
    assert 'href="https://www.fedex.com/fedextrack/?trknbr=385527340823"' in html


def test_last_30_days_use_order_event_not_backfill_creation_date(client, demo):
    now = datetime(2026, 12, 4, 18, tzinfo=timezone.utc)
    for order, purchased in (
        ("NIV-RECENT", datetime(2026, 11, 5, 6, tzinfo=timezone.utc)),
        ("NIV-OLD", datetime(2026, 11, 5, 5, 59, tzinfo=timezone.utc)),
    ):
        stone = demo.repo.create_stone({"nivoda_order": order, "created_at": now,
                                       "status": S.CUSTOMS_HOLD, "action_required": True})
        demo.repo.add_event(stone["id"], S.ORDER_CREATED, None, S.ORDERED, "gmail", order, {}, purchased)
    html = client.get("/admin/envios/").get_data(as_text=True)
    assert 'data-order="NIV-RECENT"' in html
    assert 'data-order="NIV-OLD"' not in html
    assert "con acción pendiente fuera del periodo" in html
    all_html = client.get("/admin/envios/?period=all").get_data(as_text=True)
    assert 'data-order="NIV-OLD"' in all_html


def test_dashboard_fragment_and_filters_share_results(client):
    html = client.get("/admin/envios/?status=DELIVERED&fragment=1").get_data(as_text=True)
    assert "<!doctype" not in html
    assert "22348922" in html and "385527340823" not in html
    assert "Actividad del periodo" in html and "Hitos registrados" in html
    assert "shipment-filters" not in html
    assert client.get("/admin/envios/?period=wrong").status_code == 400
    assert client.get("/admin/envios/?month=2026-13").status_code == 400
    assert client.get("/admin/envios/?status=wrong").status_code == 400
    monthly = client.get("/admin/envios/?month=2026-11&origin=lab_grown").get_data(as_text=True)
    assert "Mes 2026-11" in monthly and "22348922" in monthly
    assert "385527340823" not in monthly


def test_dashboard_document_links_and_protected_library(client, demo):
    sid = _id(demo, "385527340823")
    cert = next(d for d in demo.repo.list_documents(sid) if d["kind"] == "certificate")
    html = client.get("/admin/envios/").get_data(as_text=True)
    assert f'/admin/envios/{sid}/doc/{cert["id"]}' in html
    assert client.get("/admin/envios/library/ine").data[:3] == b"\xff\xd8\xff"
    assert client.get("/admin/envios/library/csf").data.startswith(b"%PDF")
    assert client.get("/admin/envios/library/firma").status_code == 404
    response = client.get("/admin/envios/library/ine")
    assert response.headers["Cache-Control"] == "private, no-store"
    assert make_app(demo).test_client().get("/admin/envios/library/ine").status_code == 401


def test_dashboard_has_no_inferred_timeline_or_unfiltered_counts():
    from valac_imports.web.presentation import dashboard_data

    now = datetime(2026, 12, 4, 18, tzinfo=timezone.utc)
    stones = [{"id": "a", "status": S.DELIVERED}, {"id": "b", "status": S.CUSTOMS_HOLD,
                                                "action_required": True}]
    histories = {
        "a": [{"event_type": S.ORDER_CREATED, "occurred_at": now},
              {"event_type": S.FX_DELIVERED, "to_status": S.DELIVERED, "occurred_at": now}],
        "b": [{"event_type": S.ORDER_CREATED, "occurred_at": now}],
    }
    data = dashboard_data(stones, histories, now=now, timezone_name="America/Mexico_City",
                          status=S.DELIVERED)
    assert data["counters"] == {"action": 0, "transit": 0, "delivered": 1}
    assert data["activity_total"] == 2
    assert data["timelines"]["a"][0]["at"] is not None
    assert all(step["at"] is None for step in data["timelines"]["a"][1:-1])
    assert data["timelines"]["a"][-1]["at"] is not None
    data = dashboard_data([{"id": "missing", "status": S.ORDERED, "created_at": now}],
                          {"missing": []}, now=now, timezone_name="America/Mexico_City")
    assert not data["stones"] and data["activity_total"] == 0


def test_detail_reports_document_recovery_failure(client, demo):
    sid = _id(demo, "385527340823")
    demo.repo.add_event(sid, "DOCUMENT_RECOVERY_FAILED", None, None, "system", "recovery-error",
                        {"reason": "host_not_allowed", "reference": "link:hash"},
                        datetime(2026, 12, 4, tzinfo=timezone.utc))
    html = client.get(f"/admin/envios/{sid}").get_data(as_text=True)
    assert "No se pudo recuperar el documento: host_not_allowed" in html
