"""Panel del Estudio en /admin/contenido. Mismo login y patrón que valac_imports (/admin/envios)."""
from __future__ import annotations

import hmac
import logging
import secrets
import uuid
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    render_template_string,
    request,
    send_file,
    session,
    url_for,
)
from flask_login import current_user

from valac_estudio import images
from valac_estudio.blocks import package_blocks
from valac_estudio.commercial import route_warning
from valac_estudio.config import Config, ConfigError
from valac_estudio.daily import run_daily
from valac_estudio.knowledge import FILES, RUTA_SETTING_KEY, read_file
from valac_estudio.pipeline import PILLARS, date_es
from valac_estudio.repo import ResultRec, utcnow
from valac_estudio.storage import fix_legacy_url
from valac_estudio.web import get_services
from valac_estudio.whatsapp import DM_TIMES_KEY, wa_link

log = logging.getLogger(__name__)

# Modos sin webhook de Meta: los comandos de Gil se escriben en el chat del admin.
CHAT_MODES = ("simulado", "correo")

bp = Blueprint("estudio", __name__, url_prefix="/admin/contenido", template_folder="templates",
               static_folder="static", static_url_path="/static")
CSS_FILE = Path(__file__).parent / "static" / "estudio.css"

SETUP_PAGE = """<!doctype html><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Contenido · configuración pendiente</title>
<body style="font-family:sans-serif;max-width:40rem;margin:3rem auto;padding:0 1rem;color:#0f1830">
<h1>Contenido Instagram: falta configuración</h1><p>{{ error }}</p>
{% if missing %}<p>Variables faltantes: <b>{{ missing|join(', ') }}</b></p>{% endif %}
<p>Pasos en <code>valac_estudio/README.md</code> → Puesta en marcha. <a href="/admin/">Volver al admin</a></p></body>"""


@bp.before_request
def _admin_only() -> Any:
    if not current_user.is_authenticated:
        return current_app.login_manager.unauthorized()
    if not getattr(current_user, "is_admin", False):
        abort(403)
    try:
        get_services()
    except ConfigError as exc:
        missing = Config.from_env().missing_for_production()
        return render_template_string(SETUP_PAGE, error=str(exc), missing=missing), 503
    if request.method == "POST":
        sent = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token", "")
        expected = session.get("estudio_csrf", "")
        if not expected or not hmac.compare_digest(sent, expected):
            abort(400, "CSRF inválido; recarga la página")
    return None


def _csrf_token() -> str:
    if "estudio_csrf" not in session:
        session["estudio_csrf"] = secrets.token_urlsafe(32)
    return session["estudio_csrf"]


@bp.context_processor
def _inject() -> dict[str, Any]:
    try:
        services = get_services()
    except ConfigError:
        return {}
    return {"csrf_token": _csrf_token(), "today": services.cfg.today(), "date_es": date_es, "PILLARS": PILLARS,
            "missing_config": services.cfg.missing_for_production(), "whatsapp_mode": services.cfg.whatsapp_mode,
            "chat_enabled": services.cfg.whatsapp_mode in CHAT_MODES, "wa_link": wa_link,
            "fix_url": lambda url: fix_legacy_url(services.cfg, url),
            "css_version": int(CSS_FILE.stat().st_mtime) if CSS_FILE.exists() else 0}


def _parse_day(value: str | None) -> date:
    try:
        return date.fromisoformat(value or "")
    except ValueError:
        abort(400, "Fecha inválida (usa AAAA-MM-DD)")


@bp.get("/")
def index() -> Any:
    return redirect(url_for("estudio.package_view", day=get_services().cfg.today().isoformat()))


@bp.get("/p/<day>")
def package_view(day: str) -> Any:
    services = get_services()
    target = _parse_day(day)
    package = services.repo.get_package(target)
    blocks = package_blocks(package, services.cfg, services.repo.get_setting(DM_TIMES_KEY)) if package else []
    sources = {i + 1: img.get("source") for i, img in enumerate((package.data or {}).get("images") or [])} if package else {}
    job = services.jobs.latest_for("daily", {"date": target.isoformat()})
    return render_template("estudio/package.html", package=package, blocks=blocks, day=target, sources=sources,
                           prev_day=target - timedelta(days=1), next_day=target + timedelta(days=1),
                           job=_job_json(job) if job else None)


def _job_json(job: Any) -> dict[str, Any]:
    start = job.started_at or job.created_at
    end = job.finished_at or utcnow()
    return {
        "id": job.id, "kind": job.kind, "status": job.status, "message": job.message,
        "progress": job.progress or [],
        "elapsed": int((end - start).total_seconds()) if start else 0,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
    }


@bp.post("/run")
def run() -> Any:
    services = get_services()
    raw_date = request.form.get("date")
    target = _parse_day(raw_date) if raw_date else services.cfg.today()
    force = request.form.get("force") == "1"
    job_id = services.jobs.submit(
        "daily", lambda: run_daily(services, target, force=force, resend=True),
        {"date": target.isoformat(), "force": force}, dedupe=True,
    )
    return jsonify({"job_id": job_id, "date": target.isoformat()}), 202


@bp.get("/job/<job_id>")
def job_status(job_id: str) -> Any:
    job = get_services().jobs.get(job_id)
    if job is None:
        abort(404)
    return jsonify(_job_json(job))


