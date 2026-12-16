from pathlib import Path

from flask import Blueprint, Flask
from flask_admin import Admin, BaseView, expose
from flask_login import LoginManager, UserMixin

from valac_jewelry.auth import AdminUser, auth_bp
from valac_jewelry.routes.admin import PaymentsAdmin, ReportsAdmin, SalesAdmin
from valac_jewelry.routes.admin_portal import AdminHomeView

ROOT = Path(__file__).resolve().parents[1]


class PortalUser(UserMixin):
    def __init__(self, user_id: str, is_admin: bool = True):
        self.id = user_id
        self.is_admin = is_admin


class PlaceholderAdminView(BaseView):
    @expose("/")
    def index(self):
        return "ok"


def _login_manager(app):
    login_manager = LoginManager(app)
    login_manager.login_view = "auth.login"
    login_manager.user_loader(
        lambda user_id: {
            "1": PortalUser("1"),
            "2": PortalUser("2", is_admin=False),
        }.get(user_id)
    )


def _portal_app():
    app = Flask(
        __name__,
        template_folder=str(ROOT / "valac_jewelry" / "templates"),
        static_folder=str(ROOT / "static"),
    )
    app.config.update(SECRET_KEY="test-secret", TESTING=True)
    _login_manager(app)
    app.register_blueprint(auth_bp)

    admin = Admin(
        app,
        name="VALAC Joyas Admin",
        template_mode="bootstrap3",
        url="/admin",
        endpoint="admin",
        index_view=AdminHomeView(name="Inicio", endpoint="admin", url="/admin"),
    )
    endpoints = (
        "supabase_products",
        "bulk_upload",
        "admin_orders",
        "sales",
        "payments",
        "reports",
        "analytics",
        "admin_coupons",
        "admin_reviews",
        "admin_promo",
    )
    for endpoint in endpoints:
        view = {
            "sales": SalesAdmin,
            "payments": PaymentsAdmin,
            "reports": ReportsAdmin,
        }.get(endpoint, PlaceholderAdminView)
        admin.add_view(view(name=endpoint, endpoint=endpoint))
    return app


def _auth_app():
    app = Flask(
        __name__,
        template_folder=str(ROOT / "valac_jewelry" / "templates"),
    )
    app.config.update(SECRET_KEY="test-secret", TESTING=True)
    login_manager = LoginManager(app)
    login_manager.user_loader(
        lambda user_id: AdminUser(1, "admin") if user_id == "1" else None
    )
    app.register_blueprint(auth_bp)
    admin = Blueprint("admin", __name__)
    admin.add_url_rule("/", "index", lambda: "admin")
    app.register_blueprint(admin, url_prefix="/admin")
    return app


def _login(client, user_id: str):
    with client.session_transaction() as session:
        session["_user_id"] = user_id
        session["_fresh"] = True


def test_admin_home_groups_existing_tools_with_store_palette():
    client = _portal_app().test_client()
    _login(client, "1")

    response = client.get("/admin/")

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    for label in (
        "Centro de administración",
        "Tienda",
        "Operación",
        "Herramientas de equipo",
        "VALAC Studio",
        "VALAC Cobranza",
        "Envíos de diamantes",
        "Contenido Instagram",
    ):
        assert label in html
    assert "/static/css/admin-experience.css" in html
    for path in (
        "/admin/supabase_products/",
        "/admin/bulk_upload/",
        "/admin/admin_orders/",
        "/admin/sales/",
        "/admin/payments/",
        "/admin/reports/",
        "/admin/analytics/",
        "/admin/admin_coupons/",
        "/admin/admin_reviews/",
        "/admin/admin_promo/",
        "/admin/studio/",
        "/admin/cobranza/",
        "/admin/envios/",
        "/admin/contenido/",
    ):
        assert f'href="{path}"' in html

    css = (ROOT / "static" / "css" / "admin-experience.css").read_text(encoding="utf-8")
    assert "--valac-gold: #d5a300" in css
    assert "--valac-ink: #424242" in css
    assert "--valac-canvas: #f7f7f7" in css


def test_admin_home_requires_an_admin_user():
    client = _portal_app().test_client()

    assert client.get("/admin/").status_code == 302
    _login(client, "2")
    assert client.get("/admin/").status_code == 403


def test_unintegrated_panels_explain_their_status():
    client = _portal_app().test_client()
    _login(client, "1")
    for path in ("/admin/sales/", "/admin/payments/", "/admin/reports/"):
        response = client.get(path)
        assert response.status_code == 200
        assert "Integración pendiente" in response.get_data(as_text=True)
    response = client.post("/admin/payments/", follow_redirects=True)
    html = response.get_data(as_text=True)
    assert "No se registró el pago" in html
    assert "Pago registrado exitosamente" not in html


def test_login_rejects_external_next_and_logs_no_password(monkeypatch, caplog):
    monkeypatch.setenv("ADMIN_USERNAME", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD", "test-password")
    client = _auth_app().test_client()

    response = client.post(
        "/login?next=https%3A%2F%2Fevil.example%2F",
        data={"username": "admin", "password": "test-password"},
    )

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/admin/")
    assert "test-password" not in caplog.text


def test_login_allows_local_next_url(monkeypatch):
    monkeypatch.setenv("ADMIN_USERNAME", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD", "test-password")
    client = _auth_app().test_client()

    response = client.post(
        "/login?next=%2Fadmin%2Forders",
        data={"username": "admin", "password": "test-password"},
    )

    assert response.status_code == 302
    assert response.headers["Location"] == "/admin/orders"


def test_login_supports_same_host_absolute_next_and_unicode(monkeypatch):
    monkeypatch.setenv("ADMIN_USERNAME", "administración")
    monkeypatch.setenv("ADMIN_PASSWORD", "contraseña")
    client = _auth_app().test_client()

    response = client.post(
        "/login?next=http%3A%2F%2Flocalhost%2Fadmin%2Forders%3Fpage%3D2",
        data={"username": "administración", "password": "contraseña"},
    )

    assert response.status_code == 302
    assert response.headers["Location"] == "/admin/orders?page=2"


def test_login_does_not_authenticate_when_credentials_are_unconfigured(monkeypatch):
    monkeypatch.delenv("ADMIN_USERNAME", raising=False)
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    client = _auth_app().test_client()

    response = client.post("/login", data={})

    assert response.status_code == 200
    with client.session_transaction() as session:
        assert "_user_id" not in session
