from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from . import images, prompts
from .commercial import SeasonalLinter, objective_for
from .daily import run_daily
from .dates import parse_date_es
from .knowledge import RUTA_SETTING_KEY
from .lint import Linter, fold
from .pipeline import date_es
from .repo import PackageRec, ResultRec
from .whatsapp import PENDING_KEY, send_package

log = logging.getLogger(__name__)

HELP = """Comandos VALAC:
• Paquete de hoy / Ejecutar ahora / Paquete del 11 de diciembre / Paquete de mañana
• Rehaz el paquete de hoy (lo vuelve a generar)
• VER (reenvía el último paquete)
• Resultados: vistas 1200, DMs 3, citas 1, nota: ...
• Revisión semanal
• Caption para: ...
• Responde este DM: ...
• Prepara mi cita con: ...
• Corrige 2: los dedos
• Ruta del mes: (pega la ruta) · Ruta del mes: default
• Foto o video con el texto "Material: descripción"
• Ayuda"""


@dataclass
class Command:
    name: str
    args: dict[str, Any] = field(default_factory=dict)


def _after_prefix(text: str, pattern: str) -> str:
    match = re.match(pattern, text.strip(), flags=re.I | re.S)
    return match.group(1).strip() if match else ""


def _number(raw: str) -> int:
    raw = raw.strip().lower().replace(" ", "")
    multiplier = 1000 if raw.endswith("k") else 1
    raw = raw.rstrip("k")
    if multiplier == 1000:
        return int(round(float(raw.replace(",", ".")) * 1000))
    if re.fullmatch(r"\d{1,3}([.,]\d{3})+", raw):
        return int(re.sub(r"[.,]", "", raw))
    return int(float(raw.replace(",", ".")))


def _metric(text: str, labels: str) -> int | None:
    num = r"(\d[\d.,]*\s?k?)\b"
    for pattern in (rf"\b(?:{labels})\b\s*[:=]?\s*{num}", rf"{num}\s*(?:{labels})\b"):
        match = re.search(pattern, text)
        if match:
            return _number(match.group(1))
    return None


def parse_results(text: str, today: date) -> dict[str, Any]:
    note_match = re.search(r"\bnota\s*:\s*(.*)$", text, flags=re.I | re.S)
    note = note_match.group(1).strip() if note_match else ""
    body = text[: note_match.start()] if note_match else text
    body = re.sub(r"^\s*resultados?\s*:?", "", body, flags=re.I)
    folded = fold(body)
    return {
        "views": _metric(folded, "vistas|vista|views|reproducciones"),
        "dms": _metric(folded, "dms|dm|mensajes"),
        "appointments": _metric(folded, "citas|cita"),
        "note": note,
        "date": parse_date_es(body, today) or today - timedelta(days=1),
    }


def parse(text: str, today: date) -> Command:
    raw = (text or "").strip()
    f = fold(raw)
    if f in {"ayuda", "help", "comandos", "menu", "?"}:
        return Command("help")
    if f in {"ver", "ver paquete", "ver."}:
        return Command("ver")
    if re.match(r"^(rehaz|rehacer|regenera)", f):
        return Command("run", {"date": parse_date_es(raw, today) or today, "force": True})
    if re.match(r"^(paquete|ejecutar ahora|ejecuta ahora|ejecutar|genera el paquete)\b", f):
        return Command("run", {"date": parse_date_es(raw, today) or today, "force": False})
    if re.match(r"^resultados?\b", f):
        return Command("results", parse_results(raw, today))
    if re.match(r"^revision\s+semanal\b", f):
        return Command("weekly")
    if re.match(r"^caption\s+para\b", f):
        return Command("caption", {"text": _after_prefix(raw, r"caption\s+para\s*:?\s*(.*)$")})
    if re.match(r"^responde\s+(este|el|a\s+este)\s+dm\b", f):
        return Command("dm", {"text": _after_prefix(raw, r"responde\s+(?:este|el|a\s+este)\s+dm\s*:?\s*(.*)$")})
    if re.match(r"^prepara\s+(mi\s+)?cita\s+con\b", f):
        return Command("appointment", {"text": _after_prefix(raw, r"prepara\s+(?:mi\s+)?cita\s+con\s*:?\s*(.*)$")})
    correct = re.match(r"^corrige\s+(?:la\s+)?(?:imagen\s+)?(\d+)\s*[:\-,]?\s*(.+)$", raw, flags=re.I | re.S)
    if correct:
        return Command("correct", {"number": int(correct.group(1)), "text": correct.group(2).strip()})
    if re.match(r"^ruta\s+del\s+mes\b", f):
        body = _after_prefix(raw, r"ruta\s+del\s+mes\s*:?\s*(.*)$")
        return Command("route", {"text": body, "reset": fold(body) in {"default", "restaurar", "restaurar default"}})
    return Command("unknown", {"text": raw})


