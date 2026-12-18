"""
VALAC Cobranza – API server-side para el SPA.

Endpoints
---------
POST /api/cobranza/recibo    → envía por email el recibo de un abono
GET  /api/cobranza/productos → busca piezas del catálogo para ligarlas a una venta
POST /api/cobranza/vincular  → liga/desliga una partida a una pieza (mueve inventario)
POST /api/cobranza/ventas    → crea una venta con piezas del catálogo (mueve inventario)

Las dos últimas usan la llave de servicio: la BD solo deja mover inventario a service_role.
"""

import logging
import re
import smtplib
from decimal import Decimal, InvalidOperation
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from flask import Blueprint, current_app, jsonify, render_template, request, url_for
from flask_login import current_user, login_required
from postgrest.exceptions import APIError

from ..services.cdn import public_image_url
from ..services.supabase_admin import get_service_supabase

logger = logging.getLogger(__name__)

cobranza_api_bp = Blueprint("cobranza_api", __name__, url_prefix="/api/cobranza")


def _money(value) -> Decimal:
    try:
        return Decimal(str(value if value is not None else 0))
    except (InvalidOperation, ValueError):
        return Decimal("0")


def _send_email(recipient: str, subject: str, html: str) -> None:
    sender = current_app.config.get("MAIL_SENDER")
    password = current_app.config.get("MAIL_PASSWORD")

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = recipient
    msg.attach(MIMEText(html, "html"))

    with smtplib.SMTP(current_app.config["MAIL_SERVER"], current_app.config["MAIL_PORT"]) as server:
        server.starttls()
        if password:
            server.login(sender, password)
        server.sendmail(sender, [recipient], msg.as_string())


@cobranza_api_bp.route("/recibo", methods=["POST"])
@login_required
def enviar_recibo():
    # Sin force=True: un POST cross-origin no puede fijar Content-Type JSON, lo que frena CSRF.
    payload = request.get_json(silent=True) or {}
    try:
        movimiento_id = int(payload.get("movimiento_id"))
    except (TypeError, ValueError):
        return jsonify({"error": "movimiento_id inválido"}), 400

    sb = current_app.supabase
    try:
        ticket_res = (
            sb.table("v_cob_ticket_abono")
            .select("*")
            .eq("movimiento_id", movimiento_id)
            .single()
            .execute()
        )
        ticket = ticket_res.data
    except Exception:
        logger.exception("No se pudo leer el ticket del movimiento %s", movimiento_id)
        return jsonify({"error": "No se pudo leer el recibo"}), 502

    if not ticket:
        return jsonify({"error": "Recibo no encontrado"}), 404

    try:
        cliente_res = (
            sb.table("cob_clientes")
            .select("email, nombre")
            .eq("id", ticket.get("cliente_id"))
            .single()
            .execute()
        )
        cliente = cliente_res.data or {}
    except Exception:
        logger.exception("No se pudo leer el cliente del movimiento %s", movimiento_id)
        return jsonify({"error": "No se pudo leer el cliente"}), 502

    recipient = (cliente.get("email") or "").strip()
    if not recipient:
        return jsonify({"error": "El cliente no tiene email registrado"}), 422

    html = render_template(
        "email/cobranza_recibo_email.html",
        ticket=ticket,
        monto=_money(ticket.get("monto")),
        saldo_antes=_money(ticket.get("saldo_antes")),
        saldo_despues=_money(ticket.get("saldo_despues")),
    )

    try:
        _send_email(
            recipient,
            f"Recibo de pago {ticket.get('folio', '')} — VALAC Joyas".strip(),
            html,
        )
    except Exception:
        logger.exception("Fallo al enviar el recibo del movimiento %s", movimiento_id)
        return jsonify({"error": "No se pudo enviar el correo"}), 502

    logger.info("Recibo del movimiento %s enviado", movimiento_id)
    return jsonify({"enviado_a": recipient}), 200


# ---------------------------------------------------------------------------
# Catálogo: buscar piezas para ligarlas a una venta
# ---------------------------------------------------------------------------

_PRODUCT_FIELDS = (
    "id, nombre, precio, descuento_pct, precio_descuento, tipo_producto, tipo_oro, "
    "imagen, stock_total, activo, estado_inventario, specs_piedra, product_images(imagen, orden)"
)
_SEARCH_COLUMNS = ("nombre", "external_id", "tipo_producto", "tipo_oro")
_ESTADOS = {"disponible", "vendido", "todos"}
_DEFAULT_LIMIT = 20
_MAX_LIMIT = 30
_ID_RE = re.compile(r"#?(\d{1,9})")
# Whitelist: letras (con acentos), dígitos, espacios y guion. `_` sale aparte porque es comodín de LIKE.
_UNSAFE_SEARCH_RE = re.compile(r"[^\w\s-]|_")


