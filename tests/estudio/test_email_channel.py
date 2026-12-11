"""Canal 'correo' (como la app de cobranza): autocorreo por SMTP + links wa.me para enviar con un click."""
from __future__ import annotations

import smtplib
from datetime import date
from urllib.parse import parse_qs, unquote, urlparse

import pytest

from valac_estudio import images, pipeline, whatsapp
from valac_estudio.config import Config
from valac_estudio.whatsapp import EmailTransport, WhatsApp, WhatsAppError, wa_link

from .conftest import make_env
from .fakes import FakeSMTP

DAY = date(2026, 12, 11)
MAIL = {"WHATSAPP_MODE": "correo", "MAIL_SERVER": "smtp.gmail.com", "MAIL_PORT": "587", "MAIL_SENDER": "valac@x.com",
        "MAIL_PASSWORD": "app-pass", "ESTUDIO_EMAIL_TO": "gil@x.com"}


@pytest.fixture(autouse=True)
def smtp():
    FakeSMTP.reset()
    yield FakeSMTP
    FakeSMTP.reset()


@pytest.fixture
def mail_services(services, tmp_path):
    cfg = Config.from_env(make_env(tmp_path, **MAIL))
    transport = EmailTransport(cfg, services.repo, smtp_factory=FakeSMTP)
    services.cfg = cfg
    services.wa = WhatsApp(cfg, transport=transport)
    services.jobs.notify = services.wa.notify
    return services


@pytest.mark.unit
@pytest.mark.parametrize(
    "text, phone, expected_prefix",
    [("Hola [Nombre]", None, "https://wa.me/?text="), ("x", "81 1234 5678", "https://wa.me/528112345678?text="),
     ("x", "+52 1 81 1234 5678", "https://wa.me/5218112345678?text=")],
)
def test_wa_link_like_cobranza(text, phone, expected_prefix):
    link = wa_link(text, phone)
    assert link.startswith(expected_prefix)
    assert parse_qs(urlparse(link).query)["text"] == [text]


@pytest.mark.unit
def test_wa_link_survives_accents_newlines_and_symbols():
    text = "Él no había probado bocado.\nCita privada — link en perfil. ¿5 & 6?"
    assert unquote(wa_link(text).split("text=", 1)[1]) == text


@pytest.mark.contract
def test_package_arrives_in_one_email_with_click_to_send(mail_services, smtp):
    pipeline.generate(mail_services, DAY)
    images.render_package(mail_services, DAY)
    package = mail_services.repo.get_package(DAY)
    assert whatsapp.deliver(mail_services, package) == "sent"  # sin ventana de 24 h ni plantilla

    assert len(smtp.sent) == 1
    mail = smtp.sent[0]
    assert mail["to"] == ["gil@x.com"] and mail["subject"] == "Tu paquete VALAC · viernes 11 de diciembre · TALLA"
    html = mail["html"]
    assert "https://test.local/admin/contenido/p/2026-12-11" in html
    assert html.count("<img ") == 4 and "Él no había probado bocado" in html
    links = [line for line in html.split('"') if line.startswith("https://wa.me/")]
    assert len(links) == 2  # WhatsApp del día y respuesta a DMs; los captions no (van a Instagram)
    shared = [unquote(link.split("text=", 1)[1]) for link in links]
    pkg = package.data["package"]
    assert shared == [pkg["whatsapp_message"], pkg["dm_reply"]]
    assert "HOY · viernes 11 de diciembre" in mail["text"]  # versión texto plano para clientes de correo simples
    assert mail_services.repo.get_package(DAY).status == "delivered"
    assert any(m["payload"]["type"] == "image" for m in mail_services.repo.outbox)  # también queda en el chat


@pytest.mark.contract
def test_command_replies_stay_in_admin_chat_but_alerts_are_emailed(mail_services, smtp):
    from valac_estudio import commands

    commands.handle(mail_services, "Ayuda")
    assert smtp.sent == [] and mail_services.repo.outbox[-1]["payload"]["text"]["body"].startswith("Comandos VALAC")

    def boom():
        raise RuntimeError("Gemini caído")

    mail_services.jobs.submit("daily", boom)
    assert [m["subject"] for m in smtp.sent] == ["VALAC · aviso del Estudio"]
    assert "Falló &#x27;daily&#x27;: RuntimeError: Gemini caído" in smtp.sent[0]["html"]


