"""Blueprints del Estudio: panel `/admin/contenido` (login del admin) y webhook público de WhatsApp."""
from __future__ import annotations

from typing import Any

from flask import current_app

EXT_KEY = "valac_estudio"


def get_services() -> Any:
    services = current_app.extensions.get(EXT_KEY)
    if services is None:
        from valac_estudio.config import Config
        from valac_estudio.services import build_services

        services = build_services(Config.from_env())
        current_app.extensions[EXT_KEY] = services
    return services
