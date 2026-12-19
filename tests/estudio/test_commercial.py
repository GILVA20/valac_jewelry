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


REAL_DEC18_CAPTION = (
    "Faltaban veinte minutos para el Uber y las maletas ya estaban junto a la puerta.\n"
    "Hasta ayer daba por perdido el 24.\n"
    "Guardó el sobre marfil en el bolsillo interior del abrigo, detrás de los pasaportes.\n"
    "Desde el pasillo, ella preguntó si no se le olvidaba nada.\n"
    "Él apoyó la mano por fuera del abrigo y cerró la puerta.\n\n"
    "Escríbenos por DM para agendar cita privada."
)
REAL_DEC18_SHORT = (
    "Guardó el sobre marfil detrás de los pasaportes. Cuando ella preguntó desde el pasillo si no se le olvidaba "
    "nada, él solo apoyó la mano sobre el abrigo y cerró la puerta.\n\nEl resto lo resolvemos en privado."
)


REAL_DEC19_CAPTION = (
    "—En enero nos tenemos que escapar un fin de semana.\n—Primero déjame terminar bien diciembre.\n\n"
    "En la mesa de Polanco todos piden digestivo menos él. Ella gira el tallo de la copa armando el viaje, sin "
    "imaginar la pregunta que él trae en la cabeza desde que llegó al restaurante. Ya decidió pedirle matrimonio "
    "este fin de año; solo le falta el anillo.\n\nSolitario Delia es parte de nuestra selección de vitrina. Si estás "
    "a punto de dar ese paso, escríbenos VITRINA por DM o WhatsApp para consultar disponibilidad y tiempos, o "
    "agendar una cita privada para diseñar el anillo."
)


@pytest.mark.parametrize("day", [DEC, MAR])
def test_narrative_captions_are_flagged_in_any_month(services, day):
    lint = SeasonalLinter(Linter(services.knowledge().copy), day)
    for field, text in (("post.caption", REAL_DEC18_CAPTION), ("post.caption_short", REAL_DEC18_SHORT),
                        ("post.caption", REAL_DEC19_CAPTION),
                        ("post.caption", "INT. RESTAURANTE — NOCHE\nÉl pide la cuenta.\nCita privada.")):
        assert "caption narrativo" in {v.rule for v in lint.lint_text(field, text)}, text
    selling = ("Ella no va a recordar el restaurante. Va a recordar que lo pensaste.\n"
               "Si vas a pedirle que se case contigo, la talla, la piedra y el secreto los vemos contigo.\n"
               "Escríbenos PEDIDA por DM y consulta disponibilidad y tiempos.")
    assert not lint.lint_text("post.caption", selling)
    assert not lint.lint_text("stories.0.text", REAL_DEC18_SHORT)  # la regla es del caption, no de las stories


def test_short_caption_needs_cta_in_season():
    rules = {v.rule for v in check_text(objective_for(DEC), "post.caption_short", "El resto lo resolvemos en privado.")}
    assert {"sin CTA accionable", "sin foco en la pedida"} <= rules


@pytest.mark.parametrize("day", [DEC, MAR])
def test_fear_selling_is_flagged_and_the_dream_passes(day):
    obj = objective_for(day)
    for fear in ("Te da miedo equivocarte de anillo.", "Hasta ayer daba por perdido el 24.",
                 "Si temes no llegar a tiempo con su anillo, escríbenos por DM.", "Sin estrés: pedida resuelta."):
        assert "vende con miedo" in {v.rule for v in check_text(obj, "post.caption", fear)}, fear
    dream = ("Hay novios que aprenden a cocinar su platillo favorito. Tú vas a darle un anillo que nadie más tiene, "
             "porque lo diseñamos pensando en ella.\nEscríbenos PEDIDA por DM y empecemos a hacerlo realidad.")
    assert not check_text(obj, "post.caption", dream)
    assert not check_text(obj, "dm_reply", "Cuéntame qué te preocupa y lo vemos.")  # solo el caption


def test_narrative_caption_goes_through_correction(services):
    class Narrator(FakeProvider):
        def generate_json(self, system, user, schema_hint):
            data = super().generate_json(system, user, schema_hint)
            if schema_hint == "package":
                data["post"]["caption"] = REAL_DEC18_CAPTION
            if schema_hint == "correction":
                assert "caption narrativo" in user and "sin narrar la imagen" in user
            return data

    services.llm = Narrator()
    package = pipeline.generate(services, DEC)
    caption = package.data["package"]["post"]["caption"]
    assert caption != REAL_DEC18_CAPTION and package.data["lint_attempts"] >= 1
    assert not any("narrativo" in w for w in package.warnings)


def test_prompts_no_longer_ask_for_a_scene_in_the_caption(services):
    sent = _record(services, "package")
    pipeline.generate(services, MAR)
    assert "Línea 1 = escena concreta" not in sent[0] and "no narres la imagen" in sent[0]
    copy = services.knowledge().copy
    assert "escena de cine" not in copy and "GANCHO" in copy


def test_free_text_caption_uses_objective_only_with_a_date():
    assert objective_for(MAR) is None
    assert objective_for(date(2026, 12, 3)) is not None