@pytest.mark.contract
def test_html_is_escaped(mail_services, smtp):
    pipeline.generate(mail_services, DAY)
    package = mail_services.repo.get_package(DAY)
    package.data["package"]["whatsapp_message"] = "<script>alert(1)</script> Hola"
    mail_services.repo.save_package(package)
    whatsapp.send_package(mail_services, mail_services.repo.get_package(DAY))
    assert "<script>" not in smtp.sent[0]["html"] and "&lt;script&gt;" in smtp.sent[0]["html"]


@pytest.mark.contract
@pytest.mark.parametrize("port, tls, starttls", [("587", "True", True), ("587", "False", False), ("465", "True", False)])
def test_smtp_connection_options(tmp_path, port, tls, starttls, smtp):
    cfg = Config.from_env(make_env(tmp_path, **{**MAIL, "MAIL_PORT": port, "MAIL_USE_TLS": tls}))
    EmailTransport(cfg, None, smtp_factory=FakeSMTP).email("s", "<p>h</p>", "h")
    assert smtp.connections == [{"host": "smtp.gmail.com", "port": int(port), "starttls": starttls, "login": "valac@x.com"}]


@pytest.mark.contract
def test_default_factory_uses_ssl_on_465(tmp_path, monkeypatch, smtp):
    used = []
    monkeypatch.setattr(smtplib, "SMTP_SSL", lambda *a, **k: used.append("ssl") or FakeSMTP(*a, **k))
    monkeypatch.setattr(smtplib, "SMTP", lambda *a, **k: used.append("plain") or FakeSMTP(*a, **k))
    cfg = Config.from_env(make_env(tmp_path, **{**MAIL, "MAIL_PORT": "465"}))
    EmailTransport(cfg, None).email("s", "h", "h")
    assert used == ["ssl"]


@pytest.mark.contract
def test_smtp_errors_and_missing_config(tmp_path, smtp):
    cfg = Config.from_env(make_env(tmp_path, **MAIL))
    FakeSMTP.fail = smtplib.SMTPAuthenticationError(535, b"bad credentials")
    with pytest.raises(smtplib.SMTPAuthenticationError):
        EmailTransport(cfg, None, smtp_factory=FakeSMTP).email("s", "h", "h")
    incomplete = Config.from_env(make_env(tmp_path, **{**MAIL, "MAIL_SERVER": ""}))
    with pytest.raises(WhatsAppError, match="MAIL_SERVER"):
        EmailTransport(incomplete, None, smtp_factory=FakeSMTP).email("s", "h", "h")
    assert set(incomplete.missing_for_production()) >= {"MAIL_SERVER"}
    defaulted = Config.from_env(make_env(tmp_path, **{**MAIL, "ESTUDIO_EMAIL_TO": ""}))
    assert defaulted.email_to == "valac@x.com"  # si no hay destinatario, se manda al mismo remitente


@pytest.mark.integration
def test_panel_shows_click_to_send_buttons(services):
    from flask import Blueprint, Flask
    from flask_login import LoginManager, UserMixin

    from valac_estudio.web import EXT_KEY
    from valac_estudio.web.dashboard import bp

    class Admin(UserMixin):
        id, is_admin = "1", True

    app = Flask(__name__)
    app.config.update(SECRET_KEY="t", TESTING=True)
    LoginManager(app).user_loader(lambda uid: Admin())
    admin = Blueprint("admin", __name__)
    admin.add_url_rule("/admin/", "index", lambda: "a")
    app.register_blueprint(admin)
    app.register_blueprint(bp)
    app.extensions[EXT_KEY] = services
    pipeline.generate(services, DAY)
    client = app.test_client()
    with client.session_transaction() as s:
        s["_user_id"], s["_fresh"] = "1", True
    html = client.get("/admin/contenido/p/2026-12-11").get_data(as_text=True)
    assert html.count("Enviar por WhatsApp") == 2 and "https://wa.me/?text=Hola%20%5BNombre%5D" in html
