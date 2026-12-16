"""Pruebas de la tienda con la app real (create_app), sin .env, sin Supabase y sin red."""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = ROOT / "valac_jewelry" / "templates"
FAKE_ENV = {
    "FLASK_ENV": "development",
    "SECRET_KEY": "test",
    "SUPABASE_URL": "https://test.supabase.co",
    "SUPABASE_KEY": "eyJhbGciOiJIUzI1NiJ9.eyJyb2xlIjoiYW5vbiJ9.test",
    "MP_ACCESS_TOKEN": "TEST-token",
    "MP_ACCESS_TOKEN_TEST": "TEST-token",
    "MP_PUBLIC_KEY": "TEST-public",
    "MP_PUBLIC_KEY_TEST": "TEST-public",
    "ESTUDIO_DEMO": "1",
}


class _NoSupabase:
    def table(self, *_a, **_k):
        raise RuntimeError("sin Supabase en pruebas")


@pytest.fixture
def store_app(monkeypatch):
    import os

    import dotenv

    # valac_jewelry hace load_dotenv(override=True) al importarse: nunca debe leer las llaves reales.
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: False)
    for key in list(os.environ):
        if key.startswith(("SUPABASE", "MP_", "MAIL_", "GOOGLE", "ANTHROPIC", "GMAIL", "FEDEX", "CDN_")):
            monkeypatch.delenv(key, raising=False)
    for key, value in FAKE_ENV.items():
        monkeypatch.setenv(key, value)
    for name in [m for m in sys.modules if m == "valac_jewelry" or m.startswith("valac_jewelry.")]:
        monkeypatch.delitem(sys.modules, name)

    from valac_jewelry import create_app

    app = create_app()
    app.config.update(TESTING=True)
    app.supabase = _NoSupabase()
    return app


def test_checkout_with_empty_cart_shows_empty_state_not_500(store_app):
    response = store_app.test_client().get("/checkout", base_url="https://www.valacjoyas.com")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "Tu carrito está vacío" in html and 'href="/collection/"' in html


def test_every_url_for_in_store_templates_points_to_a_real_endpoint(store_app):
    endpoints = {rule.endpoint for rule in store_app.url_map.iter_rules()}
    missing = []
    for path in sorted(TEMPLATES.rglob("*.html")):
        text = path.read_text(encoding="utf-8")
        for match in re.finditer(r"url_for\(\s*['\"]([\w.]+)['\"]", text):
            name = match.group(1)
            if name.startswith(".") or name in endpoints:
                continue
            line = text.count("\n", 0, match.start()) + 1
            missing.append(f"{path.relative_to(ROOT)}:{line} {name}")
    assert missing == [], "\n".join(missing)