def _bounded_int(raw: str | None, default: int, low: int, high: int) -> int:
    try:
        value = int(raw) if raw is not None else default
    except (TypeError, ValueError):
        return default
    return value if low <= value <= high else default


def _parse_ids(raw: str | None) -> list[int]:
    if not raw:
        return []
    ids: list[int] = []
    for part in raw.split(","):
        part = part.strip()
        if part.isdigit() and len(part) <= 9:
            ids.append(int(part))
    return ids[:_MAX_LIMIT]


def _safe_search(term: str) -> str:
    return re.sub(r"\s+", " ", _UNSAFE_SEARCH_RE.sub("", term)).strip()


def _money_str(value) -> str:
    return str(_money(value).quantize(Decimal("0.01")))


def _precio_venta(row: dict) -> Decimal:
    # Misma regla que el carrito (routes/cart.py): precio_descuento solo si hay descuento_pct.
    precio_descuento = _money(row.get("precio_descuento"))
    if (row.get("descuento_pct") or 0) and precio_descuento > 0:
        return precio_descuento
    return _money(row.get("precio"))


def _es_disponible(row: dict) -> bool:
    return (row.get("stock_total") or 0) > 0 and (row.get("estado_inventario") or "disponible") == "disponible"


def _imagen(row: dict) -> str | None:
    if row.get("imagen"):
        return public_image_url(row["imagen"])
    galeria = sorted(row.get("product_images") or [], key=lambda img: img.get("orden") or 0)
    return public_image_url(galeria[0].get("imagen")) if galeria else None


def _serialize_producto(row: dict) -> dict:
    return {
        "id": row["id"],
        "nombre": row.get("nombre") or "",
        "precio_lista": _money_str(row.get("precio")),
        "precio_venta": _money_str(_precio_venta(row)),
        "tipo_producto": row.get("tipo_producto"),
        "tipo_oro": row.get("tipo_oro"),
        "stock_total": int(row.get("stock_total") or 0),
        "estado_inventario": row.get("estado_inventario") or "disponible",
        "activo": bool(row.get("activo", True)),
        "disponible": _es_disponible(row),
        "imagen_url": _imagen(row),
        "url_tienda": url_for("products.product_detail", product_id=row["id"]),
        "specs_piedra": row.get("specs_piedra") if isinstance(row.get("specs_piedra"), dict) else None,
    }


def _query_productos(sb, *, ids: list[int] | None = None, producto_id: int | None = None,
                     texto: str = "", tipo: str = "", estado: str = "todos", limit: int = _DEFAULT_LIMIT) -> list[dict]:
    query = sb.table("products").select(_PRODUCT_FIELDS)
    if ids:
        query = query.in_("id", ids)
    elif producto_id is not None:
        query = query.eq("id", producto_id)
    elif texto:
        query = query.or_(",".join(f"{col}.ilike.%{texto}%" for col in _SEARCH_COLUMNS))
    if tipo:
        query = query.eq("tipo_producto", tipo)
    if estado == "disponible":
        query = query.gt("stock_total", 0).eq("estado_inventario", "disponible")
    # "vendido" combina dos condiciones con OR; se filtra en Python para no armar otro .or_().
    fetch_limit = 100 if estado == "vendido" else limit
    rows = query.order("nombre").limit(fetch_limit).execute().data or []
    if estado == "vendido":
        rows = [row for row in rows if not _es_disponible(row)][:limit]
    return rows


@cobranza_api_bp.route("/productos", methods=["GET"])
@login_required
def buscar_productos():
    if not getattr(current_user, "is_admin", False):
        return jsonify({"error": "No autorizado"}), 403

    q = (request.args.get("q") or "").strip()[:60]
    estado = request.args.get("estado", "disponible")
    if estado not in _ESTADOS:
        estado = "disponible"
    tipo = _safe_search((request.args.get("tipo") or "")[:60])
    limit = _bounded_int(request.args.get("limit"), _DEFAULT_LIMIT, 1, _MAX_LIMIT)
    ids = _parse_ids(request.args.get("ids"))

    sb = current_app.supabase
    try:
        if ids:
            rows = _query_productos(sb, ids=ids, limit=_MAX_LIMIT)
        else:
            id_match = _ID_RE.fullmatch(q)
            rows = []
            if id_match:
                # Por id se muestra aunque esté vendida: el SPA la deshabilita con el motivo.
                rows = _query_productos(sb, producto_id=int(id_match.group(1)), limit=1)
            if not q.startswith("#"):
                texto = _safe_search(q)
                vistos = {row["id"] for row in rows}
                rows += [
                    row for row in _query_productos(sb, texto=texto, tipo=tipo, estado=estado, limit=limit)
                    if row["id"] not in vistos
                ]
                rows = rows[:limit]
    except Exception:
        logger.exception("No se pudo buscar en el catálogo")
        return jsonify({"error": "No se pudo consultar el catálogo"}), 502

    return jsonify({"productos": [_serialize_producto(row) for row in rows]}), 200


