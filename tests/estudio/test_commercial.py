"""Captions con objetivo comercial por fecha (diciembre/enero), CTA, revisión comercial y precedencia de la ruta."""
from __future__ import annotations

from datetime import date

import pytest

from valac_estudio import pipeline
from valac_estudio.commercial import (
    SeasonalLinter,
    check_text,
    objective_for,
    route_warning,
)
from valac_estudio.knowledge import load_knowledge
from valac_estudio.lint import Linter
from valac_estudio.llm import SEASONAL_CAPTIONS, FakeProvider, extract_context

pytestmark = pytest.mark.unit

DEC, JAN, MAR = date(2026, 12, 11), date(2027, 1, 12), date(2027, 3, 10)


def _record(services, schema: str) -> list[str]:
    sent: list[str] = []
    original = services.llm.generate_json

    def spy(system, user, schema_hint):
        if schema_hint == schema:
            sent.append(user)
        return original(system, user, schema_hint)

    services.llm.generate_json = spy
    return sent


def test_objective_follows_package_date_not_the_clock(services):
    # el reloj congelado del conftest es 2026-12-10; la fecha del paquete manda
    assert objective_for(DEC)["temporada"] == "diciembre"
    assert objective_for(JAN)["temporada"] == "enero"
    assert objective_for(date(2026, 12, 25))["cta_obligatorio"] is False
    assert objective_for(MAR) is None
    ctx_mar = pipeline.build_context(services, services.knowledge(), MAR)
    assert ctx_mar["objetivo_comercial"] is None


@pytest.mark.parametrize("day,season", [(DEC, "diciembre"), (JAN, "enero")])
def test_seasonal_package_has_cta_and_no_invented_promises(services, day, season):
    package = pipeline.generate(services, day)
    caption = package.data["package"]["post"]["caption"]
    assert [w for w in package.warnings if "ruta" not in w.lower()] == []  # la ruta por defecto es de diciembre: en enero avisa
    assert not Linter(services.knowledge().copy).lint_text("post.caption", caption)
    assert not check_text(objective_for(day), "post.caption", caption)
    assert caption == SEASONAL_CAPTIONS[season] or "WhatsApp" in caption or "DM" in caption


def test_other_month_keeps_previous_behavior(services):
    package = pipeline.generate(services, MAR)
    ctx = pipeline.build_context(services, services.knowledge(), MAR)
    assert ctx["objetivo_comercial"] is None
    assert package.data["package"]["post"]["caption"] not in SEASONAL_CAPTIONS.values()
    assert SeasonalLinter(Linter(services.knowledge().copy), MAR).objective is None


def test_prompts_carry_objective_and_cta_only_in_season(services):
    sent = _record(services, "package")
    pipeline.generate(services, DEC)
    ctx = extract_context(sent[0])
    assert ctx["objetivo_comercial"]["temporada"] == "diciembre"
    assert "CTA" in sent[0]

    services.llm = FakeProvider()
    sent = _record(services, "package")
    pipeline.generate(services, MAR)
    assert extract_context(sent[0])["objetivo_comercial"] is None


def test_check_text_flags_missing_cta_promises_and_wrong_season():
    dec, jan = objective_for(DEC), objective_for(JAN)
    kinds = lambda o, t: {v.rule for v in check_text(o, "post.caption", t)}
    assert "sin CTA accionable" in kinds(dec, "Él va a pedirle matrimonio y ella no lo sabe.")
    assert "promesa no verificada" in kinds(dec, "Pedida en diciembre. Entrega inmediata, escríbenos por WhatsApp.")
    assert "fecha equivocada" in kinds(dec, "Pedida del 14 de febrero. Escríbenos por DM.")
    assert "sin fecha objetivo" in kinds(jan, "Planea tu pedida. Escríbenos por DM para consultar tiempos.")
    assert "fecha equivocada" in kinds(jan, "Pedida en Nochebuena. Escríbenos por DM, 14 de febrero.")
    # frases reales del paquete del 18 dic 2026 que prometían tiempos e inventario sin datos
    for promise in ("Todavía llegamos muy bien al 24, tranquilo.", "Todavía tenemos solitarios listos en Vitrina.",
                    "Revisamos si te conviene un solitario disponible de nuestra Vitrina.",
                    "Si ya diste por perdido el 24, todavía llegas."):
        assert check_text(dec, "dm_reply", promise)[0].rule == "promesa no verificada", promise
    assert not check_text(dec, "dm_reply", "Escríbenos por DM y consulta disponibilidad y tiempos de la pedida.")
    ok = "Planea la pedida del 14 de febrero. Escríbenos por DM y consulta disponibilidad y tiempos."
    assert not check_text(jan, "post.caption", ok)
    assert not check_text(None, "post.caption", "cualquier cosa")
    assert not check_text(objective_for(date(2026, 12, 25)), "post.caption", "Feliz Navidad en pareja.")


def test_gemini_rewrite_without_cta_is_not_applied(services):
    class BadRewrite(FakeProvider):
        def review_json(self, system, user):
            data = super().review_json(system, user)
            data["fields"] = {"post.caption": "Una pedida preciosa. Llega a tiempo para Navidad."}
            return data

    services.llm = BadRewrite(review="reject", fail_first_checks=0)
    package = pipeline.generate(services, DEC)
    assert package.data["package"]["post"]["caption"] != "Una pedida preciosa. Llega a tiempo para Navidad."


def test_review_prompt_has_seller_checks_and_failed_checks_do_not_pass(services):
    class Spy(FakeProvider):
        seen = ""

        def review_json(self, system, user):
            Spy.seen = user
            data = super().review_json(system, user)
            data["checks"] = {"cta_concreto": False}
            return data

    services.llm = Spy(review="approve")
    package = pipeline.generate(services, JAN)
    for key in ("pedida_pareja", "cta_concreto", "fecha_correcta", "suena_humano", "sin_promesas"):
        assert key in Spy.seen
    assert extract_context(Spy.seen)["objetivo_comercial"]["temporada"] == "enero"
    assert package.data["review"]["passed"] is False


def test_stale_route_override_is_flagged_not_silently_used(services):
    services.repo.set_setting("ruta_mes", "RUTA DE NOVIEMBRE 2026\nFase vieja")
    knowledge = services.knowledge()
    assert knowledge.ruta_source == "settings"
    assert route_warning(knowledge.ruta, DEC, knowledge.ruta_source)
    package = pipeline.generate(services, DEC)
    assert any("ruta" in w.lower() and "otro mes" in w for w in package.warnings)
    # una ruta coherente con la fecha no avisa
    assert route_warning("RUTA DE DICIEMBRE 2026", DEC, "settings") is None
    default = load_knowledge(services.cfg.knowledge_dir, None)
    assert default.ruta_source != "settings"


def test_free_text_caption_uses_objective_only_with_a_date():
    assert objective_for(MAR) is None
    assert objective_for(date(2026, 12, 3)) is not None
