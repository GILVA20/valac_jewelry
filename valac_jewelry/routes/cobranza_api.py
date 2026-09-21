"""
VALAC Cobranza – API server-side para el SPA.

Endpoints
---------
POST /api/cobranza/recibo → envía por email el recibo de un abono
"""

import logging
import smtplib
from decimal import Decimal, InvalidOperation
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from flask import Blueprint, current_app, jsonify, render_template, request
from flask_login import login_required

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
