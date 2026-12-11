from __future__ import annotations

from datetime import date, timedelta

import pytest

from valac_estudio import pipeline
from valac_estudio.catalog import StaticCatalog
from valac_estudio.llm import FakeProvider, extract_context
from valac_estudio.repo import AssetRec, PackageRec

pytestmark = pytest.mark.unit

DAY = date(2026, 12, 11)  # viernes


def _pkg(day, pillar, fmt="lista de recuerdos", scene=None):
    return PackageRec(date=day, pillar=pillar, caption_format=fmt, scene=scene or f"escena {day}", score=90)


@pytest.mark.parametrize(
    "entries, prohibited",
    [
        ([], []),
        ([_pkg(DAY - timedelta(days=1), "pieza")], ["pieza"]),
        ([_pkg(DAY - timedelta(days=6), "momento"), _pkg(DAY - timedelta(days=3), "momento")], ["momento"]),
        ([_pkg(DAY - timedelta(days=3), "momento")], []),
        ([_pkg(DAY - timedelta(days=7), "momento"), _pkg(DAY - timedelta(days=3), "momento")], []),
    ],
)
def test_anti_repetition_pillars(entries, prohibited):
    assert pipeline.anti_repetition(entries, DAY)["pilares_prohibidos"] == prohibited


def test_anti_repetition_formats_and_scenes_7_days():
    rules = pipeline.anti_repetition(
        [_pkg(DAY - timedelta(days=7), "pieza", "diálogo", "valet"), _pkg(DAY - timedelta(days=8), "pieza", "nota", "x")],
        DAY,
    )
    assert rules["formatos_caption_prohibidos"] == ["diálogo"]
    assert rules["escenas_prohibidas"] == ["valet"]


def _ctx(catalog=None, **rules):
    base = {
        "pilares_validos": list(pipeline.PILLARS),
        "pilares_prohibidos": [],
        "formatos_caption_validos": ["Micro-cuento en tercera persona", "expediente"],
        "formatos_caption_prohibidos": [],
        "escenas_prohibidas": [],
    }
    base.update(rules)
    return {"restricciones": base, "material_real_sin_usar": [], "catalogo": catalog or []}


def _winner(**overrides):
    winner = {
        "concept": "c", "pillar": "Momento", "scene": "valet", "caption_format": "micro-cuento en tercera persona",
        "keyword": "TALLA", "material": {"type": "ai", "asset_id": None}, "final_score": 90, "why_won": "w",
        "metric_48h": "m", "publish_time": "20:30", "gil_minutes": 30, "red_team": [{}, {}, {}],
    }
    winner.update(overrides)
    return {"candidates": [{}] * 5, "winner": winner}


CATALOG = [{"product_id": 7, "nombre": "Solitario Aurea", "foto": "mano sobre travertino"}]


@pytest.mark.parametrize(
    "winner, ctx, expected",
    [
        (_winner(), _ctx(), None),
        (_winner(pillar="pieza", material={"type": "catalog", "product_id": 7}), _ctx(CATALOG), None),
        (_winner(final_score=84), _ctx(), "Puntaje"),
        (_winner(), _ctx(pilares_prohibidos=["momento"]), "Pilar 'momento' prohibido"),
        (_winner(), _ctx(formatos_caption_prohibidos=["Micro-cuento en tercera persona"]), "ya se usó"),
        (_winner(scene="Valet."), _ctx(escenas_prohibidas=["valet"]), "Escena"),
        (_winner(pillar="prueba social"), _ctx(), "solo con material real"),
        (_winner(pillar="prueba social", material={"type": "catalog", "product_id": 7}), _ctx(CATALOG),
         "solo con material real"),
        (_winner(caption_format="expediente"), _ctx(), "solo con material real"),
        (_winner(pillar="pieza", material={"type": "catalog", "product_id": 99}), _ctx(CATALOG), "no está en el catálogo"),
        (_winner(material={"type": "catalog", "product_id": 7}), _ctx(CATALOG), "pilares pieza o web_vitrina"),
        (_winner(gil_minutes=55), _ctx(), "máximo 40"),
    ],
)
def test_validate_curation(winner, ctx, expected):
    errors, _ = pipeline.validate_curation(winner, ctx)
    if expected is None:
        assert errors == []
        assert winner["winner"]["caption_format"] == "Micro-cuento en tercera persona"
    else:
        assert any(expected in e for e in errors), errors