# ------------------------------------------------------------------ ejecución


def current_package(repo: Any, today: date) -> PackageRec | None:
    pending = repo.get_setting(PENDING_KEY)
    if pending:
        package = repo.get_package(date.fromisoformat(pending))
        if package is not None:
            return package
    return repo.latest_package(today + timedelta(days=1))


def adjustment_line(views: int | None, dms: int | None, appointments: int | None) -> str | None:
    if views and views >= 300 and not dms:
        return "Ajuste: hubo alcance y cero DMs; mañana la palabra clave va en la story 3 antes de las 21:00."
    if dms and dms >= 3 and not appointments:
        return "Ajuste: hay DMs sin cita; contesta con la respuesta guardada y ofrece dos horarios concretos."
    return None


def _send_copy(services: Any, label: str, text: str, linter: Any, field_name: str, system: str) -> None:
    if linter is not None:
        violations = linter.lint_text(field_name, text)
        if violations:
            fix = prompts.correction_user({field_name: text}, [str(v) for v in violations],
                                          getattr(linter, "objective", None))
            text = services.llm.generate_text(system, fix + "\n\nDevuelve solo el texto corregido, sin JSON.")
            violations = linter.lint_text(field_name, text)
        if violations:
            services.wa.send_text("⚠ Revisa antes de usar: " + "; ".join(str(v) for v in violations))
    services.wa.send_text(label)
    services.wa.send_text(text)


def _run(services: Any, cmd: Command) -> str:
    day: date = cmd.args["date"]
    services.wa.send_text(f"Armando el paquete del {date_es(day)}. Te lo mando en unos minutos.")
    return run_daily(services, day, force=cmd.args.get("force", False), resend=True)


def _ver(services: Any, cmd: Command) -> str:
    package = current_package(services.repo, services.cfg.today())
    if package is None:
        services.wa.send_text("Aún no hay paquetes. Escribe 'Paquete de hoy'.")
        return "sin paquetes"
    send_package(services, package)
    return f"reenviado {package.date.isoformat()}"


def _results(services: Any, cmd: Command) -> str:
    a = cmd.args
    if a["views"] is None and a["dms"] is None and a["appointments"] is None:
        services.wa.send_text("No encontré números. Formato: Resultados: vistas 1200, DMs 3, citas 1, nota: ...")
        return "sin números"
    row = services.repo.get_result(a["date"]) or ResultRec(date=a["date"])
    for key in ("views", "dms", "appointments"):
        if a[key] is not None:
            setattr(row, key, a[key])
    if a["note"]:
        row.note = a["note"]
    services.repo.save_result(row)
    summary = f"vistas {row.views or 0}, DMs {row.dms or 0}, citas {row.appointments or 0}"
    line = adjustment_line(row.views, row.dms, row.appointments)
    services.wa.send_text(f"Registrado · {date_es(a['date'])}: {summary}" + (f"\n{line}" if line else ""))
    return f"resultados {a['date'].isoformat()}"


def weekly_context(repo: Any, today: date) -> dict[str, Any]:
    packages = repo.packages_range(today - timedelta(days=6), today + timedelta(days=1))
    results = {r.date: r for r in repo.results_range(today - timedelta(days=13), today + timedelta(days=1))}
    return {
        "fecha": today.isoformat(),
        "paquetes": [
            {
                "fecha": p.date.isoformat(), "pilar": p.pillar, "formato_caption": p.caption_format,
                "escena": p.scene, "palabra_clave": p.keyword, "puntaje": p.score,
                "caption": ((p.data or {}).get("package") or {}).get("post", {}).get("caption"),
                "resultados": {
                    "vistas": results[p.date].views, "dms": results[p.date].dms,
                    "citas": results[p.date].appointments, "nota": results[p.date].note,
                } if p.date in results else None,
            }
            for p in packages
        ],
    }


