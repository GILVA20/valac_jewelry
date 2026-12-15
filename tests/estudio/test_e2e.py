"""Flujos completos con todo simulado: Supabase (doble PostgREST), Storage, catálogo, Gemini falso y WhatsApp.

Se valida el comportamiento observable día por día (lo que Gil recibe y lo que queda en la base), no la
implementación interna.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
from collections import Counter
from datetime import date, timedelta

import pytest
from flask import Blueprint, Flask
from flask_login import LoginManager, UserMixin

from valac_estudio.catalog import SupabaseCatalog
from valac_estudio.config import Config
from valac_estudio.daily import run_daily
from valac_estudio.llm import FakeProvider, QuotaError, _png
from valac_estudio.repo import SupabaseRepo
from valac_estudio.services import build_services
from valac_estudio.web import EXT_KEY
from valac_estudio.web.dashboard import bp as dashboard_bp
from valac_estudio.web.webhook import bp as webhook_bp

from .conftest import make_env
from .fakes import FakeHTTP, FakeSupabase

pytestmark = pytest.mark.e2e

WEEK = [date(2026, 12, 10) + timedelta(days=i) for i in range(7)]  # jueves 10 → miércoles 16
PRODUCTS = [
    {"id": 7, "nombre": "Solitario Aurea", "descripcion": "Solitario clásico", "tipo_producto": "anillo",
     "genero": "mujer", "tipo_oro": "18k amarillo", "imagen": "https://cdn.valac/products/IMG_8801.webp",
     "destacado": True, "stock_total": 1},
    {"id": 3, "nombre": "Cadena Torsal", "descripcion": "", "tipo_producto": "cadena", "genero": "mujer",
     "tipo_oro": "14k", "imagen": "https://cdn.valac/products/IMG_0451.webp", "destacado": False, "stock_total": 2},
]


class Admin(UserMixin):
    id = "1"
    is_admin = True


class Clock:
    def __init__(self, today: date) -> None:
        self.today = today


@pytest.fixture
def clock(monkeypatch) -> Clock:
    c = Clock(WEEK[0])
    monkeypatch.setattr(Config, "today", lambda self: c.today)
    return c


def _world(tmp_path, mode: str, **extra_env):
    cfg = Config.from_env(make_env(
        tmp_path, ESTUDIO_DEMO="0", SUPABASE_URL="https://proj.supabase.co", SUPABASE_SERVICE_ROLE_KEY="srk",
        CDN_BASE_URL="https://cdn.valac/products/", WHATSAPP_MODE=mode, WHATSAPP_DRY_RUN="", WHATSAPP_TOKEN="tok",
        WHATSAPP_PHONE_NUMBER_ID="1234", **extra_env,
    ))
    db, http = FakeSupabase(), FakeHTTP()
    db.seed("products", PRODUCTS)
    for p in PRODUCTS:
        http.photos[p["imagen"]] = (200, _png(4, 4, (180, 150, 90)))
    llm = FakeProvider()
    services = build_services(cfg, repo=SupabaseRepo(db.view("estudio")), catalog=SupabaseCatalog(db.view("public")),
                              llm=llm, http=http, sync_jobs=True)
    return services, db, http, llm


def _app(services) -> Flask:
    app = Flask(__name__)
    app.config.update(SECRET_KEY="e2e", TESTING=True)
    login = LoginManager(app)
    login.login_view = "auth.login"
    login.user_loader(lambda uid: Admin() if uid == "1" else None)
    auth, admin = Blueprint("auth", __name__), Blueprint("admin", __name__)
    auth.add_url_rule("/login", "login", lambda: "login")
    admin.add_url_rule("/admin/", "index", lambda: "admin")
    for bp in (auth, admin, dashboard_bp, webhook_bp):
        app.register_blueprint(bp)
    app.extensions[EXT_KEY] = services
    return app


def _texts(rows):
    return [r["payload"]["text"]["body"] for r in rows if r["direction"] == "out" and r["payload"]["type"] == "text"]


def _assert_rotation(packages):
    """Reglas de AGENTS.md sobre la secuencia real de paquetes."""
    by_day = {p["date"]: p for p in packages}
    days = sorted(by_day)
    for i, d in enumerate(days):
        if i:
            assert by_day[d]["pillar"] != by_day[days[i - 1]]["pillar"], f"pilar repetido {d}"
        window = days[max(0, i - 6): i + 1]
        counts = Counter(by_day[w]["pillar"] for w in window)
        assert max(counts.values()) <= 2, f"pilar más de 2 veces en 7 días hasta {d}: {counts}"
        prev = days[max(0, i - 7): i]
        assert by_day[d]["caption_format"] not in {by_day[w]["caption_format"] for w in prev}, f"formato {d}"
        assert by_day[d]["scene"] not in {by_day[w]["scene"] for w in prev}, f"escena {d}"


def test_simulated_week_end_to_end(tmp_path, clock):
    services, db, http, llm = _world(tmp_path, "simulado")
    client = _app(services).test_client()
    with client.session_transaction() as s:
        s["_user_id"], s["_fresh"] = "1", True
    page = client.get("/admin/contenido/whatsapp").get_data(as_text=True)
    token = re.search(r'name="csrf-token" content="([^"]+)"', page).group(1)

    for day in WEEK:
        clock.today = day
        assert "Paquete nuevo" in run_daily(services, day)  # lo que corre Heroku Scheduler
        # Al día siguiente Gil reporta resultados desde el WhatsApp simulado del admin.
        response = client.post("/admin/contenido/whatsapp", data={"csrf_token": token,
                                                                    "text": "Resultados: vistas 1200, DMs 3, citas 1"})
        assert response.status_code == 302

    packages = db.all("packages")
    assert len(packages) == 7 and {p["status"] for p in packages} == {"delivered"}
    _assert_rotation(packages)
    for p in packages:
        assert p["data"]["llm_text_calls"] <= 4 and p["warnings"] == []
        images = p["data"]["images"]
        assert len(images) == 4 and all(i["url"] or i["source"] == "screen_recording" for i in images)
        for img in images:
            if img["source"] == "ai":
                assert img["url"].startswith(f"https://proj.supabase.co/storage/v1/object/public/CatalogoJoyasValacJoyas/estudio/packages/{p['date']}/")
            if img["source"] == "catalog":
                assert img["url"] in {x["imagen"] for x in PRODUCTS}  # la foto de la tienda, intacta
    sunday = next(p for p in packages if p["date"] == "2026-12-13")
    assert sunday["data"]["package"]["weekly"]["juan_piece"]["keyword"]
    assert any(i["source"] == "catalog" for p in packages for i in p["data"]["images"])

    uploaded = [k for k in http.storage if k.startswith("CatalogoJoyasValacJoyas/estudio/packages/")]
    ai_images = sum(1 for p in packages for i in p["data"]["images"] if i["source"] == "ai")
    assert len(uploaded) == ai_images

    # Cada foto del catálogo se describió una sola vez en toda la semana.
    assert len(db.all("product_notes")) == 2 and Counter(c[0] for c in llm.calls)["describe"] == 2

    outbox = db.all("outbox")
    headers = [t for t in _texts(outbox) if t.startswith("HOY · ")]
    assert len(headers) == 7 and not any(r["payload"]["type"] == "template" for r in outbox)
    assert sum(1 for t in _texts(outbox) if t.startswith("Registrado · ")) == 7
    assert [r["date"] for r in db.all("results")] == [(d - timedelta(days=1)).isoformat() for d in WEEK]
    inbound = [r for r in outbox if r["direction"] == "in"]
    assert len(inbound) == 7

    # El cron se vuelve a correr (reintento de Scheduler): ni LLM, ni mensajes, ni filas nuevas.
    calls, sent = len(llm.calls), len(outbox)
    for day in WEEK:
        assert "ya se había entregado" in run_daily(services, day)
    assert len(llm.calls) == calls and len(db.all("outbox")) == sent and len(db.all("packages")) == 7


def test_simulated_chat_page_renders_conversation(tmp_path, clock):
    services, *_ = _world(tmp_path, "simulado")
    client = _app(services).test_client()
    with client.session_transaction() as s:
        s["_user_id"], s["_fresh"] = "1", True
    html = client.get("/admin/contenido/whatsapp").get_data(as_text=True)
    token = re.search(r'name="csrf-token" content="([^"]+)"', html).group(1)
    assert client.post("/admin/contenido/whatsapp", data={"text": "Ayuda"}).status_code == 400  # sin CSRF
    client.post("/admin/contenido/whatsapp", data={"csrf_token": token, "text": "Paquete de hoy"})
    html = client.get("/admin/contenido/whatsapp").get_data(as_text=True)
    assert "Paquete de hoy" in html and "HOY · jueves 10 de diciembre" in html and "Copiar" in html
    assert "1. Feed" in html and 'href="/admin/contenido/whatsapp"' in html


def test_simulator_is_disabled_outside_simulated_mode(tmp_path, clock):
    services, *_ = _world(tmp_path, "cloud")
    client = _app(services).test_client()
    with client.session_transaction() as s:
        s["_user_id"], s["_fresh"] = "1", True
    assert client.get("/admin/contenido/whatsapp").status_code == 302


def test_email_channel_week_end_to_end(tmp_path, clock, monkeypatch):
    """Método de Gil sin Meta: autocorreo diario + botones wa.me; comandos desde el chat del admin."""
    import smtplib

    from .fakes import FakeSMTP

    FakeSMTP.reset()
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    services, db, http, llm = _world(tmp_path, "correo", MAIL_SERVER="smtp.gmail.com", MAIL_SENDER="valac@x.com",
                                     MAIL_PASSWORD="app-pass", ESTUDIO_EMAIL_TO="gil@x.com")
    client = _app(services).test_client()
    with client.session_transaction() as s:
        s["_user_id"], s["_fresh"] = "1", True
    html = client.get("/admin/contenido/whatsapp").get_data(as_text=True)
    assert "Chat del Estudio" in html and "te llegan por correo" in html
    token = re.search(r'name="csrf-token" content="([^"]+)"', html).group(1)

    for day in WEEK:
        clock.today = day
        assert "Paquete nuevo" in run_daily(services, day)
        client.post("/admin/contenido/whatsapp", data={"csrf_token": token,
                                                         "text": "Resultados: vistas 900, DMs 2, citas 1"})

    subjects = [m["subject"] for m in FakeSMTP.sent]
    assert len(subjects) == 7 and all(s.startswith("Tu paquete VALAC · ") for s in subjects)  # 1 correo por día
    assert all(m["html"].count("https://wa.me/?text=") == 2 for m in FakeSMTP.sent)
    assert {p["status"] for p in db.all("packages")} == {"delivered"}
    assert len(db.all("results")) == 7 and http.graph_messages == []  # nada pasó por Meta
    _assert_rotation(db.all("packages"))

    # Reintento del cron: no se manda otro correo.
    for day in WEEK:
        run_daily(services, day)
    assert len(FakeSMTP.sent) == 7

    # Una falla del cron sí te llega por correo aunque no estés en el admin.
    class NoQuota(FakeProvider):
        def generate_json(self, system, user, schema_hint):
            raise QuotaError("Gemini sin cuota")

    services.llm = NoQuota()
    nxt = WEEK[-1] + timedelta(days=1)
    services.jobs.submit("daily", lambda: run_daily(services, nxt), {"date": nxt.isoformat()})
    assert FakeSMTP.sent[-1]["subject"] == "VALAC · aviso del Estudio"
    FakeSMTP.reset()


def test_resumes_after_image_failure_without_regenerating(tmp_path, clock):
    services, db, http, _ = _world(tmp_path, "simulado")

    class FlakyImages(FakeProvider):
        def __init__(self):
            super().__init__(fail_first_checks=0)
            self.images = 0

        def generate_image(self, prompt, aspect_ratio):
            self.images += 1
            if self.images == 3:
                raise QuotaError("Gemini sin cuota (429)")
            return super().generate_image(prompt, aspect_ratio)

    services.llm = FlakyImages()
    run_daily(services, WEEK[0], deliver=False)
    images = db.all("packages")[0]["data"]["images"]
    assert sum(1 for i in images if i["url"]) == 3
    assert any("No se pudo generar" in (i["warning"] or "") for i in images)

    services.llm = FakeProvider(fail_first_checks=0)
    run_daily(services, WEEK[0], deliver=False)
    images = db.all("packages")[0]["data"]["images"]
    assert all(i["url"] for i in images)
    assert sum(1 for c in services.llm.calls if c[0] == "image") == 1  # solo la que faltaba


def test_quota_error_notifies_gil_and_next_run_recovers(tmp_path, clock):
    services, db, *_ = _world(tmp_path, "simulado")

    class NoQuota(FakeProvider):
        def generate_json(self, system, user, schema_hint):
            raise QuotaError("Gemini sin cuota (429/RESOURCE_EXHAUSTED)")

    services.llm = NoQuota()
    job_id = services.jobs.submit("daily", lambda: run_daily(services, WEEK[0]), {"date": WEEK[0].isoformat()})
    job = services.jobs.get(job_id)
    assert job.status == "error" and "QuotaError" in job.message
    assert db.all("packages") == []
    assert any(t.startswith("Falló 'daily': QuotaError") for t in _texts(db.all("outbox")))

    services.llm = FakeProvider()
    assert "Paquete nuevo" in run_daily(services, WEEK[0])


# ------------------------------------------------------------------ Cloud API + webhook firmado


def _signed(client, payload):
    body = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(b"app-secret", body, hashlib.sha256).hexdigest()
    return client.post("/webhook/whatsapp", data=body,
                       headers={"X-Hub-Signature-256": sig, "Content-Type": "application/json"})


def _msg(mid, kind="text", **content):
    return {"entry": [{"changes": [{"value": {"messages": [{"from": "5218112345678", "id": mid, "type": kind,
                                                            **content}]}}]}]}


def test_cloud_flow_template_ver_material_and_retries(tmp_path, clock):
    services, db, http, _ = _world(tmp_path, "cloud")
    client = _app(services).test_client()

    # 6:00 am: Gil no ha escrito en 24 h → solo la plantilla aprobada.
    assert "plantilla enviada" in run_daily(services, WEEK[0])
    assert [m["type"] for m in http.graph_messages] == ["template"]

    # Gil responde VER (Meta lo entrega dos veces): el paquete llega completo una sola vez.
    assert _signed(client, _msg("wamid.A", text={"body": "VER"})).status_code == 200
    assert _signed(client, _msg("wamid.A", text={"body": "VER"})).status_code == 200
    kinds = Counter(m["type"] for m in http.graph_messages)
    assert kinds["template"] == 1 and kinds["image"] == 4 and kinds["text"] > 20
    assert db.all("packages")[0]["status"] == "delivered" and db.all("settings") != []
    assert not any(s["key"] == "pending_delivery" for s in db.all("settings"))

    # Gil manda una foto real con "Material:" → se descarga de Meta, se sube y queda disponible.
    http.media["MEDIA1"] = (b"\xff\xd8foto-real", "image/jpeg")
    _signed(client, _msg("wamid.B", "image", image={"id": "MEDIA1", "mime_type": "image/jpeg",
                                                    "caption": "Material: Aurea en la mano de Sofía, con permiso"}))
    assets = db.all("assets")
    assert len(assets) == 1 and assets[0]["used_on"] is None and assets[0]["source"] == "whatsapp"
    assert assets[0]["url"].startswith("https://proj.supabase.co/storage/v1/object/public/CatalogoJoyasValacJoyas/estudio/assets/")
    assert http.graph_messages[-1]["text"]["body"].startswith(f"Material #{assets[0]['id']} guardado")

    # Al día siguiente Gil escribió hace menos de 24 h → el paquete va directo, sin plantilla.
    clock.today = WEEK[1]
    assert "enviado" in run_daily(services, WEEK[1])
    assert Counter(m["type"] for m in http.graph_messages)["template"] == 1

    # Meta rechaza un envío (131047): el comando falla, se registra en jobs y nada truena.
    http.graph_error = (400, {"error": {"code": 131047, "message": "Re-engagement message"}})
    assert _signed(client, _msg("wamid.C", text={"body": "Ayuda"})).status_code == 200
    failed = [j for j in db.all("jobs") if j["status"] == "error"]
    assert failed and "131047" in failed[-1]["message"]


def test_webhook_rejects_forged_and_foreign_messages(tmp_path, clock):
    services, db, http, _ = _world(tmp_path, "cloud")
    client = _app(services).test_client()
    body = json.dumps(_msg("wamid.X", text={"body": "Paquete de hoy"})).encode()
    forged = client.post("/webhook/whatsapp", data=body,
                         headers={"X-Hub-Signature-256": "sha256=" + "0" * 64, "Content-Type": "application/json"})
    assert forged.status_code == 403
    foreign = _msg("wamid.Y", text={"body": "Paquete de hoy"})
    foreign["entry"][0]["changes"][0]["value"]["messages"][0]["from"] = "5215511111111"
    assert _signed(client, foreign).status_code == 200
    assert db.all("processed_messages") == [] and db.all("packages") == [] and http.graph_messages == []
    assert _signed(client, {"entry": [{"changes": [{"value": {"statuses": [{"id": "s"}]}}]}]}).status_code == 200
    assert client.post("/webhook/whatsapp", data=b"no-json",
                       headers={"X-Hub-Signature-256": "sha256=" + hmac.new(b"app-secret", b"no-json",
                                                                            hashlib.sha256).hexdigest()}).status_code == 200
