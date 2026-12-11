"""Tests del Estudio: sin red, sin Supabase real, sin .env real, sin gastar tokens ni mandar WhatsApp."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from valac_estudio.catalog import Product, StaticCatalog
from valac_estudio.config import PACKAGE_DIR, Config
from valac_estudio.llm import FakeProvider
from valac_estudio.repo import MemoryRepo
from valac_estudio.services import Services, build_services

TODAY = date(2026, 12, 10)  # jueves


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "unit: lógica pura, sin I/O")
    config.addinivalue_line("markers", "contract: mismo comportamiento contra los dobles de Supabase/Meta")
    config.addinivalue_line("markers", "integration: blueprints Flask y servicios ensamblados")
    config.addinivalue_line("markers", "e2e: flujos completos de varios días con todo simulado")


def make_env(tmp_path: Path, **overrides: str) -> dict[str, str]:
    env = {
        "ESTUDIO_DEMO": "1",
        "ESTUDIO_LLM_PROVIDER": "fake",
        "WHATSAPP_DRY_RUN": "1",
        "WHATSAPP_APP_SECRET": "app-secret",
        "WHATSAPP_VERIFY_TOKEN": "verify-me",
        "GIL_WHATSAPP": "528112345678",
        "ESTUDIO_BASE_URL": "https://test.local",
        "ESTUDIO_KNOWLEDGE_DIR": str(PACKAGE_DIR / "knowledge"),
        "ESTUDIO_MEDIA_DIR": str(tmp_path / "media"),
    }
    env.update(overrides)
    return env


@pytest.fixture(autouse=True)
def frozen_today(monkeypatch: pytest.MonkeyPatch) -> date:
    monkeypatch.setattr(Config, "today", lambda self: TODAY)
    return TODAY


@pytest.fixture
def cfg(tmp_path: Path) -> Config:
    return Config.from_env(make_env(tmp_path))


@pytest.fixture
def fake() -> FakeProvider:
    return FakeProvider()


class FakeHTTP:
    """Descarga de fotos del catálogo sin red."""

    def get(self, url, timeout=None):
        from types import SimpleNamespace

        from valac_estudio.llm import _png

        return SimpleNamespace(status_code=200, content=_png(4, 4, (200, 180, 150)), headers={})


@pytest.fixture
def services(cfg: Config, fake: FakeProvider) -> Services:
    return build_services(cfg, repo=MemoryRepo(), llm=fake, catalog=StaticCatalog(), http=FakeHTTP(), sync_jobs=True)


@pytest.fixture
def aurea() -> Product:
    return Product(id=7, nombre="Solitario Aurea", tipo_producto="anillo", tipo_oro="18k amarillo",
                   stock_total=1, destacado=True, images=("https://cdn.test/products/IMG_8812.webp",))
