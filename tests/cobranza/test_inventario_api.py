"""Escrituras de inventario solo con la llave de servicio. Sin red ni Supabase real."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from flask import Flask
from flask_admin import Admin
from flask_login import LoginManager
from postgrest.exceptions import APIError

from valac_jewelry.auth import AdminUser
from valac_jewelry.routes import admin as admin_module
from valac_jewelry.routes import cobranza_api
from valac_jewelry.services import supabase_admin


class Recorder:
    """Doble mínimo del cliente supabase-py: registra cada llamada encadenada."""

    def __init__(self, data=None, error: Exception | None = None) -> None:
        self.calls: list[tuple] = []
        self.data = data
        self.error = error

    def __getattr__(self, name: str):
        def record(*args, **kwargs):
            self.calls.append((name, args))
            return self

        return record

    def execute(self):
        if self.error:
            raise self.error
        return SimpleNamespace(data=self.data)


def _app() -> Flask:
    app = Flask(__name__)
    app.config.update(SECRET_KEY="test", TESTING=True)
    login = LoginManager(app)
    login.user_loader(lambda uid: AdminUser(uid, "gil"))
    return app


def _login(client) -> None:
    with client.session_transaction() as sess:
        sess["_user_id"] = "1"
        sess["_fresh"] = True


# ---------------------------------------------------------------------------
# Cliente de servicio
# ---------------------------------------------------------------------------

@pytest.fixture
def created(monkeypatch):
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(supabase_admin, "create_client", lambda url, key: calls.append((url, key)) or object())
    for name in (*supabase_admin.SERVICE_KEY_NAMES, "SUPABASE_KEY", "SUPABASE_URL"):
        monkeypatch.delenv(name, raising=False)
    return calls


def test_service_client_usa_cualquiera_de_los_dos_nombres_y_cachea(created):
    app = _app()
    app.config.update(SUPABASE_URL="https://x.supabase.co", SUPABASE_KEY="anon", SUPABASE_SERVICE_ROLE_KEY="svc")
    with app.app_context():
        first = supabase_admin.get_service_supabase()
        assert supabase_admin.get_service_supabase() is first
    assert created == [("https://x.supabase.co", "svc")]


def test_service_client_sin_llave_cae_en_la_publica_y_avisa(created, caplog):
    app = _app()
    app.config.update(SUPABASE_URL="https://x.supabase.co", SUPABASE_KEY="anon")
    with app.app_context():
        supabase_admin.get_service_supabase()
    assert created == [("https://x.supabase.co", "anon")]
    assert "llave pública" in caplog.text


def test_aviso_al_arrancar_sin_llave(created, caplog):
    app = _app()
    supabase_admin.warn_if_missing_service_key(app)
    assert "016_catalogo_rls" in caplog.text


# ---------------------------------------------------------------------------
# Admin de productos escribe con la llave de servicio
# ---------------------------------------------------------------------------

def test_admin_update_stock_escribe_con_llave_de_servicio(monkeypatch):
    service, anon = Recorder(data=[{"id": 5}]), Recorder(data=[{"id": 5}])
    monkeypatch.setattr(admin_module, "get_service_supabase", lambda: service)
    app = _app()
    app.supabase = anon
    Admin(app, name="test", template_mode="bootstrap4").add_view(
        admin_module.SupabaseProductAdmin(name="Productos", endpoint="supabase_products"))
    client = app.test_client()
    _login(client)

    res = client.post("/admin/supabase_products/update-stock/5", data={"stock_total": "3"})

    assert res.status_code == 302
    assert ("update", ({"stock_total": 3},)) in service.calls
    assert anon.calls == []


# ---------------------------------------------------------------------------
# POST /api/cobranza/vincular y /ventas
# ---------------------------------------------------------------------------

@pytest.fixture
def service(monkeypatch):
    recorder = Recorder(data=77)
    monkeypatch.setattr(cobranza_api, "get_service_supabase", lambda: recorder)
    return recorder


@pytest.fixture
def client(service):
    app = _app()
    app.register_blueprint(cobranza_api.cobranza_api_bp)
    return app.test_client()


@pytest.fixture
def admin_client(client):
    _login(client)
    return client


@pytest.mark.parametrize("path", ["/api/cobranza/vincular", "/api/cobranza/ventas"])
def test_requieren_login(client, service, path):
    assert client.post(path, json={"item_id": 1}).status_code == 401
    assert service.calls == []


@pytest.mark.parametrize("path", ["/api/cobranza/vincular", "/api/cobranza/ventas"])
def test_solo_aceptan_json(admin_client, service, path):
    res = admin_client.post(path, data={"item_id": "1"})
    assert res.status_code == 400
    assert service.calls == []


def test_vincular_pasa_los_argumentos_a_la_rpc(admin_client, service):
    res = admin_client.post("/api/cobranza/vincular", json={"item_id": 9, "producto_id": 144, "dar_baja": False})
    assert res.status_code == 200
    assert service.calls[0] == ("rpc", ("cob_vincular_item", {"p_item_id": 9, "p_producto_id": 144, "p_dar_baja": False}))


@pytest.mark.parametrize("body", [
    {"item_id": "9", "producto_id": 144},
    {"item_id": True, "producto_id": 144},
    {"item_id": 9, "producto_id": -1},
    {"item_id": 9, "producto_id": 144, "dar_baja": "si"},
])
def test_vincular_valida_tipos(admin_client, service, body):
    assert admin_client.post("/api/cobranza/vincular", json=body).status_code == 400
    assert service.calls == []


def test_ventas_descarta_llaves_fuera_de_la_lista_blanca(admin_client, service):
    body = {"cliente_id": 3, "plan_pago": "contado", "estado": "liquidada", "id": 1,
            "items": [{"producto_id": 144, "descripcion": "Aretes", "cantidad": 1, "precio_unitario": 3699, "orden": 1}]}
    res = admin_client.post("/api/cobranza/ventas", json=body)
    assert res.status_code == 201
    assert res.get_json() == {"venta_id": 77}
    name, (rpc, params) = service.calls[0]
    assert (name, rpc) == ("rpc", "cob_crear_venta")
    assert set(params["p"]) == {"cliente_id", "plan_pago", "items"}


def test_ventas_valida_producto_id(admin_client, service):
    body = {"cliente_id": 3, "items": [{"producto_id": "144"}]}
    assert admin_client.post("/api/cobranza/ventas", json=body).status_code == 400
    assert service.calls == []


@pytest.mark.parametrize(("code", "status"), [("P0001", 409), ("42501", 403), ("XX000", 502)])
def test_mapea_errores_de_la_bd(admin_client, service, code, status):
    service.error = APIError({"code": code, "message": "La pieza #144 (Aretes) ya no tiene stock", "details": None, "hint": None})
    res = admin_client.post("/api/cobranza/vincular", json={"item_id": 9, "producto_id": 144})
    assert res.status_code == status
    texto = res.get_data(as_text=True)
    if status == 409:
        assert "ya no tiene stock" in texto
    else:
        assert "#144" not in texto
