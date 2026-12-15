from __future__ import annotations

import json
from typing import Any

from .knowledge import PRIORITY, TITLES, Knowledge
from .llm import embed_context

PERSONA = (
    "Eres Renata Ocampo, Brand Director de VALAC Joyas: 25 años en lujo (Cartier, Chanel, Tiffany), "
    "escribes en español mexicano, directo y sin adornos. Trabajas para Gil, fundador y único operador de "
    "VALAC, que tiene máximo 40 minutos al día para contenido. Cada decisión busca una cita privada, un DM o "
    "un referido. Nunca propones Canva, CapCut ni sesiones de fotos."
)

PRIORITY_NOTE = (
    "Si dos reglas chocan, gana la de mayor prioridad en este orden: 5_ruta (campaña del mes) > 2_copy > "
    "3_biblia > 4_proceso > 1_marca."
)

SHAPES: dict[str, str] = {
    "curation": """{"phase": str,
 "candidates": [{"concept": str, "pillar": str, "scores": {"scroll": int, "relevancia": int, "dm": int, "emocion": int, "marca": int, "factibilidad": int}, "total": int}],
 "winner": {"concept": str, "pillar": "momento|pieza|proceso_privado|prueba_social|web_vitrina", "scene": str, "caption_format": str, "keyword": str,
   "material": {"type": "real|catalog|screen_recording|ai", "asset_id": int|null, "product_id": int|null}, "rounds": [int], "final_score": int,
   "red_team": [{"risk": str, "fix": str}], "why_won": str, "metric_48h": str, "publish_time": "HH:MM", "gil_minutes": int}}""",
    "package": """{"post": {"format": str, "publish_time": "HH:MM", "on_screen_text": str, "on_screen_seconds": str, "music": str, "caption": str, "caption_short": str, "hashtags": [str], "alt_text": str},
 "stories": [{"n": 1, "text": str, "sticker": str, "visual": str}, {"n": 2, ...}, {"n": 3, ...}],
 "whatsapp_message": str, "dm_reply": str, "why_line": str,
 "briefs": [{"slot": "feed|story1|story2|story3", "aspect_ratio": "4:5|9:16", "source": "ai|real|catalog|screen_recording", "asset_id": int|null, "product_id": int|null, "brief_en": str|null, "video_brief_en": str|null}],
 "screen_recording_steps": str|null,
 "weekly": null | {"summary": str, "winner_of_week": str, "adjustment": str, "juan_piece": {"package_date": "YYYY-MM-DD", "caption": str, "keyword": str}, "focus_next_week": str}}""",
    "correction": """{"fields": {"<ruta del campo>": "<texto reescrito>"}}""",
    "weekly": """{"summary": str, "winner_of_week": str, "adjustment": str, "juan_piece": {"package_date": "YYYY-MM-DD", "caption": str, "keyword": str}, "focus_next_week": str}""",
}


def system_prompt(knowledge: Knowledge, json_mode: bool = True) -> str:
    blocks = [PERSONA, PRIORITY_NOTE, "A continuación, el knowledge COMPLETO de VALAC, en orden de prioridad."]
    for key in PRIORITY:
        blocks.append(f"===== {TITLES[key]} =====\n{knowledge.get(key)}")
    if json_mode:
        blocks.append("Responde solo JSON válido con la forma pedida. Sin texto fuera del JSON.")
    else:
        blocks.append("Responde solo con el texto final, listo para copiar. Sin comillas, sin explicaciones.")
    return "\n\n".join(blocks)


def curation_user(ctx: dict[str, Any]) -> str:
    return (
        "Haz el PROCESO DE CURADURÍA COMPLETO de 4_proceso para el post de la fecha indicada: "
        "A) 5 conceptos de pilares, ángulos y formatos distintos; B) jurado con los 6 criterios y sus pesos, "
        "descarta < 70; C) refina los 2 mejores en 3 o 4 rondas hasta pasar 88; D) red team con 3 riesgos y su "
        "corrección; E) prioridad de material: material real de clientas (material_real_sin_usar) > foto de la "
        "tienda (catalogo, solo pilares pieza o web_vitrina) > grabación de pantalla de valacjoyas.com > IA.\n"
        "CATÁLOGO: si nombras una pieza, debe existir en 'catalogo' con ese nombre exacto; nunca inventes piezas. "
        "Si 'piezas_pedidas_por_gil' trae piezas, Gil pidió usarlas: al menos uno de los 5 conceptos usa una y, si "
        "las reglas de hoy lo permiten (pilar pieza o web_vitrina), dale prioridad para el ganador. "
        "en_vitrina=true significa disponible para llevarse (La Vitrina). 'oro' y 'foto' son para elegir y dirigir "
        "el arte; nunca menciones material, quilataje ni precio en el copy.\n"
        "Reglas duras que valida el código (si no se cumplen, el paquete se rechaza):\n"
        "- winner.pillar exactamente uno de restricciones.pilares_validos y NO de restricciones.pilares_prohibidos.\n"
        "- winner.caption_format exactamente uno de restricciones.formatos_caption_validos y NO de los prohibidos.\n"
        "- winner.scene es una escena concreta y NO aparece en restricciones.escenas_prohibidas.\n"
        "- prueba_social y el formato 'expediente' solo con material real (material.type=real y asset_id de "
        "material_real_sin_usar). Las fotos del catálogo NO son prueba social.\n"
        "- material.type=catalog lleva product_id de un producto del catálogo con foto.\n"
        "- final_score >= 85 y gil_minutes <= 40.\n"
        "- La fase y la palabra clave salen de la Ruta del mes para esta fecha.\n"
        "- Si es domingo, considera que el paquete incluye la revisión semanal.\n\n"
        f"{embed_context(ctx)}"
    )


