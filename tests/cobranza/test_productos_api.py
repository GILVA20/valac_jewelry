"""GET /api/cobranza/productos: buscador de catálogo para Cobranza. Sin red ni Supabase real."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from flask import Flask
from flask_login import LoginManager

from valac_jewelry.auth import AdminUser
from valac_jewelry.routes.cobranza_api import cobranza_api_bp
from valac_jewelry.routes.products import products_bp


class FakeQuery:
    def __init__(self, sb: "FakeSupabase") -> None:
        self.sb = sb

    def __getattr__(self, name: str):
        def record(*args, **kwargs):
            self.sb.calls.append((name, args))
            return self

        return record

    def execute(self):
        if self.sb.error:
            raise self.sb.error
        return SimpleNamespace(data=list(self.sb.rows))


class FakeSupabase:
    def __init__(self, rows: list[dict] | None = None, error: Exception | None = None) -> None:
        self.rows = rows or []
        self.error = error
        self.calls: list[tuple[str, tuple]] = []

    def table(self, name: str) -> FakeQuery:
        self.calls.append(("table", (name,)))
        return FakeQuery(self)

    def called(self, name: str) -> list[tuple]:
        return [args for call, args in self.calls if call == name]


def _row(**overrides) -> dict:
    row = {
        "id": 144, "nombre": "Aretes Espirales 3D", "precio": 3699.0, "descuento_pct": 0,
        "precio_descuento": 0.0, "tipo_producto": "Aretes", "tipo_oro": "Oro 14k",
        "imagen": "https://cdn.test/products/espirales.webp", "stock_total": 1, "activo": True,
        "estado_inventario": "disponible", "specs_piedra": None, "product_images": [],
    }
    row.update(overrides)
    return row


@pytest.fixture
def fake_sb() -> FakeSupabase:
    return FakeSupabase([_row()])


@pytest.fixture
def client(fake_sb: FakeSupabase):
    app = Flask(__name__)
    app.config.update(SECRET_KEY="test", TESTING=True, CDN_BASE_URL="https://cdn.test/products/")
    login = LoginManager(app)
    login.user_loader(lambda uid: AdminUser(uid, "gil"))
    app.register_blueprint(cobranza_api_bp)
    app.register_blueprint(products_bp)
    app.supabase = fake_sb
    return app.test_client()


@pytest.fixture
def admin(client):
    with client.session_transaction() as sess:
        sess["_user_id"] = "1"
        sess["_fresh"] = True
    return client


def test_requiere_login(client, fake_sb):
    res = client.get("/api/cobranza/productos?q=aretes")
    assert res.status_code == 401
    assert fake_sb.calls == []


def test_hash_id_busca_solo_por_id(admin, fake_sb):
    res = admin.get("/api/cobranza/productos?q=%2357")
    assert res.status_code == 200
    assert fake_sb.called("eq") == [("id", 57)]
    assert fake_sb.called("or_") == []


def test_digitos_buscan_id_y_texto(admin, fake_sb):
    admin.get("/api/cobranza/productos?q=144")
    assert ("id", 144) in fake_sb.called("eq")
    assert len(fake_sb.called("or_")) == 1


def test_texto_se_sanea_antes_del_or(admin, fake_sb):
    admin.get("/api/cobranza/productos?q=an%25il,lo()_*")
    (filtro,) = fake_sb.called("or_")[0]
    assert filtro.split(",") == [
        "nombre.ilike.%anillo%", "external_id.ilike.%anillo%",
        "tipo_producto.ilike.%anillo%", "tipo_oro.ilike.%anillo%",
    ]


def test_disponible_por_defecto(admin, fake_sb):
    admin.get("/api/cobranza/productos?q=aretes")
    assert ("stock_total", 0) in fake_sb.called("gt")
    assert ("estado_inventario", "disponible") in fake_sb.called("eq")


def test_precio_venta_usa_descuento_solo_si_hay_pct(admin, fake_sb):
    fake_sb.rows = [
        _row(id=1, precio=3699.0, descuento_pct=20, precio_descuento=2959.2),
        _row(id=2, precio=1500.5, descuento_pct=0, precio_descuento=900.0),
    ]
    productos = admin.get("/api/cobranza/productos?q=aretes").get_json()["productos"]
    assert [(p["precio_lista"], p["precio_venta"]) for p in productos] == [
        ("3699.00", "2959.20"), ("1500.50", "1500.50"),
    ]


def test_limit_fuera_de_rango_cae_al_default(admin, fake_sb):
    admin.get("/api/cobranza/productos?q=aretes&limit=999")
    assert fake_sb.called("limit") == [(20,)]


def test_imagen_usa_cdn_y_galeria_como_respaldo(admin, fake_sb):
    fake_sb.rows = [
        _row(id=1, imagen="products/foto.webp"),
        _row(id=2, imagen=None, product_images=[{"imagen": "products/b.webp", "orden": 2}, {"imagen": "products/a.webp", "orden": 1}]),
    ]
    productos = admin.get("/api/cobranza/productos?q=aretes").get_json()["productos"]
    assert [p["imagen_url"] for p in productos] == ["https://cdn.test/products/foto.webp", "https://cdn.test/products/a.webp"]
    assert productos[0]["url_tienda"] == "/product/1"


def test_vendido_filtra_las_no_disponibles(admin, fake_sb):
    fake_sb.rows = [_row(id=1), _row(id=2, stock_total=0), _row(id=3, estado_inventario="vendido")]
    productos = admin.get("/api/cobranza/productos?q=aretes&estado=vendido").get_json()["productos"]
    assert [p["id"] for p in productos] == [2, 3]
    assert not any(p["disponible"] for p in productos)


def test_ids_hidrata_sin_filtro_de_estado(admin, fake_sb):
    admin.get("/api/cobranza/productos?ids=144,abc,7")
    assert fake_sb.called("in_") == [("id", [144, 7])]
    assert fake_sb.called("gt") == []


def test_error_de_supabase_es_502_generico(admin, fake_sb):
    fake_sb.error = RuntimeError("SUPABASE_KEY=secreta")
    res = admin.get("/api/cobranza/productos?q=aretes")
    assert res.status_code == 502
    assert "secreta" not in res.get_data(as_text=True)
