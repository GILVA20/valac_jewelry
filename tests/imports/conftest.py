"""Tests de valac-imports: sin red, sin Supabase real, sin .env real."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from valac_imports.domain.models import Attachment, Email

FIXTURES = Path(__file__).parent / "fixtures"
ASSETS = Path(__file__).parent / "assets"

_ENV_VARS = (
    "SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY", "GMAIL_CLIENT_ID", "GMAIL_CLIENT_SECRET",
    "GMAIL_REFRESH_TOKEN", "FEDEX_API_KEY", "FEDEX_SECRET_KEY", "FEDEX_ENV", "NTFY_TOPIC",
    "NOTIFY_DRY_RUN", "ALLOW_GMAIL_DRAFTS", "IMPORTER_NAME", "IMPORTER_RFC", "IMPORTER_PLACE",
    "SIMPLIFIED_LIMIT_USD", "IMPORTS_CUSTOMS_PORT",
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


def load_fixture(path: Path) -> Email:
    raw = json.loads(path.read_text(encoding="utf-8"))
    atts = tuple(
        Attachment(filename=a["filename"], mime_type=a.get("mime_type", "application/pdf"),
                   attachment_id=a.get("attachment_id"),
                   data=a["text"].encode("utf-8") if "text" in a else None)
        for a in raw.get("attachments", [])
    )
    return Email(
        message_id=raw["message_id"], thread_id=raw.get("thread_id", raw["message_id"]),
        sender=raw["from"], to=raw.get("to", ""), subject=raw["subject"],
        date=datetime.fromisoformat(raw["date"]), body=raw["plaintextBody"],
        label_ids=tuple(raw.get("label_ids", [])), attachments=atts,
        rfc_message_id=raw.get("rfc_message_id"),
    )


def all_fixtures() -> list[Path]:
    return sorted(FIXTURES.rglob("*.json"))


@pytest.fixture
def fixture_email():
    def _load(parser: str, name: str) -> Email:
        return load_fixture(FIXTURES / parser / name)
    return _load
