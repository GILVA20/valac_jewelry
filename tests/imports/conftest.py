"""Tests de valac-imports: sin red, sin Supabase real, sin .env real."""
from __future__ import annotations

from pathlib import Path

import pytest

from valac_imports.scripts.fixtures import load_email as load_fixture  # noqa: F401 - usado por los tests

FIXTURES = Path(__file__).parent / "fixtures"
ASSETS = Path(__file__).parent / "assets"

_ENV_VARS = (
    "SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY", "GMAIL_CLIENT_ID", "GMAIL_CLIENT_SECRET",
    "GMAIL_REFRESH_TOKEN", "FEDEX_API_KEY", "FEDEX_SECRET_KEY", "FEDEX_ENV", "NTFY_TOPIC",
    "NOTIFY_DRY_RUN", "ALLOW_GMAIL_DRAFTS", "IMPORTER_NAME", "IMPORTER_RFC", "IMPORTER_PLACE",
    "SIMPLIFIED_LIMIT_USD", "IMPORTS_CUSTOMS_PORT", "IMPORTS_PUBLIC_URL",
    "FEDEX_TRACKER", "TRACK17_TOKEN",
)


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch):
    """Nunca leer el .env real ni heredar credenciales del shell."""
    monkeypatch.setattr("valac_imports.config.load_dotenv", lambda *a, **k: False)
    for name in _ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("IMPORTER_NAME", "Importador Prueba")
    monkeypatch.setenv("IMPORTER_RFC", "XAXX010101000")
    monkeypatch.setenv("IMPORTER_PLACE", "Ciudad Prueba, Estado")


@pytest.fixture
def settings(tmp_path):
    from dataclasses import replace

    from valac_imports.config import load_settings

    return replace(load_settings(), local_storage_dir=tmp_path / "storage")


def all_fixtures() -> list[Path]:
    return sorted(FIXTURES.rglob("*.json"))
