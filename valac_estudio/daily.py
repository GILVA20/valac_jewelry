from __future__ import annotations

import logging
from datetime import date
from typing import Any

from . import images, pipeline, progress, whatsapp

log = logging.getLogger(__name__)


def run_daily(services: Any, day: date, *, force: bool = False, deliver: bool = True, resend: bool = False) -> str:
    """Pipeline completo e idempotente: curaduría → imágenes → entrega por WhatsApp.

    resend=True (comandos de Gil) vuelve a mandar un paquete ya entregado; el cron no lo duplica.
    """
    existing = services.repo.get_package(day)
    already = existing is not None and existing.status != "error" and not force
    delivered = already and existing.status == "delivered"
    pipeline.generate(services, day, force=force)
    images.render_package(services, day)
    package = services.repo.get_package(day)
    if not deliver:
        return f"Paquete {day.isoformat()} listo ({package.score}/100), sin enviar"
    if delivered and not resend:
        return f"El paquete {day.isoformat()} ya se había entregado; usa VER para reenviarlo o --force para rehacerlo"
    channel = {"correo": "por correo", "simulado": "al Chat del panel", "dry_run": "a la consola"}.get(
        services.cfg.whatsapp_mode, "por WhatsApp")
    progress.step("envio", f"Enviando el paquete {channel}")
    mode = whatsapp.deliver(services, package)
    progress.done("envio", "enviado" if mode == "sent" else "plantilla enviada; responde VER en WhatsApp")
    prefix = "Paquete existente" if already else "Paquete nuevo"
    sent = "enviado" if mode == "sent" else "plantilla enviada, falta que Gil responda VER"
    return f"{prefix} {day.isoformat()} ({package.score}/100): {sent}"
