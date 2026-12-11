from __future__ import annotations

from datetime import date

import pytest

from valac_estudio import commands, pipeline
from valac_estudio.commands import parse
from valac_estudio.dates import parse_date_es
from valac_estudio.knowledge import RUTA_SETTING_KEY

pytestmark = pytest.mark.unit

TODAY = date(2026, 12, 10)


@pytest.mark.parametrize(
    "text, name, args",
    [
        ("Paquete de hoy", "run", {"date": TODAY, "force": False}),
        ("Ejecutar ahora", "run", {"date": TODAY, "force": False}),
        ("paquete del 11 de diciembre", "run", {"date": date(2026, 12, 11), "force": False}),
        ("Paquete de mañana", "run", {"date": date(2026, 12, 11), "force": False}),
        ("Paquete del 2 de enero", "run", {"date": date(2027, 1, 2), "force": False}),
        ("Rehaz el paquete de hoy", "run", {"date": TODAY, "force": True}),
        ("VER", "ver", {}),
        ("ver", "ver", {}),
        ("Ayuda", "help", {}),
        ("Revisión semanal", "weekly", {}),
        ("revision semanal", "weekly", {}),
        ("Caption para: el estuche en el buró", "caption", {"text": "el estuche en el buró"}),
        ("Responde este DM: ¿cuánto cuesta el Aurea?", "dm", {"text": "¿cuánto cuesta el Aurea?"}),
        ("Prepara mi cita con: Andrés, propone en Año Nuevo", "appointment", {"text": "Andrés, propone en Año Nuevo"}),
        ("Corrige 2: los dedos", "correct", {"number": 2, "text": "los dedos"}),
        ("corrige la imagen 3 - menos brillo", "correct", {"number": 3, "text": "menos brillo"}),
        ("Hola qué tal", "unknown", {"text": "Hola qué tal"}),
    ],
)
def test_parse_commands(text, name, args):
    cmd = parse(text, TODAY)
    assert cmd.name == name
    for key, value in args.items():
        assert cmd.args[key] == value


@pytest.mark.parametrize(
    "text, views, dms, citas, note, day",
    [
        ("Resultados: vistas 1200, DMs 3, citas 1, nota: buen reel", 1200, 3, 1, "buen reel", date(2026, 12, 9)),
        ("resultados: VISTAS 1,200 dms 3 citas 0", 1200, 3, 0, "", date(2026, 12, 9)),
        ("Resultados: citas 2, DMs 5, vistas 2.5k", 2500, 5, 2, "", date(2026, 12, 9)),
        ("Resultados del 8 de diciembre: 900 vistas, 2 DMs, 1 cita", 900, 2, 1, "", date(2026, 12, 8)),
        ("Resultados: vistas 1.300, nota: el domingo flojo", 1300, None, None, "el domingo flojo", date(2026, 12, 9)),
    ],
)
def test_parse_results(text, views, dms, citas, note, day):
    args = parse(text, TODAY).args
    assert (args["views"], args["dms"], args["appointments"], args["note"], args["date"]) == (views, dms, citas, note, day)


def test_parse_route_preserves_original_text():
    cmd = parse("Ruta del mes: RUTA — ENERO 2027\nFase única · palabra clave: ENERO", TODAY)
    assert cmd.name == "route" and cmd.args["text"].startswith("RUTA — ENERO 2027\nFase")
    assert parse("Ruta del mes: default", TODAY).args["reset"] is True


@pytest.mark.parametrize(
    "text, expected",
    [("hoy", TODAY), ("ayer", date(2026, 12, 9)), ("pasado mañana", date(2026, 12, 12)), ("el 24 dic", date(2026, 12, 24)),
     ("2026-12-31", date(2026, 12, 31)), ("24/12", date(2026, 12, 24)), ("el viernes", date(2026, 12, 11)), ("nada", None)],
)
def test_parse_date_es(text, expected):
    assert parse_date_es(text, TODAY) == expected


def _texts(services):
    return [m["text"]["body"] for m in services.wa.sent if m["type"] == "text"]


def test_results_command_saves_and_adjusts(services):
    commands.HANDLERS["results"](services, parse("Resultados: vistas 1200, DMs 0, citas 0", TODAY))
    row = services.repo.get_result(date(2026, 12, 9))
    assert (row.views, row.dms) == (1200, 0)
    assert _texts(services)[0].startswith("Registrado · miércoles 9 de diciembre")
    assert "Ajuste:" in _texts(services)[0]


def test_route_command(services):
    commands.HANDLERS["route"](services, parse("Ruta del mes: " + "Enero: compromisos después de fiestas. " * 3, TODAY))
    assert services.repo.get_setting(RUTA_SETTING_KEY).startswith("Enero")
    assert services.knowledge().ruta_source == "settings"


def test_caption_command_sends_label_then_text_alone(services):
    commands.HANDLERS["caption"](services, parse("Caption para: estuche en el buró", TODAY))
    texts = _texts(services)
    assert texts[0] == "Caption · pégalo en el post"
    assert texts[1].startswith("Llevas tres semanas")


def test_dm_command_lints_and_corrects(services, fake):
    replies = iter(["Claro! El precio es $30,000.", "Con gusto te explico en una cita privada de 45 minutos."])
    fake.generate_text = lambda system, user: next(replies)
    commands.HANDLERS["dm"](services, parse("Responde este DM: cuánto cuesta", TODAY))
    assert _texts(services) == ["Respuesta al DM · pégala tal cual", "Con gusto te explico en una cita privada de 45 minutos."]


def test_ver_resends_latest(services):
    pipeline.generate(services, TODAY)
    commands.HANDLERS["ver"](services, parse("VER", TODAY))
    assert _texts(services)[0].startswith("HOY · jueves 10 de diciembre")


def test_weekly_command(services):
    pipeline.generate(services, date(2026, 12, 9))
    commands.handle(services, "Revisión semanal")
    texts = _texts(services)
    assert texts[0].startswith("Revisión semanal")
    assert texts[1].startswith("Pieza para Juan")
