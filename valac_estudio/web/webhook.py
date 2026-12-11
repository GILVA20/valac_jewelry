"""Webhook público de WhatsApp Cloud API: /webhook/whatsapp (sin login; firma HMAC y solo el número de Gil)."""
from __future__ import annotations

import hmac
import json
import logging
from typing import Any

from flask import Blueprint, abort, request

from valac_estudio import commands
from valac_estudio.web import get_services
from valac_estudio.whatsapp import mark_inbound, normalize_number, verify_signature

log = logging.getLogger(__name__)

bp = Blueprint("estudio_webhook", __name__, url_prefix="/webhook/whatsapp")


@bp.get("")
def verify() -> Any:
    cfg = get_services().cfg
    token = request.args.get("hub.verify_token", "")
    if (request.args.get("hub.mode") == "subscribe" and cfg.whatsapp_verify_token
            and hmac.compare_digest(token, cfg.whatsapp_verify_token)):
        return request.args.get("hub.challenge", ""), 200
    abort(403)


@bp.post("")
def receive() -> Any:
    services = get_services()
    raw = request.get_data()
    if not verify_signature(raw, request.headers.get("X-Hub-Signature-256"), services.cfg.whatsapp_app_secret):
        abort(403)
    try:
        payload = json.loads(raw or b"{}")
    except ValueError:
        return "", 200
    for entry in (payload.get("entry") or []) if isinstance(payload, dict) else []:
        for change in entry.get("changes") or []:
            for message in (change.get("value") or {}).get("messages") or []:
                dispatch(services, message)
    return "", 200


def dispatch(services: Any, message: dict[str, Any], *, trusted: bool = False) -> None:
    """trusted=True: viene del simulador del admin (ya autenticado), no se valida el número."""
    cfg = services.cfg
    if not trusted and (not cfg.gil_whatsapp
                        or normalize_number(message.get("from", "")) != normalize_number(cfg.gil_whatsapp)):
        log.info("Mensaje de WhatsApp ignorado: no viene del número de Gil")
        return
    message_id = str(message.get("id") or "")
    if not message_id or not services.repo.claim_message(message_id):
        return
    mark_inbound(services.repo)
    kind = message.get("type")
    if kind == "text":
        text = ((message.get("text") or {}).get("body") or "").strip()
        services.jobs.submit("comando", lambda: commands.handle(services, text), {"message_id": message_id})
    elif kind in {"image", "video", "document"}:
        media = message.get(kind) or {}
        services.jobs.submit(
            "material",
            lambda: commands.handle_media(services, str(media.get("id") or ""), media.get("mime_type", ""),
                                          media.get("caption", "")),
            {"message_id": message_id},
        )
    else:
        services.jobs.submit("comando", lambda: commands.handle(services, ""), {"message_id": message_id})
