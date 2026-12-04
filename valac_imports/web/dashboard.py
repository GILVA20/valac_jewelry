"""Dashboard /admin/envios (arquitectura §10, adaptado: Flask-Login en vez de Supabase Auth)."""
from __future__ import annotations

import hmac
import logging
import os
import re
import secrets
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from io import BytesIO

from flask import (
    Blueprint, Response, abort, current_app, flash, redirect, render_template, request, send_file, session, url_for,
)
from flask_login import current_user, login_required

from valac_imports.config import MissingConfigError
from valac_imports.domain import states as S
from valac_imports.domain.models import Event, to_decimal
from valac_imports.domain.rules import (
    REQUIRED_STATIC, REQUIRED_STONE_DOCS, describe, fedex_tracking_url, needs_art54,
)
from valac_imports.documents.intake import STATIC_PATHS, static_ine_path, static_present
from valac_imports.documents.package import PackageError
from valac_imports.jobs.engine import days_in_state
from valac_imports.web.presentation import DOCUMENT_LABELS, dashboard_data, latest_documents

log = logging.getLogger(__name__)

bp = Blueprint("imports_dashboard", __name__, url_prefix="/admin/envios", template_folder="templates",
               static_folder="static")

EXT_KEY = "valac_imports"
ALLOWED_EXT = {".pdf", ".jpg", ".jpeg", ".png"}
MAX_UPLOAD = 15 * 1024 * 1024
UPLOAD_KINDS = {
    "certificate": "Certificado",
    "payment_receipt": "Comprobante de pago",
    "commercial_invoice": "Factura comercial",
    "nivoda_invoice": "Factura Nivoda",
    "proforma": "Proforma",
}
STATIC_KINDS = {"ine": "INE", "csf": "CSF (constancia de situación fiscal)", "firma": "Firma (PNG transparente)"}
MOVING = frozenset({S.SHIPPED, S.IN_TRANSIT, S.DOCS_SENT, S.RELEASED, S.OUT_FOR_DELIVERY})
STATUS_LABELS = {
    S.ORDERED: "Pedido", S.PAID: "Pagado", S.SHIPPED: "Enviado", S.IN_TRANSIT: "En tránsito",
    S.AT_CUSTOMS: "En aduana", S.DOCS_PENDING: "Faltan docs", S.DOCS_SENT: "Docs enviados",
    S.CUSTOMS_HOLD: "Retenido", S.RELEASED: "Liberado", S.OUT_FOR_DELIVERY: "En reparto",
    S.DELIVERED: "Entregado", S.QC_PENDING: "Confirmar QC", S.CANCELLED: "Cancelado",
}
MONTH_RE = re.compile(r"^\d{4}-\d{2}$")


# ------------------------------------------------------------------ runtime / seguridad

def get_runtime():
    rt = current_app.extensions.get(EXT_KEY)
    if rt is None:
        if os.environ.get("IMPORTS_DEMO") == "1":
            from valac_imports.services import build_demo_runtime

            rt = build_demo_runtime()
        else:
            from valac_imports.services import build_runtime

            rt = build_runtime()
        current_app.extensions[EXT_KEY] = rt
    return rt


@bp.before_request
def _admin_only():
    if not current_user.is_authenticated:
        return current_app.login_manager.unauthorized()
    if not getattr(current_user, "is_admin", False):
        abort(403)
    if request.method == "POST":
        sent = request.form.get("csrf_token", "")
        expected = session.get("imports_csrf", "")
        if not expected or not hmac.compare_digest(sent, expected):
            abort(400, "CSRF inválido")
    return None


def _csrf_token() -> str:
    if "imports_csrf" not in session:
        session["imports_csrf"] = secrets.token_urlsafe(32)
    return session["imports_csrf"]


@bp.app_context_processor
def _ctx():
    if request.blueprint != bp.name:
        return {}
    return {"csrf_token": _csrf_token, "status_label": lambda s: STATUS_LABELS.get(s, s),
            "chip": _chip, "days_in_state": days_in_state, "describe": describe}


@bp.errorhandler(MissingConfigError)
def _missing_config(exc: MissingConfigError):
    return render_template("imports/setup.html", missing=exc.names), 503


