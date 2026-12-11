from __future__ import annotations

import hashlib
import hmac
from datetime import UTC, date, datetime, timedelta

import pytest

from valac_estudio import images, pipeline, whatsapp

pytestmark = pytest.mark.unit

DAY = date(2026, 12, 11)


def _ready(services):
    pipeline.generate(services, DAY)
    images.render_package(services, DAY)
    return services.repo.get_package(DAY)


def test_package_to_messages_order(services):
    messages = whatsapp.package_to_messages(_ready(services), services.cfg)
    first = messages[0]["body"]
    assert first.startswith("HOY · viernes 11 de diciembre · Aún hay tiempo · palabra clave: TALLA · 91/100 · 30 min")
    assert "https://test.local/admin/contenido/p/2026-12-11" in first
    assert [m["caption"] for m in messages[1:5]] == ["1. Feed", "2. Story 1", "3. Story 2", "4. Story 3"]
    bodies = [m.get("body", "") for m in messages]
    caption_label = bodies.index("Caption · pégalo en el post")
    assert bodies[caption_label + 1].startswith("Él no había probado bocado")
    order = [next(i for i, b in enumerate(bodies) if b.startswith(p)) for p in (
        "Post", "Texto en pantalla", "Caption ·", "Hashtags", "Texto alternativo", "Story 1", "Story 3",
        "WhatsApp del día", "Respuesta guardada", "Resultados: vistas __", "Por qué ganó")]
    assert order == sorted(order)


def test_split_text_by_paragraph():
    text = "\n\n".join(["a" * 1500] * 4)
    chunks = whatsapp.split_text(text)
    assert len(chunks) == 2 and all(len(c) <= 4000 for c in chunks)
    long_line = "palabra " * 1200
    assert all(len(c) <= 4000 for c in whatsapp.split_text(long_line))
    assert "".join(whatsapp.split_text(long_line)).replace(" ", "") == long_line.replace(" ", "")


def test_verify_signature():
    body = b'{"x":1}'
    good = "sha256=" + hmac.new(b"app-secret", body, hashlib.sha256).hexdigest()
    assert whatsapp.verify_signature(body, good, "app-secret")
    assert not whatsapp.verify_signature(body, good, "otro")
    assert not whatsapp.verify_signature(body, None, "app-secret")
    assert not whatsapp.verify_signature(body + b" ", good, "app-secret")


def test_mexican_numbers_compare_equal():
    assert whatsapp.normalize_number("5218112345678") == whatsapp.normalize_number("+52 81 1234 5678")


def test_deliver_inside_window_sends_everything(services):
    package = _ready(services)
    whatsapp.mark_inbound(services.repo, datetime.now(UTC) - timedelta(hours=2))
    assert whatsapp.deliver(services, package) == "sent"
    assert len(services.wa.sent) > 20
    assert all(m["to"] == "528112345678" for m in services.wa.sent)
    assert services.repo.get_package(DAY).status == "delivered"


def test_deliver_outside_window_sends_template(services):
    package = _ready(services)
    whatsapp.mark_inbound(services.repo, datetime.now(UTC) - timedelta(hours=25))
    assert whatsapp.deliver(services, package) == "template"
    assert len(services.wa.sent) == 1
    template = services.wa.sent[0]["template"]
    assert template["name"] == "valac_paquete_listo" and template["language"]["code"] == "es_MX"
    assert template["components"][0]["parameters"][0]["text"] == "11 de diciembre"
    assert services.repo.get_setting(whatsapp.PENDING_KEY) == "2026-12-11"
