from __future__ import annotations

import hashlib
import hmac
import json
import re
from datetime import date

import pytest
from flask import Blueprint, Flask
from flask_login import LoginManager, UserMixin

from valac_estudio.web import EXT_KEY
from valac_estudio.web.dashboard import bp as dashboard_bp
from valac_estudio.web.webhook import bp as webhook_bp

pytestmark = pytest.mark.integration


class Admin(UserMixin):
    id = "1"
    is_admin = True


class Viewer(UserMixin):
    id = "2"
    is_admin = False


@pytest.fixture
def app(services):
    """App mínima con el mismo login que la tienda (Flask-Login, AdminUser id=1)."""
    app = Flask(__name__)
    app.config.update(SECRET_KEY="test", TESTING=True)
    login = LoginManager(app)
    login.login_view = "auth.login"
    login.user_loader(lambda uid: {"1": Admin(), "2": Viewer()}.get(uid))
    auth = Blueprint("auth", __name__)
    auth.add_url_rule("/login", "login", lambda: "login")
    admin = Blueprint("admin", __name__)
    admin.add_url_rule("/admin/", "index", lambda: "admin")
    app.register_blueprint(auth)
    app.register_blueprint(admin)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(webhook_bp)
    app.extensions[EXT_KEY] = services
    return app


@pytest.fixture
def client(app):
    return app.test_client()


def _login(client, user_id="1"):
    with client.session_transaction() as s:
        s["_user_id"] = user_id
        s["_fresh"] = True
    html = client.get("/admin/contenido/ruta").get_data(as_text=True)
    match = re.search(r'name="csrf-token" content="([^"]+)"', html)
    return match.group(1) if match else None


def test_panel_uses_store_login(client):
    for path in ("/admin/contenido/", "/admin/contenido/p/2026-12-10", "/admin/contenido/resultados",
                 "/admin/contenido/material", "/admin/contenido/ruta", "/admin/contenido/historial"):
        response = client.get(path)
        assert response.status_code == 302 and "/login" in response.headers["Location"]


def test_panel_shares_admin_navigation(client):
    _login(client)
    html = client.get("/admin/contenido/ruta").get_data(as_text=True)
    assert "/static/css/admin-workspaces.css" in html
    assert "/static/css/estudio.css" in html
    assert "cdn.tailwindcss.com" not in html
    for path in ("/admin/", "/admin/envios/", "/admin/studio/", "/admin/cobranza/"):
        assert f'href="{path}"' in html


def test_non_admin_is_forbidden(client):
    _login(client, "2")
    assert client.get("/admin/contenido/ruta").status_code == 403


def test_missing_config_shows_setup_page(client, app, monkeypatch):
    from valac_estudio.config import ConfigError

    app.extensions.pop(EXT_KEY)
    monkeypatch.setenv("ESTUDIO_DEMO", "0")
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)

    def boom(cfg):
        raise ConfigError("Faltan SUPABASE_URL o SUPABASE_SERVICE_ROLE_KEY")

    monkeypatch.setattr("valac_estudio.services.build_services", boom)
    _login(client)
    response = client.get("/admin/contenido/ruta")
    assert response.status_code == 503
    assert "SUPABASE_SERVICE_ROLE_KEY" in response.get_data(as_text=True)


def test_post_without_csrf_is_rejected(client):
    _login(client)
    assert client.post("/admin/contenido/run", data={"date": "2026-12-10"}).status_code == 400


def test_run_creates_job_and_package(client):
    token = _login(client)
    response = client.post("/admin/contenido/run", data={"date": "2026-12-11"}, headers={"X-CSRF-Token": token})
    assert response.status_code == 202
    job = client.get(f"/admin/contenido/job/{response.get_json()['job_id']}").get_json()
    assert job["status"] == "done", job
    page = client.get("/admin/contenido/p/2026-12-11").get_data(as_text=True)
    assert "palabra clave: TALLA" in page and "Copiar" in page and "Descargar" in page
    assert "Él no había probado bocado" in page and 'href="/admin/"' in page


def test_results_form_and_route_reset(client, services):
    token = _login(client)
    client.post("/admin/contenido/resultados", data={"date": "2026-12-09", "views": "800", "dms": "2",
                                                     "appointments": "", "note": "x", "csrf_token": token})
    row = services.repo.get_result(date(2026, 12, 9))
    assert (row.views, row.dms, row.appointments) == (800, 2, None)
    client.post("/admin/contenido/ruta", data={"ruta": "RUTA PERSONALIZADA " * 5, "action": "save", "csrf_token": token})
    assert "Usando la ruta pegada aquí" in client.get("/admin/contenido/ruta").get_data(as_text=True)
    client.post("/admin/contenido/ruta", data={"action": "reset", "csrf_token": token})
    assert "Usando el archivo default" in client.get("/admin/contenido/ruta").get_data(as_text=True)


# ------------------------------------------------------------------ webhook


def _signed(client, payload, secret="app-secret"):
    body = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return client.post("/webhook/whatsapp", data=body,
                       headers={"X-Hub-Signature-256": sig, "Content-Type": "application/json"})


def _text_message(text, sender="5218112345678", mid="wamid.1"):
    return {"entry": [{"changes": [{"value": {"messages": [
        {"from": sender, "id": mid, "type": "text", "text": {"body": text}}]}}]}]}


def test_webhook_verification(client):
    ok = client.get("/webhook/whatsapp?hub.mode=subscribe&hub.verify_token=verify-me&hub.challenge=123")
    assert ok.status_code == 200 and ok.get_data(as_text=True) == "123"
    assert client.get("/webhook/whatsapp?hub.mode=subscribe&hub.verify_token=mal&hub.challenge=1").status_code == 403


def test_webhook_rejects_bad_signature(client, services):
    assert _signed(client, _text_message("Ayuda"), secret="otro").status_code == 403
    assert services.wa.sent == []


def test_webhook_ignores_other_numbers(client, services):
    assert _signed(client, _text_message("Ayuda", sender="5215500000000")).status_code == 200
    assert services.wa.sent == [] and services.repo.messages == set()


def test_webhook_runs_command_once(client, services):
    assert _signed(client, _text_message("Ayuda")).status_code == 200
    assert _signed(client, _text_message("Ayuda")).status_code == 200  # Meta reintenta: mismo id
    texts = [m["text"]["body"] for m in services.wa.sent]
    assert len(texts) == 1 and texts[0].startswith("Comandos VALAC")
    assert len(services.repo.jobs) == 1


def test_webhook_package_command_delivers_directly(client, services):
    _signed(client, _text_message("Paquete de mañana", mid="wamid.2"))
    texts = [m["text"]["body"] for m in services.wa.sent if m["type"] == "text"]
    assert texts[0].startswith("Armando el paquete del viernes 11 de diciembre")
    assert any(t.startswith("HOY · viernes 11 de diciembre") for t in texts)
    assert not any(m["type"] == "template" for m in services.wa.sent)
    assert services.repo.get_package(date(2026, 12, 11)).status == "delivered"


def test_webhook_material(client, services, monkeypatch):
    monkeypatch.setattr(services.wa, "download_media", lambda media_id: (b"\xff\xd8jpeg", "image/jpeg"))
    image = {"entry": [{"changes": [{"value": {"messages": [
        {"from": "5218112345678", "id": "wamid.3", "type": "image",
         "image": {"id": "123", "mime_type": "image/jpeg", "caption": "Material: Aurea en mano de clienta"}}]}}]}]}
    _signed(client, image)
    assert services.wa.sent[-1]["text"]["body"].startswith("Material #1 guardado")