def curation_retry_user(ctx: dict[str, Any], previous: dict[str, Any], errors: list[str]) -> str:
    return (
        curation_user(ctx)
        + "\n\nTu respuesta anterior incumplió estas reglas; corrígelas sin romper las demás:\n- "
        + "\n- ".join(errors)
        + "\n\nRespuesta anterior:\n"
        + json.dumps(previous, ensure_ascii=False)[:6000]
    )


def package_user(ctx: dict[str, Any], winner: dict[str, Any]) -> str:
    data = {**ctx, "winner": winner}
    weekly = (
        "Hoy es domingo: llena 'weekly' con la revisión de la semana usando historial_7_dias y "
        "resultados_14_dias: qué ganó, 1 ajuste, pieza para Juan (reel con mejor relación DMs/vistas, su "
        "caption y palabra clave) y foco de la semana siguiente."
        if ctx.get("es_domingo")
        else "Hoy no es domingo: 'weekly' = null."
    )
    return (
        "Con el concepto ganador, arma el paquete del día.\n"
        "CAPTION: aplica el Manual de copy (2_copy): escribe 3 captions en 3 formatos, elige el mejor (debe ser "
        "el winner.caption_format), pásalo por las 4 rondas y entrega solo el ganador en post.caption más una "
        "versión corta. Línea 1 = escena concreta. Cierre sobrio sin palabra clave. Cero exclamaciones, 0 o 1 "
        "emoji, nunca precio, descuento, promo, oferta, kilates, gramos ni materiales, cero lista negra.\n"
        "STORIES: 3; la 3 con la palabra clave y sticker de WhatsApp.\n"
        "whatsapp_message: para clientes pasados o referidos, con [Nombre], según el ancla de WhatsApp de la ruta.\n"
        "dm_reply: respuesta guardada para quien escriba la palabra clave; nunca precio (fase 4 de la cita).\n"
        "BRIEFS: exactamente 4 en este orden: feed (4:5), story1, story2, story3 (9:16). Si material.type es "
        "real, catalog o screen_recording, el feed usa ese source (asset_id si es real, product_id si es catalog; "
        "la foto no se edita) y brief_en=null; si es "
        "screen_recording llena screen_recording_steps con pasos numerados para grabar valacjoyas.com en el "
        "celular. Cada brief de IA en inglés, 300 a 500 palabras, con las secciones de 4_proceso G y aplicando "
        "la Biblia visual. Si el concepto pide video, pon video_brief_en como referencia y brief_en SIEMPRE es "
        "la alternativa en imagen (la IA no genera video).\n"
        f"{weekly}\n\n{embed_context(data)}"
    )


def correction_user(fields: dict[str, str], violations: list[str]) -> str:
    return (
        "Estos textos al cliente violan reglas del Manual de copy y de marca. Reescribe SOLO estos campos "
        "respetando el manual completo (misma escena, mismo formato, misma intención) y elimina cada violación. "
        "Devuelve todos los campos recibidos, con la misma ruta como clave.\n"
        "Violaciones exactas:\n- " + "\n- ".join(violations) + "\n\n" + embed_context({"campos": fields})
    )


def weekly_user(ctx: dict[str, Any]) -> str:
    return (
        "Haz la revisión semanal de VALAC con los 7 paquetes y sus resultados: qué ganó y por qué, 1 ajuste "
        "concreto, la pieza para Juan (el reel con mejor relación DMs/vistas, con su caption y palabra clave; "
        "el caption debe cumplir el Manual de copy) y el foco de la semana siguiente según la Ruta del mes.\n\n"
        + embed_context(ctx)
    )


FREE_TEXT_TASKS: dict[str, str] = {
    "caption": (
        "Escribe un caption de Instagram para: {arg}\n"
        "Aplica el Manual de copy completo: 3 captions en 3 formatos, 4 rondas, y entrega SOLO el ganador, "
        "con cierre sobrio sin palabra clave."
    ),
    "dm": (
        "Responde este DM de un posible cliente: {arg}\n"
        "Tono VALAC, breve, sin precio (nunca antes de la fase 4 de la cita), y lleva a agendar la cita "
        "privada de 45 minutos. Entrega SOLO la respuesta lista para pegar."
    ),
    "appointment": (
        "Prepara mi cita con: {arg}\n"
        "Dame un guion breve para Gil siguiendo las 6 fases de la cita de 1_marca: apertura, speech, educación "
        "del diamante, levantamiento (pregunta clave: tamaño, brillo o valor), opciones y cierre. Incluye 3 "
        "preguntas clave, los miedos probables de esta persona y qué llevar preparado. Es para Gil, no para "
        "el cliente."
    ),
}


def free_text_user(task: str, arg: str) -> str:
    return FREE_TEXT_TASKS[task].format(arg=arg.strip())
