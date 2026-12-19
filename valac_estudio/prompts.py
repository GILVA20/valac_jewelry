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
    "3_biblia > 4_proceso > 1_marca. Excepción: si el contexto trae 'objetivo_comercial', ese objetivo define el "
    "enfoque y el CTA del caption sobre el cierre sobrio de 2_copy, sin romper ninguna regla de marca."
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
 "briefs": [{"slot": "feed|story1|story2|story3", "aspect_ratio": "4:5|9:16", "source": "ai|real|catalog|screen_recording|video_manual", "asset_id": int|null, "product_id": int|null, "brief_en": str|null, "video_brief_en": str|null}],
 "screen_recording_steps": str|null,
 "weekly": null | {"summary": str, "winner_of_week": str, "adjustment": str, "juan_piece": {"package_date": "YYYY-MM-DD", "caption": str, "keyword": str}, "focus_next_week": str}}""",
    "correction": """{"fields": {"<ruta del campo>": "<texto reescrito>"}}""",
    "review": """{"scores": {"realismo": int, "emocion": int, "venta": int, "biblia": int},
 "checks": {"pedida_pareja": bool, "cta_concreto": bool, "fecha_correcta": bool, "suena_humano": bool, "sin_promesas": bool},
 "notes": str,
 "fields": {"<ruta del campo al cliente>": "<texto reescrito>"},
 "briefs": {"<slot>": "<brief_en reescrito>"},
 "video_prompts": {"<slot>": "<prompt de video reescrito, 1200+ palabras>"}}""",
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


def objective_block(objective: dict[str, Any] | None) -> str:
    """Objetivo comercial de la fecha del paquete (commercial.objective_for), en texto para el prompt."""
    if not objective:
        return ""
    rules = "\n".join(f"- {r}" for r in objective["no_hacer"])
    cta = (f"CTA obligatorio en el caption, explícito y natural: {objective['cta']}\n"
           if objective["cta_obligatorio"] else "Esta fecha NO lleva CTA ni venta.\n")
    return (
        f"OBJETIVO COMERCIAL DE LA FECHA ({objective['temporada']}): {objective['objetivo']}\n"
        f"Enfoque: {objective['enfoque']}\n{cta}Prohibido:\n{rules}"
    )


def caption_rules(objective: dict[str, Any] | None) -> str:
    if objective and objective["cta_obligatorio"]:
        return (
            "CAPTION (rige el objetivo comercial de la fecha; en esta fecha manda sobre el cierre sobrio de 2_copy): "
            "escribe 3 captions con enfoques distintos (por ejemplo: él antes de pedirlo, ella sin saber lo que "
            "viene, el instante que van a vivir juntos), elige el más convincente para la fecha y pásalo por las 4 "
            "rondas. El caption ganador, en post.caption: (1) habla de la pedida y de la pareja y hace sentir algo; "
            "NO narra la imagen (nada de horas, objetos, gestos, diálogos, micro-cuento ni narración en tercera "
            "persona de lo que hacen él y ella: la escena ya está en la foto); le habla de tú a quien va a dar el "
            "paso; "
            "sigue GANCHO → SUEÑO → LO HACEMOS REALIDAD → CTA y vende el sueño (darle un anillo pensado solo para "
            "ella, lo que un novio es capaz de hacer por ella), nunca el miedo; (2) cierra con un CTA "
            "explícito y natural de 1 o 2 líneas que diga qué hacer (escribir por DM o WhatsApp, consultar "
            "disponibilidad y tiempos, o agendar cita privada); la palabra clave puede ir en mayúsculas si aclara; "
            "(3) no promete disponibilidad, entrega, fechas ni stock; (4) suena a una persona, sin presión artificial. "
            "Cero exclamaciones, 0 o 1 emoji, nunca precio, descuento, promo, oferta, kilates, gramos ni "
            "materiales, cero lista negra. caption_short conserva la emoción, la pedida y el CTA.\n"
        )
    if objective:
        return (
            "CAPTION: emoción pura de la pareja y el momento, sin invitación comercial ni CTA (pausa de Navidad). "
            "No narres la imagen. Cero exclamaciones, 0 o 1 emoji, nunca precio ni promesas, cero lista negra.\n"
        )
    return (
        "CAPTION: aplica el Manual de copy (2_copy): escribe 3 captions en 3 formatos, elige el que más vende (debe "
        "ser el winner.caption_format), pásalo por las 4 rondas y entrega solo el ganador en post.caption más una "
        "versión corta. GANCHO → SUEÑO → LO HACEMOS REALIDAD → CTA: vende el sueño, nunca el miedo; no narres la "
        "imagen (nada de horas, objetos, gestos, diálogos ni "
        "micro-cuento; háblale de tú a quien va a dar el paso) y cierra diciendo qué hacer (DM, WhatsApp o cita "
        "privada). Cero exclamaciones, 0 o 1 "
        "emoji, nunca precio, descuento, promo, oferta, kilates, gramos ni materiales, cero lista negra.\n"
    )


def curation_user(ctx: dict[str, Any]) -> str:
    objective = objective_block(ctx.get("objetivo_comercial"))
    focus = (
        f"{objective}\nLos 5 conceptos parten de la pareja, la pedida y la emoción del momento que están por "
        "vivir (enfoques distintos); la escena visual acompaña. El ganador es el más convincente para esta fecha.\n"
        if objective else ""
    )
    return (
        "Haz el PROCESO DE CURADURÍA COMPLETO de 4_proceso para el post de la fecha indicada: "
        "A) 5 conceptos de pilares, ángulos y formatos distintos; B) jurado con los 6 criterios y sus pesos, "
        "descarta < 70; C) refina los 2 mejores en 3 o 4 rondas hasta pasar 88; D) red team con 3 riesgos y su "
        "corrección; E) prioridad de material: material real de clientas (material_real_sin_usar) > foto de la "
        "tienda (catalogo, solo pilares pieza o web_vitrina) > grabación de pantalla de valacjoyas.com > IA.\n"
        f"{focus}"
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
        "- La fase y la palabra clave salen de la Ruta del mes para esta fecha. Si 'ruta_advertencia' trae texto, "
        "la ruta no cubre esta fecha: usa la fase del objetivo comercial y su palabra_clave_sugerida.\n"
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
        f"{objective_block(ctx.get('objetivo_comercial'))}\n"
        f"{caption_rules(ctx.get('objetivo_comercial'))}"
        "STORIES: 3; la 3 con la palabra clave y sticker de WhatsApp.\n"
        "whatsapp_message: para clientes pasados o referidos, con [Nombre], según el ancla de WhatsApp de la ruta.\n"
        "dm_reply: respuesta guardada para quien escriba la palabra clave; nunca precio (fase 4 de la cita).\n"
        "BRIEFS: exactamente 4 en este orden: feed (4:5), story1, story2, story3 (9:16). Si material.type es "
        "real, catalog o screen_recording, el feed usa ese source (asset_id si es real, product_id si es catalog; "
        "la foto no se edita) y brief_en=null; si es "
        "screen_recording llena screen_recording_steps con pasos numerados para grabar valacjoyas.com en el "
        "celular. Cada brief de IA en inglés, 300 a 500 palabras, con las secciones de 4_proceso G, aplicando "
        "la Biblia visual y el Criterio de Gil (6): empieza por el momento humano y el microgesto, nombra cámara, "
        "película y fuente de luz, y agrega 2 o 3 imperfecciones físicas para que no se vea IA.\n"
        "VIDEO: si un slot debe ser video (reel, clip, movimiento), NO se genera: pon source=video_manual, "
        "brief_en=null y video_brief_en con la idea del clip en 2 o 3 líneas en inglés. El prompt largo para "
        "Gemini chat se escribe aparte.\n"
        f"{weekly}\n\n{embed_context(data)}"
    )


def correction_user(fields: dict[str, str], violations: list[str], objective: dict[str, Any] | None = None) -> str:
    extra = f"\n{objective_block(objective)}\n" if objective else ""
    return (
        "Estos textos al cliente violan reglas del Manual de copy y de marca. Reescribe SOLO estos campos "
        "respetando el manual completo (misma intención y palabra clave; si la violación es 'caption narrativo' o "
        "'vende con miedo', reescribe el caption para vender el sueño: gancho, sueño, cómo lo hacemos realidad y "
        "CTA, sin narrar la imagen) y elimina cada violación. "
        "Devuelve todos los campos recibidos, con la misma ruta como clave.\n"
        f"{extra}"
        "Violaciones exactas:\n- " + "\n- ".join(violations) + "\n\n" + embed_context({"campos": fields, "objetivo_comercial": objective})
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
        "Aplica el Manual de copy completo: 3 captions en 3 formatos, 4 rondas, y entrega SOLO el ganador. "
        "No narres una escena ni vendas con miedo: gancho, sueño, cómo lo hacemos realidad y un CTA que diga qué "
        "hacer. Si abajo hay un objetivo "
        "comercial de la fecha, ese objetivo manda y el caption lleva su CTA."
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


def free_text_user(task: str, arg: str, objective: dict[str, Any] | None = None) -> str:
    text = FREE_TEXT_TASKS[task].format(arg=arg.strip())
    if task == "caption" and objective:
        text += "\n\n" + objective_block(objective) + "\n" + caption_rules(objective)
    return text


# ---------------------------------------------------------------- revisor de marketing (Gemini) y videos manuales

REVIEWER_PERSONA = (
    "Eres Mariana Leal, directora comercial de VALAC Joyas: 20 años vendiendo anillos de compromiso y joyería "
    "fina en Monterrey, San Pedro y Polanco. Sabes qué hace que un hombre de 30 a 45 años le escriba a una "
    "joyería a las 11 de la noche. Revisas lo que escribió el estratega (Claude), que escribe bien pero piensa "
    "analítico y frío y no vende como una persona. Tu trabajo es que se sienta, que venda y que nada se vea IA, "
    "sin romper las reglas de copy ni la Biblia visual."
)


def reviewer_system(knowledge: Knowledge) -> str:
    blocks = [REVIEWER_PERSONA, PRIORITY_NOTE]
    for key in ("ruta", "copy", "biblia", "criterio"):
        blocks.append(f"===== {TITLES[key]} =====\n{knowledge.get(key)}")
    blocks.append("Responde solo JSON válido con la forma pedida. Sin texto fuera del JSON.")
    return "\n\n".join(blocks)


def review_user(winner: dict[str, Any], pkg: dict[str, Any], fields: dict[str, str],
                objective: dict[str, Any] | None = None) -> str:
    briefs = {b["slot"]: b.get("brief_en") for b in pkg.get("briefs") or [] if b.get("source") == "ai"}
    videos = {b["slot"]: b.get("video_prompt_en") for b in pkg.get("briefs") or [] if b.get("video_prompt_en")}
    seller = (
        "Además revisa como VENDEDORA, no solo como editora, y responde 'checks' con true/false: "
        "vende_no_narra (¿el caption y la versión corta venden el sueño con gancho, sueño, cómo lo hacemos "
        "realidad y CTA, o narran la imagen como un cuento: horas, objetos, gestos, diálogos, narración en "
        "tercera persona de lo que hacen él y ella? Si narran, es false y los "
        "reescribes), "
        "sueno_no_miedo (¿vende el sueño de darle un anillo pensado para ella y el momento que van a vivir, o "
        "asusta con miedos: equivocarse, no llegar, la talla? Si asusta, es false), "
        "pedida_pareja (¿el caption habla de la pedida y de la pareja, o solo describe la escena?), "
        "cta_concreto (¿dice qué hacer: DM o WhatsApp, consultar disponibilidad y tiempos o agendar cita privada?"
        + ("" if objective and objective["cta_obligatorio"] else "; en esta fecha no aplica CTA: pon true si no lo hay")
        + "), fecha_correcta (¿corresponde al objetivo de la fecha y no a otra temporada?), suena_humano (¿suena "
        "a una persona y no a IA, ficha de producto ni cursilería?) y sin_promesas (¿evita prometer disponibilidad, "
        "entrega, fechas o stock que no están confirmados?). Un check en false cuenta como falla aunque los "
        "puntajes sean altos: corrige en 'fields' con textos que cumplan TODO esto sin romper el Manual de copy.\n"
    )
    return (
        "Revisa este paquete como lo haría Gil (6 · CRITERIO DE GIL). Califica de 1 a 10: realismo (¿los "
        "prompts y la idea evitan que se vea IA?), emocion (¿se siente un momento humano o es un objeto bonito?), "
        "venta (¿un cliente real escribiría la palabra clave?) y biblia (¿cumple la Biblia visual?).\n"
        f"{seller}"
        + (objective_block(objective) + "\n" if objective else "")
        + "Si todas son 8 o más y los checks son true, deja fields, briefs y video_prompts vacíos. Si alguna es "
        "menor a 8 o un check es false, reescribe SOLO "
        "lo necesario para subirla: en 'fields' los textos al cliente (usa exactamente las rutas recibidas, en "
        "español, cumpliendo el Manual de copy: cero exclamaciones, 0 o 1 emoji, sin precio ni lista negra, misma "
        "palabra clave), en 'briefs' los brief_en en inglés (300 a 500 palabras, misma escena e idea, más real "
        "y más emoción) y en 'video_prompts' los prompts de video (inglés, más de 1200 palabras). "
        "'notes': 2 a 4 líneas en español para Gil: qué no vendía o qué se veía IA y qué cambiaste.\n\n"
        + embed_context({"winner": {k: winner.get(k) for k in ("concept", "pillar", "scene", "keyword", "why_won")},
                         "textos_al_cliente": fields, "briefs": briefs, "video_prompts": videos,
                         "objetivo_comercial": objective})
    )


VIDEO_MIN_WORDS = 1200


def video_system(knowledge: Knowledge) -> str:
    blocks = [
        "You are the art director of VALAC Joyas writing a prompt that Gil will paste by hand into Gemini chat "
        "(Veo) to make a short vertical video. Nothing is generated automatically.",
        f"===== {TITLES['biblia']} =====\n{knowledge.biblia}",
        f"===== {TITLES['criterio']} =====\n{knowledge.criterio}",
        "Answer only with the final prompt in English, ready to paste. No title, no quotes, no explanations.",
    ]
    return "\n\n".join(blocks)


def video_user(winner: dict[str, Any], brief: dict[str, Any], words: int | None = None) -> str:
    longer = (f"\n\nYour previous version had {words} words. Expand it to well over {VIDEO_MIN_WORDS} words by "
              "deepening the emotion, the set imperfections, the light changes and the second-by-second action.") \
        if words is not None else ""
    return (
        f"Write the video prompt for the {brief.get('slot')} slot ({brief.get('aspect_ratio') or '9:16'}). "
        f"It must be MORE THAN {VIDEO_MIN_WORDS} WORDS and follow section 5 of Gil's criteria, in this order: "
        "emotion and moment; characters; location and set with real imperfections; light; camera; action second "
        "by second (6 to 8 seconds, one action); the piece; sound and ambience; film look; 9:16 format and Instagram "
        "safe zone; negatives. It must look like a real film still in motion, never AI, and the emotion comes first."
        f"{longer}\n\n"
        + embed_context({"concept": winner.get("concept"), "scene": winner.get("scene"),
                         "keyword": winner.get("keyword"), "why_won": winner.get("why_won"),
                         "clip_idea": brief.get("video_brief_en")})
    )