# ---------------------------------------------------------------------------
# Inventario: vincular partidas y crear ventas con piezas del catálogo
# ---------------------------------------------------------------------------

_VENTA_KEYS = frozenset({
    "cliente_id", "descripcion", "fecha_venta", "subtotal", "descuento_tipo", "descuento_valor",
    "coupon_id", "plan_pago", "financiamiento", "plazo_meses", "notas", "created_by", "items",
    "enganche", "cuotas",
})


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _admin_json() -> tuple[dict | None, tuple | None]:
    """(payload, None) si es admin y mandó un objeto JSON; (None, respuesta_de_error) si no."""
    if not getattr(current_user, "is_admin", False):
        return None, (jsonify({"error": "No autorizado"}), 403)
    # Sin force=True: un POST cross-origin no puede fijar Content-Type JSON, lo que frena CSRF.
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return None, (jsonify({"error": "Se esperaba un objeto JSON"}), 400)
    return payload, None


def _rpc_error(exc: Exception, contexto: str):
    code = getattr(exc, "code", None)
    if isinstance(exc, APIError) and code == "P0001":
        # Mensajes que escribe nuestra propia BD (migración 014), p. ej. "La pieza #144 (...) ya no tiene stock".
        return jsonify({"error": exc.message or "No se pudo completar la operación"}), 409
    if isinstance(exc, APIError) and code == "42501":
        logger.error("%s: la BD rechazó el rol; revisa la llave de servicio", contexto)
        return jsonify({"error": "El servidor no tiene permiso para mover inventario"}), 403
    logger.exception("%s falló", contexto)
    return jsonify({"error": "No se pudo completar la operación"}), 502


@cobranza_api_bp.route("/vincular", methods=["POST"])
@login_required
def vincular_item():
    payload, error = _admin_json()
    if error:
        return error
    item_id = payload.get("item_id")
    producto_id = payload.get("producto_id")
    dar_baja = payload.get("dar_baja", True)
    if not _is_int(item_id) or item_id <= 0:
        return jsonify({"error": "item_id inválido"}), 400
    if producto_id is not None and (not _is_int(producto_id) or producto_id <= 0):
        return jsonify({"error": "producto_id inválido"}), 400
    if not isinstance(dar_baja, bool):
        return jsonify({"error": "dar_baja debe ser true o false"}), 400

    try:
        get_service_supabase().rpc("cob_vincular_item", {
            "p_item_id": item_id, "p_producto_id": producto_id, "p_dar_baja": dar_baja,
        }).execute()
    except Exception as exc:
        return _rpc_error(exc, f"Vincular partida {item_id}")
    logger.info("Partida %s ligada a producto %s (baja=%s)", item_id, producto_id, dar_baja)
    return jsonify({"ok": True}), 200


@cobranza_api_bp.route("/ventas", methods=["POST"])
@login_required
def crear_venta():
    payload, error = _admin_json()
    if error:
        return error
    venta = {key: value for key, value in payload.items() if key in _VENTA_KEYS}
    if not _is_int(venta.get("cliente_id")) or venta["cliente_id"] <= 0:
        return jsonify({"error": "cliente_id inválido"}), 400
    items = venta.get("items", [])
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        return jsonify({"error": "items debe ser una lista de partidas"}), 400
    for item in items:
        producto_id = item.get("producto_id")
        if producto_id is not None and (not _is_int(producto_id) or producto_id <= 0):
            return jsonify({"error": "producto_id inválido en una partida"}), 400

    try:
        res = get_service_supabase().rpc("cob_crear_venta", {"p": venta}).execute()
    except Exception as exc:
        return _rpc_error(exc, f"Crear venta del cliente {venta['cliente_id']}")
    data = res.data[0] if isinstance(res.data, list) and res.data else res.data
    try:
        venta_id = int(data)
    except (TypeError, ValueError):
        logger.error("cob_crear_venta regresó un valor inesperado: %r", type(data).__name__)
        return jsonify({"error": "No se pudo completar la operación"}), 502
    logger.info("Venta %s creada desde Cobranza con piezas del catálogo", venta_id)
    return jsonify({"venta_id": venta_id}), 201