def _chip(stone: dict) -> str:
    if stone.get("action_required"):
        return "chip-red"
    if stone["status"] == S.DELIVERED:
        return "chip-green"
    if stone["status"] in MOVING:
        return "chip-blue"
    return "chip-gray"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _stone_or_404(rt, stone_id: str) -> dict:
    try:
        uuid.UUID(stone_id)
    except ValueError:
        abort(404)
    stone = rt.repo.get_stone(stone_id)
    if stone is None:
        abort(404)
    return stone


def _manual(rt, stone: dict, event_type: str, data: dict | None = None) -> dict:
    ev = Event(event_type, "manual", f"manual:{uuid.uuid4()}", _now(), data or {})
    return rt.engine.transition(stone, ev)


def _read_upload(field: str = "file") -> tuple[str, bytes]:
    f = request.files.get(field)
    if f is None or not f.filename:
        raise ValueError("selecciona un archivo")
    name = f.filename
    ext = os.path.splitext(name)[1].lower()
    if ext not in ALLOWED_EXT:
        raise ValueError("solo PDF, JPG o PNG")
    data = f.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise ValueError("archivo mayor a 15 MB")
    if not data:
        raise ValueError("archivo vacío")
    return name, data


def _parse_amount(raw: str | None) -> Decimal:
    try:
        value = to_decimal((raw or "").strip())
    except ValueError as exc:
        raise ValueError("monto inválido") from exc
    if value is None or value <= 0:
        raise ValueError("el monto debe ser mayor a 0")
    return value


def _parse_date(raw: str | None, required: bool = True) -> date | None:
    raw = (raw or "").strip()
    if not raw:
        if required:
            raise ValueError("falta la fecha")
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError("fecha inválida") from exc


def tracking_url(tracking: str | None) -> str | None:
    return fedex_tracking_url(tracking)


def cert_url(stone: dict) -> str | None:
    lab, num = stone.get("lab"), stone.get("cert_number")
    if not (lab and num):
        return None
    if lab == "GIA":
        return f"https://www.gia.edu/report-check?reportno={num}"
    if lab == "IGI":
        return f"https://www.igi.org/verify-your-report/?r={num}"
    return None


# ------------------------------------------------------------------ vistas

@bp.get("/")
@login_required
def index() -> Response:
    rt = get_runtime()
    stones = rt.repo.list_stones()
    status = request.args.get("status", "")
    origin = request.args.get("origin", "")
    month = request.args.get("month", "")
    period = request.args.get("period", "30d")
    if month and not MONTH_RE.fullmatch(month):
        abort(400, "Mes inválido")
    histories = {s["id"]: rt.repo.list_events(s["id"]) for s in stones}
    try:
        data = dashboard_data(stones, histories, now=_now(), timezone_name=rt.settings.timezone,
                              period=period, month=month, status=status, origin=origin)
    except ValueError as exc:
        abort(400, str(exc))
    docs = {s["id"]: latest_documents(rt.repo.list_documents(s["id"])) for s in data["stones"]}
    template = "imports/_overview.html" if request.args.get("fragment") == "1" else "imports/index.html"
    response = current_app.make_response(render_template(
        template, **data, documents=docs, document_labels=DOCUMENT_LABELS, states=S.ALL_STATES,
        f_status=status, f_origin=origin, f_month=month, f_period=period,
        demo=rt.demo, tracking_url=tracking_url,
    ))
    response.headers["Cache-Control"] = "private, no-store"
    return response


@bp.get("/<stone_id>")
@login_required
def detail(stone_id: str) -> str:
    rt = get_runtime()
    stone = _stone_or_404(rt, stone_id)
    documents = rt.repo.list_documents(stone_id)
    kinds = {d["kind"] for d in documents}
    statics = static_present(rt.storage)
    if rt.storage.exists(STATIC_PATHS["firma"]):
        statics.add("firma")
    check = rt.builder.check(stone)
    art54_missing = rt.builder.art54.missing_fields(stone) if needs_art54(stone) and rt.builder.art54 else []
    checklist = [(label, kind in kinds) for kind, label in REQUIRED_STONE_DOCS.items()]
    checklist += [(label, kind in statics) for kind, label in REQUIRED_STATIC.items()]
    paid_ok = stone.get("invoice_total") is not None and stone.get("paid_total") == stone.get("invoice_total")
    checklist.append(("Pagos = total de factura", paid_ok))
    if needs_art54(stone):
        checklist.append(("Carta Art. 54 (datos completos)", not art54_missing))
    events = list(reversed(rt.repo.list_events(stone_id)))
    allocations = rt.repo.list_allocations(stone_id)
    return render_template(
        "imports/detail.html", stone=stone, documents=documents, checklist=checklist, check=check,
        art54_missing=art54_missing, events=events, allocations=allocations, paid_ok=paid_ok,
        upload_kinds=UPLOAD_KINDS, needs_art54=needs_art54(stone), demo=rt.demo,
        static_kinds=STATIC_KINDS, static_present=statics, document_labels=DOCUMENT_LABELS,
        tracking_url=tracking_url(stone.get("tracking_number")), cert_url=cert_url(stone),
        gmail_url=(f"https://mail.google.com/mail/u/0/#all/{stone['fedex_thread_id']}"
                   if stone.get("fedex_thread_id") else None),
    )