@bp.post("/p/<day>/corrige")
def correct(day: str) -> Any:
    services = get_services()
    target = _parse_day(day)
    number = request.form.get("number", type=int)
    text = (request.form.get("text") or "").strip()[:500]
    if not number or not text:
        flash("Escribe qué corregir.")
        return redirect(url_for("estudio.package_view", day=day))

    def job() -> str:
        entry = images.regenerate(services, target, number, text)
        return f"imagen {number} corregida" + (f" ({entry['warning']})" if entry.get("warning") else "")

    job_id = services.jobs.submit("corrige", job, {"date": target.isoformat(), "number": number, "text": text},
                                  dedupe=True)
    flash(f"Corrigiendo la imagen {number}; recarga en un minuto (trabajo {job_id[:8]}).")
    return redirect(url_for("estudio.package_view", day=day))


@bp.route("/resultados", methods=["GET", "POST"])
def results() -> Any:
    services = get_services()
    if request.method == "POST":
        target = _parse_day(request.form.get("date"))
        row = services.repo.get_result(target) or ResultRec(date=target)
        for key in ("views", "dms", "appointments"):
            value = (request.form.get(key) or "").strip()
            setattr(row, key, int(value) if value.isdigit() else None)
        row.note = (request.form.get("note") or "").strip()[:2000]
        services.repo.save_result(row)
        flash(f"Resultados del {date_es(target)} guardados.")
        return redirect(url_for("estudio.results"))
    today = services.cfg.today()
    rows = list(reversed(services.repo.results_range(today - timedelta(days=14), today + timedelta(days=1))))
    return render_template("estudio/resultados.html", rows=rows, default_day=today - timedelta(days=1))


@bp.route("/material", methods=["GET", "POST"])
def material() -> Any:
    services = get_services()
    if request.method == "POST":
        upload = request.files.get("file")
        if upload is None or not upload.filename:
            flash("Elige un archivo.")
        else:
            try:
                asset = images.ingest_asset(services, upload.read(images.MAX_MEDIA_BYTES + 1), upload.mimetype,
                                            request.form.get("description", ""), "panel")
                flash(f"Material #{asset.id} guardado.")
            except images.ImageError as exc:
                flash(str(exc))
        return redirect(url_for("estudio.material"))
    return render_template("estudio/material.html", assets=services.repo.list_assets(60))


@bp.route("/ruta", methods=["GET", "POST"])
def route() -> Any:
    services = get_services()
    repo = services.repo
    if request.method == "POST":
        if request.form.get("action") == "reset":
            repo.set_setting(RUTA_SETTING_KEY, None)
            flash("Ruta restaurada al archivo default.")
        else:
            text = (request.form.get("ruta") or "").strip()
            repo.set_setting(RUTA_SETTING_KEY, text or None)
            flash("Ruta del mes guardada.")
        dm_times = (request.form.get("dm_times") or "").strip()
        if dm_times:
            repo.set_setting(DM_TIMES_KEY, dm_times[:60])
        return redirect(url_for("estudio.route"))
    custom = repo.get_setting(RUTA_SETTING_KEY)
    ruta_text = custom or read_file(services.cfg.knowledge_dir, "ruta")
    return render_template(
        "estudio/ruta.html", ruta=ruta_text, is_custom=bool(custom),
        stale_warning=route_warning(ruta_text, services.cfg.today(), "settings" if custom else "default"),
        dm_times=repo.get_setting(DM_TIMES_KEY) or services.cfg.dm_check_times, default_name=FILES["ruta"],
    )


@bp.get("/historial")
def history() -> Any:
    repo = get_services().repo
    packages = repo.recent_packages(30)
    results = {p.date: repo.get_result(p.date) for p in packages}
    return render_template("estudio/historial.html", packages=packages, results=results)


@bp.route("/whatsapp", methods=["GET", "POST"])
def simulator() -> Any:
    """Chat del admin: lo que el Estudio 'manda' y una caja para escribir comandos como si fuera WhatsApp."""
    services = get_services()
    if services.cfg.whatsapp_mode not in CHAT_MODES:
        flash("El chat del admin funciona con WHATSAPP_MODE=simulado o correo.")
        return redirect(url_for("estudio.index"))
    if request.method == "POST":
        text = (request.form.get("text") or "").strip()[:4000]
        if text:
            from valac_estudio.web.webhook import dispatch

            message = {"from": services.cfg.gil_whatsapp, "id": f"sim-{uuid.uuid4().hex}", "type": "text",
                       "text": {"body": text}}
            services.repo.add_outbox("in", message)
            dispatch(services, message, trusted=True)
        return redirect(url_for("estudio.simulator"))
    busy = any(services.repo.active_jobs(kind) for kind in ("comando", "daily", "corrige"))
    return render_template("estudio/whatsapp.html", messages=services.repo.list_outbox(200), busy=busy)


@bp.get("/media/<path:path>")
def media(path: str) -> Any:
    storage = get_services().storage
    if not storage.is_local:
        abort(404)
    try:
        file = storage.local_file(path)
    except Exception:
        abort(404)
    if not file.is_file():
        abort(404)
    return send_file(file)


# Rutas del Catálogo (mismo blueprint, mismo login y CSRF).
from valac_estudio.web import catalog_views  # noqa: E402,F401
