from __future__ import annotations

import pytest

from valac_estudio.config import PACKAGE_DIR
from valac_estudio.knowledge import (
    blacklist_items,
    caption_formats,
    load_knowledge,
    scene_bank,
    self_check,
)
from valac_estudio.lint import Linter

pytestmark = pytest.mark.unit

COPY = (PACKAGE_DIR / "knowledge" / "2_copy.md").read_text(encoding="utf-8")


def test_knowledge_sections_are_parsed():
    items = blacklist_items(COPY)
    assert {"atemporal", "taller", "más que una joya", "No es X, es Y"} <= set(items)
    assert len(caption_formats(COPY)) == 11
    assert "expediente" in caption_formats(COPY)
    assert len(scene_bank(COPY)) >= 15
    biblia = (PACKAGE_DIR / "knowledge" / "3_biblia.md").read_text(encoding="utf-8")
    check = self_check(biblia)
    assert check.startswith("13.") and "14." not in check


def test_route_override_replaces_only_route():
    k = load_knowledge(PACKAGE_DIR / "knowledge", "RUTA ENERO")
    assert k.ruta == "RUTA ENERO" and k.ruta_source == "settings"
    assert "MANUAL DE COPY" in k.copy


@pytest.fixture(scope="module")
def linter() -> Linter:
    return Linter(COPY)


@pytest.mark.parametrize(
    "text, rule",
    [
        ("Ella dijo que sí!", "exclamación"),
        ("La noche ✨ el anillo 💍", "emoji"),
        ("Conoce el precio en DM.", "precio"),
        ("Desde $25,000.", "precio"),
        ("Oro de 18k.", "precio"),
        ("Hasta 12 MSI.", "precio"),
        ("Promoción de diciembre.", "precio"),
        ("Una pieza atemporal.", "lista negra"),
        ("Esto es más que una joya.", "lista negra"),
        ("No es un anillo, es una promesa.", "lista negra"),
        ("No solo brilla, sino que acompaña.", "lista negra"),
        ("Descubre la colección.", "lista negra"),
        ("Hecho en nuestro taller.", "lista negra"),
        ("Lenta y suavemente, cuidadosamente lo abrió.", "-mente"),
    ],
)
def test_lint_catches(linter, text, rule):
    violations = linter.lint_text("post.caption", text)
    assert any(rule in v.rule for v in violations), violations


def test_lint_rhetorical_opening_only_in_captions(linter):
    assert linter.lint_text("post.caption", "¿Ya sabes su talla?\nCita privada.")
    assert not linter.lint_text("dm_reply", "¿Te acomoda una cita privada esta semana?")


@pytest.mark.parametrize(
    "text",
    [
        "Él no había probado bocado desde las cuatro de la tarde.\nEn la cocina alguien recalentaba el bacalao y "
        "discutía por el hielo.\nSacó la caja del saco antes del brindis, con los dedos fríos.\nElla no miró adentro. "
        "Lo miró a él.\nCita privada — link en perfil.",
        "Llevas tres semanas mirando su mano izquierda mientras maneja.\nSabes cómo reacciona cuando algo le sobra.\n"
        "No sabes la talla, ni cómo preguntar sin delatarte.\nNosotros guardamos secretos.\n"
        "Escríbenos por DM para agendar cita privada.",
        "Lo esencial cabe en un estuche.",
        "No es tarde. Es diciembre.",
        "Una sola luz 🕯",
    ],
)
def test_lint_accepts_approved_copy(linter, text):
    assert linter.lint_text("post.caption", text) == []
