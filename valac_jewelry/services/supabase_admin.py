"""Cliente Supabase con la llave de servicio (service_role), solo para escrituras del servidor.

La llave pública (SUPABASE_KEY) viaja en el HTML de la tienda, así que las escrituras de
catálogo y de Cobranza no deben depender de ella. Este cliente ignora RLS: úsalo solo
detrás de @login_required + is_admin y nunca lo expongas al navegador.
"""
from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from typing import Any

from flask import current_app
from supabase import create_client

logger = logging.getLogger(__name__)

# En el repo conviven los dos nombres: admin.py usaba SUPABASE_SERVICE_KEY y valac_imports SUPABASE_SERVICE_ROLE_KEY.
SERVICE_KEY_NAMES = ("SUPABASE_SERVICE_KEY", "SUPABASE_SERVICE_ROLE_KEY")
_EXTENSION = "sb_service"


def _lookup(config: Mapping[str, Any], name: str) -> str | None:
    return config.get(name) or os.environ.get(name) or None


def service_key(config: Mapping[str, Any]) -> str | None:
    """Valor de la llave de servicio, o None si no está configurada con ninguno de sus nombres."""
    for name in SERVICE_KEY_NAMES:
        value = _lookup(config, name)
        if value:
            return value
    return None


def warn_if_missing_service_key(app: Any) -> None:
    """Se llama al arrancar: deja un error visible en el log sin tumbar la tienda."""
    if service_key(app.config) is None:
        app.logger.error(
            "Falta la llave de servicio de Supabase (%s). Las escrituras del admin usarán la "
            "llave pública y dejarán de funcionar cuando se aplique migrations/016_catalogo_rls.sql.",
            " o ".join(SERVICE_KEY_NAMES),
        )


def get_service_supabase() -> Any:
    """Cliente cacheado por app. Sin llave de servicio cae en la pública y lo deja en el log."""
    cached = current_app.extensions.get(_EXTENSION)
    if cached is not None:
        return cached

    url = _lookup(current_app.config, "SUPABASE_URL")
    key = service_key(current_app.config)
    if key is None:
        logger.error("Sin llave de servicio de Supabase; usando la llave pública (no recomendado).")
        key = _lookup(current_app.config, "SUPABASE_KEY")
    if not url or not key:
        raise RuntimeError("Config de Supabase incompleta (SUPABASE_URL / llave).")

    client = create_client(url, key)
    current_app.extensions[_EXTENSION] = client
    return client
