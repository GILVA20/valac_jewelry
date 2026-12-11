from __future__ import annotations

import pytest

from valac_estudio import cli
from valac_estudio.llm import FakeProvider
from valac_estudio.repo import MemoryRepo

from .conftest import make_env

pytestmark = pytest.mark.integration


def test_daily_dry_run_is_idempotent(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("dotenv.load_dotenv", lambda *a, **k: False)
    for key, value in make_env(tmp_path, WHATSAPP_DRY_RUN="0").items():
        monkeypatch.setenv(key, value)
    repo = MemoryRepo()  # ESTUDIO_DEMO crea un repo en memoria por proceso; lo compartimos entre corridas
    monkeypatch.setattr("valac_estudio.services.MemoryRepo", lambda: repo)
    monkeypatch.setattr("valac_estudio.services.build_provider", lambda cfg: FakeProvider())

    assert cli.main(["daily", "--date", "2026-12-11", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "[WhatsApp dry-run] PLANTILLA valac_paquete_listo" in out  # sin mensajes de Gil: fuera de la ventana
    assert "Paquete nuevo 2026-12-11" in out

    assert cli.main(["command", "VER", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "HOY · viernes 11 de diciembre" in out and "IMAGE https://test.local/admin/contenido/media/" in out

    assert cli.main(["daily", "--date", "2026-12-11", "--dry-run"]) == 0
    assert "ya se había entregado" in capsys.readouterr().out
    assert len(repo.packages) == 1


def test_check_lists_missing_variables(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("dotenv.load_dotenv", lambda *a, **k: False)
    for key, value in make_env(tmp_path, ESTUDIO_DEMO="0", WHATSAPP_DRY_RUN="0", ESTUDIO_LLM_PROVIDER="gemini",
                               WHATSAPP_APP_SECRET="").items():
        monkeypatch.setenv(key, value)
    for key in ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY", "GOOGLE_GENAI_API_KEY", "GEMINI_API_KEY",
                "WHATSAPP_TOKEN", "WHATSAPP_PHONE_NUMBER_ID"):
        monkeypatch.delenv(key, raising=False)
    assert cli.main(["check"]) == 1
    out = capsys.readouterr().out
    for name in ("SUPABASE_SERVICE_ROLE_KEY", "GOOGLE_GENAI_API_KEY", "WHATSAPP_TOKEN", "WHATSAPP_APP_SECRET"):
        assert name in out
