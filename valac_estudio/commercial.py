"""Objetivo comercial por fecha del paquete y validación determinista del caption de venta.

La fecha siempre es la del paquete (no el reloj del servidor). Fuera de diciembre y enero no hay objetivo
y el comportamiento es el de siempre. Los chequeos son heurísticas sobre el texto: no garantizan calidad, solo
atrapan fallas objetivas (sin CTA, promesas no verificadas, fecha equivocada) para corregirlas o rechazarlas.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

from .dates import MONTHS
from .lint import CAPTION_FIELDS, Linter, Violation, fold

MAIN_CAPTION = "post.caption"
FREE_CAPTION = "caption"
CTA_FIELDS = {MAIN_CAPTION, "post.caption_short", FREE_CAPTION}

CHANNELS = (
    "Escribir por DM o WhatsApp, consultar disponibilidad y tiempos de piezas de vitrina, o agendar una cita "
    "privada para diseñar el anillo."
)
NO_PROMISES = (
    "No prometas disponibilidad, entrega, fechas, stock ni 'llega a tiempo': nada de eso está confirmado. "
    "Si hablas de tiempos, invita a CONSULTAR disponibilidad y tiempos."
)
NO_FEAR = (
    "No vendas con miedo (equivocarse, no llegar, la talla como problema, el estrés): vende el sueño de darle un "
    "anillo pensado para ella y el momento que van a vivir."
)

SEASONS: dict[str, dict[str, Any]] = {
    "diciembre": {
        "objetivo": "Impulsar la compra del anillo para una pedida de fin de año.",
        "cta_obligatorio": True,
        "enfoque": (
            "El sueño de la pedida: él a punto de darle un anillo pensado solo para ella, ella sin saber lo que "
            "viene, el momento que van a vivir juntos y lo que un novio es capaz de hacer por ella. Conecta ese "
            "sueño con una acción concreta AHORA. Se vende el sueño, nunca el miedo. El caption no narra la imagen."
        ),
        "cta": CHANNELS,
        "palabra_clave_sugerida": "PEDIDA",
        "no_hacer": [NO_PROMISES, NO_FEAR, "No hables del 14 de febrero ni de San Valentín.",
                     "Sin presión artificial (no 'últimos días', no 'solo hoy')."],
    },
    "diciembre_pausa": {
        "objetivo": "Pausa de Navidad: emoción pura, cero venta (regla de la ruta).",
        "cta_obligatorio": False,
        "enfoque": "La pareja y el momento, sin invitación comercial.",
        "cta": "",
        "palabra_clave_sugerida": "",
        "no_hacer": [NO_PROMISES],
    },
    "enero": {
        "objetivo": "Ayudar a planear con anticipación la pedida del 14 de febrero.",
        "cta_obligatorio": True,
        "enfoque": (
            "El sueño de una pedida pensada con tiempo: el 14 de febrero le va a dar un anillo diseñado solo para "
            "ella. Comunica planeación y consulta de tiempos, nunca garantía de entrega. Se vende el sueño, nunca el "
            "miedo."
        ),
        "cta": CHANNELS + " Menciona el 14 de febrero.",
        "palabra_clave_sugerida": "FEBRERO",
        "no_hacer": [NO_PROMISES, NO_FEAR, "No hables de Navidad ni de fin de año como si fueran hoy.",
                     "Sin presión artificial (no 'se acaba el tiempo')."],
    },
}

CTA_VERB = re.compile(r"\b(escrib\w+|mand\w+|consult\w+|agend\w+|reserv\w+|pregunt\w+|cuent\w+|solicit\w+|llam\w+)\b")
CTA_TARGET = re.compile(r"\b(dm|whatsapp|mensaje|cita|disponibilidad|tiempos)\b")
PROPOSAL = re.compile(
    r"pedid|propon\w*|propuest|compromis|dar el paso|pedirle|pedir su mano|que se case|casarte|casarse|anillo"
)
PROMISES: list[tuple[str, re.Pattern[str]]] = [
    ("entrega inmediata", re.compile(r"entrega\s+inmediata|entregamos\s+(hoy|manana|en\s+\d+)|lista\s+para\s+entrega")),
    ("garantía de tiempos", re.compile(r"garantiz\w+|garantizad\w+|sin\s+falta")),
    ("llega a tiempo", re.compile(
        r"llega\w*\s+(muy\s+bien\s+|bien\s+)?(a\s+tiempo|antes\s+del|al\s+\d+|para\s+(navidad|el\s+\d+|san\s+valentin))"
        r"|(todavia|aun)\s+(llegas|llegamos|alcanzas|alcanzamos|da\s+tiempo)")),
    ("inventario", re.compile(
        r"en\s+stock|ultima[s]?\s+pieza|quedan\s+\d+|disponible[s]?\s+hoy"
        r"|(piezas?|solitarios?|anillos?)\s+(listos?|listas?|disponibles?)")),
]
FEB14 = re.compile(r"14\s+de\s+febrero|san\s+valentin")
DEC_ONLY = re.compile(r"nochebuena|esta\s+navidad|antes\s+de\s+navidad|este\s+fin\s+de\s+ano")
# Señales de que el caption narra la imagen en vez de vender: encabezado de guion, reloj, cuenta regresiva o una
# secuencia de 3+ acciones distintas en pretérito ("guardó", "apoyó", "cerró"). Se mira sobre el texto con acentos.
SCRIPT_HEADER = re.compile(r"\b(INT|EXT)\.\s")
DIALOGUE = re.compile(r"^\s*[—–]\s*\S", re.MULTILINE)
CLOCK = re.compile(r"\b\d{1,2}:\d{2}\b|\bfaltaban\s+\w+\s+minutos\b", re.IGNORECASE)
PRETERITE = re.compile(r"\b\w{2,}ó\b", re.IGNORECASE)
NARRATIVE_VERBS = 3
FEAR = re.compile(r"\bmiedo|\btem(e|es|er|ia|iendo)\b|equivoc\w*|\bno\s+llegar\w*|\bpreocup\w*|\bangusti\w*"
                  r"|\bestres\w*|\bapuro\b|por\s+perdid\w+|\bno\s+alcanz\w+")


def narrative_reason(text: str) -> str | None:
    if SCRIPT_HEADER.search(text):
        return "acotación de guion"
    if DIALOGUE.search(text):
        return "diálogo"
    if CLOCK.search(text):
        return "hora o cuenta regresiva"
    verbs = {m.group(0).lower() for m in PRETERITE.finditer(text)}
    if len(verbs) >= NARRATIVE_VERBS:
        return "secuencia de acciones (" + ", ".join(sorted(verbs)[:4]) + ")"
    return None


def objective_for(day: date) -> dict[str, Any] | None:
    """Objetivo comercial de la fecha del paquete; None fuera de diciembre y enero."""
    if day.month == 12:
        key = "diciembre_pausa" if day.day in (25, 26) else "diciembre"
    elif day.month == 1:
        key = "enero"
    else:
        return None
    return {"temporada": key, **SEASONS[key]}


def route_warning(ruta_text: str, day: date, source: str) -> str | None:
    """Avisa cuando el encabezado de la ruta nombra otro mes o año que el de la fecha del paquete."""
    header = fold(next((ln for ln in ruta_text.splitlines() if ln.strip()), ""))
    month = next((m for name, m in sorted(MONTHS.items(), key=lambda kv: -len(kv[0]))
                  if re.search(rf"\b{name}\b", header)), None)
    year = re.search(r"\b(20\d{2})\b", header)
    if month is None or (month == day.month and (year is None or int(year.group(1)) == day.year)):
        return None
    origin = "personalizada (admin)" if source == "settings" else "por defecto"
    return (f"La ruta {origin} parece de otro mes o año ('{header[:60].strip()}') y el paquete es del "
            f"{day.isoformat()}: la fase y la palabra clave pueden no corresponder. Actualiza la ruta en el admin.")


def check_text(objective: dict[str, Any] | None, field: str, text: str) -> list[Violation]:
    if not text:
        return []
    found: list[Violation] = []
    if field in CAPTION_FIELDS:
        reason = narrative_reason(text)
        if reason:
            found.append(Violation(field, "caption narrativo",
                                   f"narra la imagen ({reason}); vende el sueño: gancho, sueño, cómo lo hacemos "
                                   "realidad y CTA"))
        fear = FEAR.search(fold(text))
        if fear:
            found.append(Violation(field, "vende con miedo",
                                   f"'{fear.group(0)}': vende el sueño de darle un anillo pensado para ella"))
    if not objective:
        return found
    folded = fold(text)
    found += [Violation(field, "promesa no verificada", label)
              for label, pattern in PROMISES if pattern.search(folded)]
    season = objective["temporada"]
    if field in CAPTION_FIELDS:
        if season == "diciembre" and FEB14.search(folded):
            found.append(Violation(field, "fecha equivocada", "diciembre apunta a la pedida de fin de año"))
        if season == "enero" and DEC_ONLY.search(folded):
            found.append(Violation(field, "fecha equivocada", "enero apunta a planear el 14 de febrero"))
    if field in CTA_FIELDS and objective["cta_obligatorio"]:
        if not PROPOSAL.search(folded):
            found.append(Violation(field, "sin foco en la pedida", "habla de la propuesta y de la pareja"))
        if season == "enero" and not FEB14.search(folded):
            found.append(Violation(field, "sin fecha objetivo", "menciona el 14 de febrero"))
        sentences = re.split(r"[.\n;!?]", folded)
        if not any(CTA_VERB.search(s) and CTA_TARGET.search(s) for s in sentences):
            found.append(Violation(field, "sin CTA accionable",
                                   "di qué hacer: escribir por DM o WhatsApp, consultar disponibilidad y "
                                   "tiempos o agendar cita privada"))
    return found


class SeasonalLinter:
    """Linter de marca + chequeos comerciales de la fecha del paquete. Misma interfaz que Linter."""

    def __init__(self, base: Linter, day: date) -> None:
        self.base = base
        self.day = day
        self.objective = objective_for(day)

    def lint_text(self, field: str, text: str) -> list[Violation]:
        return self.base.lint_text(field, text) + check_text(self.objective, field, text)

    def lint_fields(self, fields: dict[str, str]) -> list[Violation]:
        return [v for field, text in fields.items() for v in self.lint_text(field, text)]