def test_generate_full_package_with_fake(services, fake):
    package = pipeline.generate(services, DAY)
    assert package.status == "ready"
    assert package.pillar == "momento" and package.score == 91 and package.keyword == "TALLA"
    assert package.warnings == []
    data = package.data
    assert data["llm_text_calls"] == 2
    assert [b["slot"] for b in data["package"]["briefs"]] == ["feed", "story1", "story2", "story3"]
    assert data["package"]["weekly"] is None
    calls = len(fake.calls)
    assert pipeline.generate(services, DAY).id == package.id
    assert len(fake.calls) == calls


def test_next_day_rotates_pillar_format_and_scene(services):
    first = pipeline.generate(services, DAY)
    second = pipeline.generate(services, DAY + timedelta(days=1))
    assert (second.pillar, second.caption_format, second.scene) != (first.pillar, first.caption_format, first.scene)
    assert second.pillar != first.pillar and second.caption_format != first.caption_format


def test_sunday_includes_weekly(services):
    package = pipeline.generate(services, date(2026, 12, 13))
    assert package.data["package"]["weekly"]["juan_piece"]["keyword"] == "TALLA"


def test_catalog_photo_feeds_the_pieza_pillar(services, fake, aurea):
    services.catalog = StaticCatalog([aurea])
    services.repo.save_package(_pkg(DAY - timedelta(days=1), "momento", scene="ayer"))
    package = pipeline.generate(services, DAY)
    assert package.pillar == "pieza"
    feed = package.data["package"]["briefs"][0]
    assert (feed["source"], feed["product_id"]) == ("catalog", 7)
    # La foto se describió una vez con visión y quedó guardada para no gastar de nuevo.
    assert services.repo.get_product_note(7, aurea.photo)
    assert ("describe", "image/png") in fake.calls
    ctx = pipeline.build_context(services, services.knowledge(), DAY)
    assert ctx["catalogo"][0]["nombre"] == "Solitario Aurea" and ctx["catalogo"][0]["en_vitrina"] is True


def test_catalog_failure_does_not_stop_the_package(services):
    class Broken:
        def products(self):
            raise RuntimeError("supabase caído")

    services.catalog = Broken()
    assert pipeline.generate(services, DAY).status == "ready"


class DirtyFake(FakeProvider):
    def __init__(self, fix: bool):
        super().__init__()
        self.fix = fix

    def generate_json(self, system, user, schema_hint):
        data = super().generate_json(system, user, schema_hint)
        if schema_hint == "package":
            data["post"]["caption"] = "Una pieza atemporal, con descuento!"
        if schema_hint == "correction" and not self.fix:
            data = {"fields": {k: "Sigue siendo atemporal." for k in extract_context(user)["campos"]}}
        return data


def test_lint_correction_fixes_caption(services):
    services.llm = DirtyFake(fix=True)
    package = pipeline.generate(services, DAY)
    assert package.warnings == []
    assert package.data["lint_attempts"] == 1
    assert "atemporal" not in package.data["package"]["post"]["caption"]


def test_lint_failure_leaves_visible_warning_and_respects_budget(services):
    services.llm = DirtyFake(fix=False)
    package = pipeline.generate(services, DAY)
    assert package.data["llm_text_calls"] == 4
    assert any("Copy con reglas incumplidas" in w for w in package.warnings)


class BadFirstCuration(FakeProvider):
    def __init__(self):
        super().__init__()
        self.curations = 0

    def generate_json(self, system, user, schema_hint):
        data = super().generate_json(system, user, schema_hint)
        if schema_hint == "curation":
            self.curations += 1
            if self.curations == 1:
                data["winner"]["final_score"] = 70
            else:
                assert "Puntaje final 70" in user
        return data


def test_curation_retry_with_errors(services):
    services.llm = BadFirstCuration()
    package = pipeline.generate(services, DAY)
    assert package.score == 91
    assert package.data["llm_text_calls"] == 3


def test_screen_recording_when_other_pillars_are_exhausted(services):
    for offset, pillar in ((1, "proceso_privado"), (2, "web_vitrina"), (3, "momento"), (4, "pieza"),
                           (5, "momento"), (6, "pieza")):
        services.repo.save_package(_pkg(DAY - timedelta(days=offset), pillar, scene=f"s{offset}"))
    package = pipeline.generate(services, DAY)
    assert package.pillar == "web_vitrina"
    assert package.data["package"]["screen_recording_steps"]


def test_force_regenerates_and_releases_assets(services):
    pipeline.generate(services, DAY)
    asset = services.repo.add_asset(AssetRec(kind="image", mime="image/jpeg", url="u", path="p", used_on=DAY))
    pipeline.generate(services, DAY, force=True)
    assert services.repo.get_asset(asset.id).used_on is None
