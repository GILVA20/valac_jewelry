from __future__ import annotations

from datetime import date, timedelta

import pytest

from valac_estudio import images, pipeline
from valac_estudio.catalog import StaticCatalog
from valac_estudio.llm import FakeProvider
from valac_estudio.repo import PackageRec
from valac_estudio.storage import StorageError, safe_path

pytestmark = pytest.mark.unit

DAY = date(2026, 12, 11)


def test_render_package_generates_four_checked_images(services, fake):
    pipeline.generate(services, DAY)
    result = images.render_package(services, DAY)
    assert [i["slot"] for i in result] == ["feed", "story1", "story2", "story3"]
    assert all(i["url"].startswith("https://test.local/admin/contenido/media/estudio/packages/2026-12-11/") for i in result)
    assert result[0]["attempts"] == 2 and result[0]["warning"] is None  # el fake falla el primer chequeo
    assert [i["attempts"] for i in result[1:]] == [1, 1, 1]
    assert services.storage.local_file("estudio/packages/2026-12-11/feed-v1.png").is_file()
    calls = len(fake.calls)
    images.render_package(services, DAY)
    assert len(fake.calls) == calls


class NeverPasses(FakeProvider):
    def check_image(self, image_bytes, checklist_text):
        self.calls.append(("check", ""))
        assert "13. SELF-CHECK" in checklist_text and "BRIEF:" in checklist_text
        return {"pass": False, "failed_points": ["(4) star flares"], "fix_instruction": "remove flares"}


def test_best_attempt_kept_with_warning(services):
    services.llm = NeverPasses()
    pipeline.generate(services, DAY)
    result = images.render_package(services, DAY)
    assert result[0]["attempts"] == 3
    assert result[0]["warning"] == "revisar: (4) star flares"
    assert result[0]["url"]


def test_regenerate_only_ai_and_bumps_version(services):
    pipeline.generate(services, DAY)
    images.render_package(services, DAY)
    entry = images.regenerate(services, DAY, 2, "los dedos")
    assert entry["url"].endswith("story1-v2.png")
    assert entry["corrections"] == ["los dedos"]
    with pytest.raises(images.ImageError):
        images.regenerate(services, DAY, 9, "x")


def test_real_material_is_used_and_never_regenerated(services):
    asset = images.ingest_asset(services, b"\xff\xd8jpeg", "image/jpeg", "Aurea en mano de clienta", "panel")
    assert asset.ai_description and "/estudio/assets/" in asset.url

    class RealFake(FakeProvider):
        def generate_json(self, system, user, schema_hint):
            data = super().generate_json(system, user, schema_hint)
            if schema_hint == "curation":
                data["winner"]["material"] = {"type": "real", "asset_id": asset.id}
            return data

    services.llm = RealFake()
    pipeline.generate(services, DAY)
    result = images.render_package(services, DAY)
    assert result[0]["source"] == "real" and result[0]["url"] == asset.url
    assert services.repo.get_asset(asset.id).used_on == DAY
    with pytest.raises(images.ImageError, match="no se altera"):
        images.regenerate(services, DAY, 1, "más luz")


def test_catalog_photo_is_used_as_is(services, aurea):
    services.catalog = StaticCatalog([aurea])
    services.repo.save_package(PackageRec(date=DAY - timedelta(days=1), pillar="momento", scene="ayer",
                                          caption_format="nota"))
    pipeline.generate(services, DAY)
    result = images.render_package(services, DAY)
    assert result[0]["source"] == "catalog" and result[0]["url"] == aurea.photo
    with pytest.raises(images.ImageError, match="no se altera"):
        images.regenerate(services, DAY, 1, "más brillo")


def test_ingest_rejects_unknown_types(services):
    with pytest.raises(images.ImageError):
        images.ingest_asset(services, b"%PDF", "application/pdf", "", "panel")


@pytest.mark.parametrize("bad", ["../x.png", "/etc/passwd", "a/../../b", "a\\b", ""])
def test_safe_path_rejects_traversal(bad):
    with pytest.raises(StorageError):
        safe_path(bad)


def test_supabase_upload_uses_supabase_public_url(tmp_path):
    from types import SimpleNamespace

    from valac_estudio.config import Config
    from valac_estudio.storage import Storage

    from .conftest import make_env

    calls = []

    class HTTP:
        def post(self, url, data, headers, timeout):
            calls.append((url, headers))
            return SimpleNamespace(status_code=200, text="")

    cfg = Config.from_env(make_env(tmp_path, ESTUDIO_DEMO="0", SUPABASE_URL="https://x.supabase.co",
                                   SUPABASE_SERVICE_ROLE_KEY="srk", CDN_BASE_URL="https://cdn.valac/products/"))
    url = Storage(cfg, http=HTTP()).upload(b"x", "packages/2026-12-11/feed-v1.png", "image/png")
    # El Worker del CDN solo sirve products/ (400 para estudio/...): el Estudio usa la URL pública de Supabase.
    assert url == "https://x.supabase.co/storage/v1/object/public/CatalogoJoyasValacJoyas/estudio/packages/2026-12-11/feed-v1.png"
    assert calls[0][0] == "https://x.supabase.co/storage/v1/object/CatalogoJoyasValacJoyas/estudio/packages/2026-12-11/feed-v1.png"
    assert calls[0][1]["x-upsert"] == "true"


@pytest.mark.unit
def test_legacy_cdn_urls_from_old_packages_are_rewritten(tmp_path):
    from valac_estudio.config import Config
    from valac_estudio.storage import fix_legacy_url

    from .conftest import make_env

    cfg = Config.from_env(make_env(tmp_path, ESTUDIO_DEMO="0", SUPABASE_URL="https://x.supabase.co",
                                   SUPABASE_SERVICE_ROLE_KEY="srk", CDN_BASE_URL="https://cdn.valac/products/"))
    old = "https://cdn.valac/products/estudio/packages/2026-12-15/feed-v1.jpg"
    assert fix_legacy_url(cfg, old) == (
        "https://x.supabase.co/storage/v1/object/public/CatalogoJoyasValacJoyas/estudio/packages/2026-12-15/feed-v1.jpg")
    product = "https://cdn.valac/products/anillo-aurea.jpg"
    assert fix_legacy_url(cfg, product) == product
    assert fix_legacy_url(cfg, None) is None