@bp.post("/<stone_id>/upload")
@login_required
def upload(stone_id: str):
    rt = get_runtime()
    stone = _stone_or_404(rt, stone_id)
    kind = request.form.get("kind", "")
    try:
        if kind not in UPLOAD_KINDS:
            raise ValueError("tipo de documento inválido")
        name, data = _read_upload()
        amount = _parse_amount(request.form.get("amount")) if kind == "payment_receipt" else None
        paid_at = _parse_date(request.form.get("paid_at")) if kind == "payment_receipt" else None
        note = (request.form.get("note") or "").strip()[:200] or None
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(url_for(".detail", stone_id=stone_id))
    doc, created = rt.docs.store(stone, kind, name, data, "upload")
    if kind == "payment_receipt":
        paid_dt = datetime(paid_at.year, paid_at.month, paid_at.day, tzinfo=timezone.utc)
        rt.engine.record_payment(stone_id, amount, paid_dt, note=note, receipt_doc=doc["id"])
    flash(f"{UPLOAD_KINDS[kind]} guardado" + ("" if created else " (ya existía)"), "ok")
    return redirect(url_for(".detail", stone_id=stone_id))


@bp.post("/<stone_id>/commercial")
@login_required
def commercial(stone_id: str):
    rt = get_runtime()
    stone = _stone_or_404(rt, stone_id)
    try:
        number = (request.form.get("commercial_invoice") or "").strip().upper()
        if number and not re.fullmatch(r"NL-MX\d{6,}", number):
            raise ValueError("número de factura comercial inválido (NL-MX…)")
        updates = {"invoice_date": _parse_date(request.form.get("invoice_date")),
                   "commercial_value_usd": _parse_amount(request.form.get("commercial_value_usd"))}
        if number:
            updates["commercial_invoice"] = number
        country = (request.form.get("country_origin") or "").strip().upper()
        if country:
            if not re.fullmatch(r"[A-Z]{2}", country):
                raise ValueError("país de origen: usa el código de 2 letras de la factura (ej. IN)")
            updates["country_origin"] = country
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(url_for(".detail", stone_id=stone_id))
    rt.repo.update_stone(stone_id, updates)
    rt.repo.add_event(stone_id, "COMMERCIAL_DATA", stone["status"], None, "manual", f"manual:{uuid.uuid4()}",
                      {k: str(v) for k, v in updates.items()}, _now())
    flash("Datos de factura comercial guardados", "ok")
    return redirect(url_for(".detail", stone_id=stone_id))


