from __future__ import annotations

import logging
import re
from datetime import date, timedelta
from typing import Any

from . import prompts
from .catalog import catalog_context, ensure_notes
from .knowledge import caption_formats, scene_bank
from .lint import Linter, client_fields, fold, get_path, set_path
from .llm import Provider
from .repo import PackageRec

log = logging.getLogger(__name__)

WEEKDAYS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MONTHS = [
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
]
PILLARS: dict[str, str] = {
    "momento": "Momento",
    "pieza": "Pieza",
    "proceso_privado": "Proceso privado",
    "prueba_social": "Prueba social",
    "web_vitrina": "Web/Vitrina",
}
PILLAR_ALIASES: dict[str, str] = {
    "momento": "momento",
    "pieza": "pieza",
    "proceso_privado": "proceso_privado",
    "proceso": "proceso_privado",
    "prueba_social": "prueba_social",
    "web_vitrina": "web_vitrina",
    "web": "web_vitrina",
    "vitrina": "web_vitrina",
}
# real = material de clientas que sube Gil; catalog = foto de producto de la tienda.
MATERIAL_TYPES = {"real", "catalog", "screen_recording", "ai"}
CATALOG_PILLARS = {"pieza", "web_vitrina"}
SLOTS: list[tuple[str, str]] = [("feed", "4:5"), ("story1", "9:16"), ("story2", "9:16"), ("story3", "9:16")]
REAL_ONLY_FORMAT = "expediente"
MAX_TEXT_CALLS = 4
MIN_SCORE = 85
MAX_GIL_MINUTES = 40


class PipelineError(RuntimeError):
    pass


def date_es(day: date, with_weekday: bool = True) -> str:
    text = f"{day.day} de {MONTHS[day.month - 1]}"
    return f"{WEEKDAYS[day.weekday()]} {text}" if with_weekday else text