def _weekly(services: Any, cmd: Command) -> str:
    knowledge = services.knowledge()
    ctx = weekly_context(services.repo, services.cfg.today())
    if not ctx["paquetes"]:
        services.wa.send_text("No hay paquetes en los últimos 7 días para revisar.")
        return "sin datos"
    system = prompts.system_prompt(knowledge)
    review = services.llm.generate_json(system, prompts.weekly_user(ctx), "weekly")
    services.wa.send_text(
        f"Revisión semanal\n{review.get('summary') or ''}\nGanó: {review.get('winner_of_week') or '-'}\n"
        f"Ajuste: {review.get('adjustment') or '-'}\nFoco: {review.get('focus_next_week') or '-'}"
    )
    juan = review.get("juan_piece") or {}
    if juan.get("caption"):
        _send_copy(
            services, f"Pieza para Juan · reel del {juan.get('package_date') or '-'} · palabra clave {juan.get('keyword') or '-'}",
            str(juan["caption"]), Linter(knowledge.copy), "caption", prompts.system_prompt(knowledge, json_mode=False),
        )
    return "revisión semanal enviada"


def _free_text(task: str, label: str, lint_field: str | None) -> Callable[[Any, Command], str]:
    def handler(services: Any, cmd: Command) -> str:
        if not cmd.args.get("text"):
            services.wa.send_text("Falta el texto después de los dos puntos. Escribe 'Ayuda' para ver ejemplos.")
            return "sin texto"
        knowledge = services.knowledge()
        system = prompts.system_prompt(knowledge, json_mode=False)
        # Sin fecha en el texto no hay objetivo estacional: nunca se usa el reloj del servidor para adivinarlo.
        day = parse_date_es(cmd.args["text"], services.cfg.today()) if task == "caption" else None
        text = services.llm.generate_text(
            system, prompts.free_text_user(task, cmd.args["text"], objective_for(day) if day else None))
        linter = (SeasonalLinter(Linter(knowledge.copy), day) if day else Linter(knowledge.copy)) if lint_field else None
        _send_copy(services, label, text, linter, lint_field or task, system)
        return f"{task} enviado"

    return handler


def _correct(services: Any, cmd: Command) -> str:
    package = current_package(services.repo, services.cfg.today())
    if package is None:
        services.wa.send_text("No hay paquete para corregir. Escribe 'Paquete de hoy'.")
        return "sin paquete"
    try:
        entry = images.regenerate(services, package.date, cmd.args["number"], cmd.args["text"])
    except images.ImageError as exc:
        services.wa.send_text(str(exc))
        return str(exc)
    caption = f"{cmd.args['number']}. {entry['label']} corregida" + (f" · {entry['warning']}" if entry.get("warning") else "")
    services.wa.send_image(entry["url"], caption)
    return f"imagen {cmd.args['number']} corregida"


def _route(services: Any, cmd: Command) -> str:
    if cmd.args["reset"]:
        services.repo.set_setting(RUTA_SETTING_KEY, None)
        message = "Ruta del mes restaurada al archivo default."
    elif len(cmd.args["text"]) < 40:
        message = "La ruta es muy corta. Pega la ruta completa después de 'Ruta del mes:'."
    else:
        services.repo.set_setting(RUTA_SETTING_KEY, cmd.args["text"])
        message = f"Ruta del mes actualizada ({len(cmd.args['text'])} caracteres). Aplica desde el próximo paquete."
    services.wa.send_text(message)
    return message


def _help(services: Any, cmd: Command) -> str:
    services.wa.send_text(HELP)
    return "ayuda"


def _unknown(services: Any, cmd: Command) -> str:
    services.wa.send_text("No entendí. Escribe 'Ayuda' para ver los comandos.")
    return "comando desconocido"


HANDLERS: dict[str, Callable[[Any, Command], str]] = {
    "help": _help,
    "ver": _ver,
    "run": _run,
    "results": _results,
    "weekly": _weekly,
    "caption": _free_text("caption", "Caption · pégalo en el post", "caption"),
    "dm": _free_text("dm", "Respuesta al DM · pégala tal cual", "dm"),
    "appointment": _free_text("appointment", "Preparación de tu cita", None),
    "correct": _correct,
    "route": _route,
    "unknown": _unknown,
}


def handle(services: Any, text: str) -> str:
    cmd = parse(text, services.cfg.today())
    log.info("Comando %s", cmd.name)
    return HANDLERS[cmd.name](services, cmd)


def handle_media(services: Any, media_id: str, mime_hint: str, caption: str) -> str:
    match = re.match(r"^\s*material\s*:\s*(.*)$", caption or "", flags=re.I | re.S)
    if not match:
        services.wa.send_text("Para guardar material real, mándalo con el texto 'Material: descripción'.")
        return "media sin 'Material:'"
    data, mime = services.wa.download_media(media_id)
    try:
        asset = images.ingest_asset(services, data, mime or mime_hint, match.group(1), "whatsapp")
    except images.ImageError as exc:
        services.wa.send_text(str(exc))
        return str(exc)
    services.wa.send_text(f"Material #{asset.id} guardado.\n{asset.ai_description}".strip())
    return f"material {asset.id}"