@bp.post("/<stone_id>/action")
@login_required
def action(stone_id: str) -> Response:
    rt = get_runtime()
    stone = _stone_or_404(rt, stone_id)
    what = request.form.get("what", "")
    if what == "mark_sent":
        stone = _manual(rt, stone, S.DOCS_SENT_EVT, {"by": "dashboard"})
    elif what == "qc_resolved":
        rt.engine.apply(Event(S.QC_RESOLVED, "manual", f"manual:{uuid.uuid4()}", _now(),
                              {"order": stone["nivoda_order"]}))
    elif what == "rebuild":
        check = rt.builder.check(stone)
        if not check.ok:
            log.warning("Paquete incompleto para %s", stone["nivoda_order"])
            flash(f"No se pudo armar el paquete. {check.reason}", "error")
            return redirect(url_for(".detail", stone_id=stone_id))
        try:
            for ev in rt.builder.retry(stone_id):
                stone = rt.engine.transition(rt.repo.get_stone(stone_id), ev)
        except PackageError:
            log.exception("No se pudo armar el paquete para %s", stone["nivoda_order"])
            flash("No se pudo armar el paquete. Revisa los documentos adjuntos e intenta de nuevo.", "error")
            return redirect(url_for(".detail", stone_id=stone_id))
    elif what == "request_art54":
        rt.repo.update_stone(stone_id, {"art54_requested": True})
    elif what == "refresh_fedex":
        if rt.fedex is None:
            flash("Rastreo FedEx deshabilitado: falta TRACK17_TOKEN (o las llaves si FEDEX_TRACKER=api); ver BLOCKERS.md", "error")
            return redirect(url_for(".detail", stone_id=stone_id))
        if not stone.get("tracking_number"):
            flash("La piedra aún no tiene guía FedEx", "error")
            return redirect(url_for(".detail", stone_id=stone_id))
        from valac_imports.integrations.fedex_client import FedexError
        from valac_imports.jobs.poll_fedex import apply_track_info

        try:
            info = rt.fedex.track([stone["tracking_number"]]).get(stone["tracking_number"])
        except FedexError as exc:
            flash(f"FedEx no respondió: {exc}", "error")
            return redirect(url_for(".detail", stone_id=stone_id))
        if info is not None:
            apply_track_info(rt.engine, stone, info, _now())
    elif what == "clear_request":
        if stone["status"] not in S.ACTION_STATES:
            rt.repo.update_stone(stone_id, {"action_required": False, "action_reason": None})
    else:
        abort(400)
    after = rt.repo.get_stone(stone_id)
    flash(f"Hecho. Estado: {STATUS_LABELS.get(after['status'], after['status'])}", "ok")
    return redirect(url_for(".detail", stone_id=stone_id))


@bp.get("/<stone_id>/doc/<doc_id>")
@login_required
def download(stone_id: str, doc_id: str) -> Response:
    rt = get_runtime()
    _stone_or_404(rt, stone_id)
    doc = next((d for d in rt.repo.list_documents(stone_id) if d["id"] == doc_id), None)
    if doc is None:
        abort(404)
    url = rt.storage.signed_url(doc["storage_path"])
    response = redirect(url) if url else send_file(
        BytesIO(rt.storage.get(doc["storage_path"])), download_name=doc["filename"], as_attachment=True,
    )
    response.headers["Cache-Control"] = "private, no-store"
    return response


@bp.get("/library/<kind>")
@login_required
def library_document(kind: str) -> Response:
    if kind not in ("ine", "csf"):
        abort(404)
    rt = get_runtime()
    path = static_ine_path(rt.storage) if kind == "ine" else STATIC_PATHS["csf"]
    if not path or not rt.storage.exists(path):
        abort(404)
    response = send_file(BytesIO(rt.storage.get(path)), download_name=f"{kind}{os.path.splitext(path)[1]}",
                         as_attachment=True, max_age=0)
    response.headers["Cache-Control"] = "private, no-store"
    return response


@bp.route("/config", methods=["GET", "POST"])
@login_required
def config() -> str | Response:
    rt = get_runtime()
    if request.method == "POST":
        kind = request.form.get("kind", "")
        try:
            if kind not in STATIC_KINDS:
                raise ValueError("tipo inválido")
            name, data = _read_upload()
            if kind == "firma" and not name.lower().endswith(".png"):
                raise ValueError("la firma debe ser PNG con fondo transparente")
            if kind == "csf" and not name.lower().endswith(".pdf"):
                raise ValueError("la CSF debe ser PDF")
            rt.docs.put_static(kind, name, data)
            flash(f"{STATIC_KINDS[kind]} guardado en el bucket privado", "ok")
        except ValueError as exc:
            flash(str(exc), "error")
        return redirect(url_for(".config"))
    present = static_present(rt.storage)
    if rt.storage.exists(STATIC_PATHS["firma"]):
        present.add("firma")
    processed_errors = rt.repo.list_processed("error")[:20]
    return render_template("imports/config.html", static_kinds=STATIC_KINDS, present=present,
                           processed_errors=processed_errors, settings=rt.settings, demo=rt.demo,
                           gmail=rt.gmail is not None, fedex=rt.fedex is not None)