def canonical_pillar(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    key = re.sub(r"[^a-z]+", "_", fold(value)).strip("_")
    key = re.sub(r"^\d+_", "", key)
    return PILLAR_ALIASES.get(key)


def canonical_format(value: Any, valid: list[str]) -> str | None:
    if not isinstance(value, str):
        return None
    target = fold(value).strip(" .")
    return next((f for f in valid if fold(f) == target), None)


def same_scene(a: str | None, b: str | None) -> bool:
    if not a or not b:
        return False
    return re.sub(r"\W+", " ", fold(a)).strip() == re.sub(r"\W+", " ", fold(b)).strip()


class TextBudget:
    """Tope de llamadas de texto por paquete (PROMPT 0: máximo 4)."""

    def __init__(self, llm: Provider, limit: int = MAX_TEXT_CALLS) -> None:
        self.llm = llm
        self.limit = limit
        self.used = 0

    @property
    def remaining(self) -> int:
        return self.limit - self.used

    def json(self, system: str, user: str, schema: str) -> dict[str, Any]:
        if self.used >= self.limit:
            raise PipelineError(f"Se agotó el tope de {self.limit} llamadas de texto")
        self.used += 1
        return self.llm.generate_json(system, user, schema)


def anti_repetition(entries: list[PackageRec], day: date) -> dict[str, list[str]]:
    """Pilar distinto al de ayer y usado máximo 1 vez en los 6 días previos; formato y escena no usados en 7."""
    yesterday = day - timedelta(days=1)
    prev6 = [p for p in entries if day - timedelta(days=6) <= p.date <= yesterday]
    prohibited: list[str] = []
    for pillar in PILLARS:
        uses = [p for p in prev6 if p.pillar == pillar]
        if any(p.date == yesterday for p in uses) or len(uses) >= 2:
            prohibited.append(pillar)
    prev7 = [p for p in entries if day - timedelta(days=7) <= p.date <= yesterday]
    return {
        "pilares_prohibidos": prohibited,
        "formatos_caption_prohibidos": list(dict.fromkeys(p.caption_format for p in prev7 if p.caption_format)),
        "escenas_prohibidas": list(dict.fromkeys(p.scene for p in prev7 if p.scene)),
    }


def build_context(services: Any, knowledge: Any, day: date) -> dict[str, Any]:
    repo = services.repo
    entries = [p for p in repo.packages_range(day - timedelta(days=7), day) if p.pillar]
    results = repo.results_range(day - timedelta(days=14), day)
    unused = [{"id": a.id, "tipo": a.kind, "descripcion": a.description}
              for a in repo.list_assets(30, unused_only=True)]
    try:
        products = services.catalog.products()
        ensure_notes(services, products)
        catalog = catalog_context(services, products)
    except Exception:
        log.exception("No pude leer el catálogo; sigo sin él")
        catalog = []
    rules = anti_repetition(entries, day)
    return {
        "fecha": day.isoformat(),
        "fecha_texto": date_es(day),
        "dia_semana": WEEKDAYS[day.weekday()],
        "es_domingo": day.weekday() == 6,
        "hora_publicacion_default": services.cfg.publish_time_default,
        "ruta_fuente": knowledge.ruta_source,
        "historial_7_dias": [
            {"fecha": p.date.isoformat(), "pilar": p.pillar, "formato_caption": p.caption_format, "escena": p.scene,
             "palabra_clave": p.keyword, "puntaje": p.score}
            for p in entries
        ],
        "resultados_14_dias": [
            {"fecha": r.date.isoformat(), "vistas": r.views, "dms": r.dms, "citas": r.appointments, "nota": r.note}
            for r in results
        ],
        "material_real_sin_usar": unused,
        "catalogo": catalog,
        "banco_escenas": scene_bank(knowledge.copy),
        "restricciones": {
            **rules,
            "pilares_validos": list(PILLARS),
            "formatos_caption_validos": caption_formats(knowledge.copy),
            "prueba_social_disponible": bool(unused),
        },
    }


def validate_curation(cur: dict[str, Any], ctx: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Devuelve (errores, advertencias). Normaliza pilar y formato del winner in place."""
    errors: list[str] = []
    warnings: list[str] = []
    winner = cur.get("winner")
    if not isinstance(winner, dict):
        return ["Falta 'winner'"], warnings
    required = ["concept", "pillar", "scene", "caption_format", "keyword", "material", "final_score", "why_won",
                "metric_48h", "publish_time"]
    missing = [k for k in required if winner.get(k) in (None, "", [], {})]
    if missing:
        errors.append(f"Faltan campos en winner: {', '.join(missing)}")
    rules = ctx["restricciones"]
    pillar = canonical_pillar(winner.get("pillar"))
    if pillar is None:
        errors.append(f"Pilar inválido '{winner.get('pillar')}'; usa uno de {rules['pilares_validos']}")
    else:
        winner["pillar"] = pillar
        if pillar in rules["pilares_prohibidos"]:
            errors.append(f"Pilar '{pillar}' prohibido hoy (se usó ayer o 2 veces en los 6 días previos)")
    fmt = canonical_format(winner.get("caption_format"), rules["formatos_caption_validos"])
    if fmt is None:
        errors.append(f"Formato de caption inválido '{winner.get('caption_format')}'")
    else:
        winner["caption_format"] = fmt
        if any(fold(fmt) == fold(f) for f in rules["formatos_caption_prohibidos"]):
            errors.append(f"Formato de caption '{fmt}' ya se usó en los últimos 7 días")
    if any(same_scene(winner.get("scene"), s) for s in rules["escenas_prohibidas"]):
        errors.append(f"Escena '{winner.get('scene')}' ya se usó en los últimos 7 días")
    try:
        score = int(winner.get("final_score") or 0)
    except (TypeError, ValueError):
        score = 0
    winner["final_score"] = score
    if score < MIN_SCORE:
        errors.append(f"Puntaje final {score} < {MIN_SCORE}")
    material = winner.get("material") if isinstance(winner.get("material"), dict) else {}
    mtype = material.get("type")
    if mtype not in MATERIAL_TYPES:
        errors.append(f"material.type inválido '{mtype}'")
    unused_ids = {a["id"] for a in ctx["material_real_sin_usar"]}
    if mtype == "real" and material.get("asset_id") not in unused_ids:
        errors.append(f"asset_id {material.get('asset_id')} no está en material_real_sin_usar")
    if mtype == "catalog":
        photos = {p["product_id"] for p in ctx.get("catalogo", []) if p.get("foto")}
        if material.get("product_id") not in photos:
            errors.append(f"product_id {material.get('product_id')} no está en el catálogo con foto")
        if pillar not in CATALOG_PILLARS:
            errors.append("Las fotos del catálogo solo van en los pilares pieza o web_vitrina")
    if (pillar == "prueba_social" or fmt == REAL_ONLY_FORMAT) and mtype != "real":
        errors.append("Prueba social y 'expediente' solo con material real de clientes")
    minutes = winner.get("gil_minutes")
    if isinstance(minutes, (int, float)) and minutes > MAX_GIL_MINUTES:
        errors.append(f"El paquete pide {minutes} min a Gil (máximo {MAX_GIL_MINUTES})")
    if len(cur.get("candidates") or []) < 5:
        warnings.append("La curaduría devolvió menos de 5 conceptos")
    if len(winner.get("red_team") or []) < 3:
        warnings.append("El red team trae menos de 3 riesgos")
    return errors, warnings


def validate_package(pkg: dict[str, Any], winner: dict[str, Any]) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    post = pkg.get("post") if isinstance(pkg.get("post"), dict) else {}
    for key in ("publish_time", "on_screen_text", "music", "caption", "caption_short", "hashtags", "alt_text"):
        if not post.get(key):
            errors.append(f"Falta post.{key}")
    stories = pkg.get("stories") if isinstance(pkg.get("stories"), list) else []
    if len(stories) != 3 or not all(isinstance(s, dict) and s.get("text") for s in stories):
        errors.append("Se necesitan exactamente 3 stories con texto")
    for key in ("whatsapp_message", "dm_reply", "why_line"):
        if not pkg.get(key):
            errors.append(f"Falta {key}")
    briefs = {b.get("slot"): b for b in pkg.get("briefs") or [] if isinstance(b, dict)}
    missing = [slot for slot, _ in SLOTS if slot not in briefs]
    if missing:
        errors.append(f"Faltan briefs: {', '.join(missing)}")
        return errors, warnings
    pkg["briefs"] = [{**briefs[slot], "slot": slot, "aspect_ratio": ar} for slot, ar in SLOTS]
    material = winner.get("material") or {}
    feed = pkg["briefs"][0]
    if feed.get("source") != material.get("type"):
        errors.append(f"El feed debe usar el material del ganador ({material.get('type')})")
    feed.setdefault("asset_id", material.get("asset_id"))
    feed.setdefault("product_id", material.get("product_id"))
    if material.get("type") == "catalog":
        feed["product_id"] = material.get("product_id")
    if material.get("type") == "real":
        feed["asset_id"] = material.get("asset_id")
    for brief in pkg["briefs"]:
        source = brief.get("source")
        if source not in MATERIAL_TYPES:
            errors.append(f"{brief['slot']}: source inválido '{source}'")
        elif source == "ai":
            words = len(str(brief.get("brief_en") or "").split())
            if words == 0:
                errors.append(f"{brief['slot']}: falta brief_en (alternativa en imagen obligatoria)")
            elif not 300 <= words <= 500:
                warnings.append(f"Brief {brief['slot']} con {words} palabras (se piden 300–500)")
        elif source == "real" and not brief.get("asset_id"):
            errors.append(f"{brief['slot']}: material real sin asset_id")
        elif source == "catalog" and not brief.get("product_id"):
            errors.append(f"{brief['slot']}: foto de catálogo sin product_id")
        elif source == "screen_recording" and not pkg.get("screen_recording_steps"):
            errors.append("Falta screen_recording_steps para la grabación de pantalla")
    return errors, warnings


def generate(services: Any, day: date, *, force: bool = False) -> PackageRec:
    """Curaduría + paquete + lint. Idempotente por fecha salvo force=True."""
    repo = services.repo
    existing = repo.get_package(day)
    if existing is not None and existing.status != "error" and not force:
        return existing
    knowledge = services.knowledge()
    ctx = build_context(services, knowledge, day)

    budget = TextBudget(services.llm)
    getattr(services.llm, "drain_notices", list)()  # avisos de una corrida anterior que falló a la mitad
    system = prompts.system_prompt(knowledge)
    warnings: list[str] = []

    cur = budget.json(system, prompts.curation_user(ctx), "curation")
    errors, soft = validate_curation(cur, ctx)
    if errors:
        log.info("Curaduría %s rechazada: %s", day, errors)
        cur = budget.json(system, prompts.curation_retry_user(ctx, cur, errors), "curation")
        errors, soft = validate_curation(cur, ctx)
    warnings += soft
    if errors:
        hard = ("material real", "catálogo", "Falta 'winner'", "Faltan campos", "material.type")
        if any(h in e for e in errors for h in hard):
            raise PipelineError("La curaduría no cumplió reglas no negociables: " + "; ".join(errors))
        warnings.append("Curaduría con reglas incumplidas, revisa: " + "; ".join(errors))
    winner = cur["winner"]

    pkg = budget.json(system, prompts.package_user(ctx, winner), "package")
    errors, soft = validate_package(pkg, winner)
    if errors and budget.remaining > 0:
        retry = prompts.package_user(ctx, winner) + "\n\nTu respuesta anterior tenía estos errores:\n- " + "\n- ".join(errors)
        pkg = budget.json(system, retry, "package")
        errors, soft = validate_package(pkg, winner)
    if errors:
        raise PipelineError("El paquete vino incompleto: " + "; ".join(errors))
    warnings += soft
    if not ctx["es_domingo"]:
        pkg["weekly"] = None

    linter = Linter(knowledge.copy)
    violations = linter.lint_fields(client_fields(pkg))
    attempts = 0
    while violations and attempts < 2 and budget.remaining > 0:
        attempts += 1
        bad = sorted({v.field for v in violations})
        fields = {f: get_path(pkg, f) for f in bad}
        fixed = budget.json(system, prompts.correction_user(fields, [str(v) for v in violations]), "correction")
        for field_name, text in (fixed.get("fields") or {}).items():
            if field_name in fields and isinstance(text, str) and text.strip():
                set_path(pkg, field_name, text.strip())
        violations = linter.lint_fields(client_fields(pkg))
    if violations:
        warnings.append("Copy con reglas incumplidas, corrige antes de publicar: " + "; ".join(map(str, violations)))
    warnings += getattr(services.llm, "drain_notices", list)()

    if existing is not None:
        repo.release_assets(day)
    record = PackageRec(
        date=day,
        status="ready",
        data={
            "phase": cur.get("phase") or "",
            "curation": cur,
            "package": pkg,
            "images": [],
            "llm_text_calls": budget.used,
            "lint_attempts": attempts,
        },
        pillar=winner["pillar"],
        caption_format=winner["caption_format"],
        scene=str(winner["scene"])[:300],
        keyword=str(winner["keyword"]).upper()[:40],
        score=winner["final_score"],
        warnings=list(dict.fromkeys(warnings)),
    )
    return repo.save_package(record)
