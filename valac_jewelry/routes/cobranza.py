"""
VALAC Cobranza – sirve el SPA (TanStack Start en modo SPA) desde Flask.

Endpoints
---------
GET /admin/cobranza/            → shell del SPA
GET /admin/cobranza/<subpath>   → mismo shell (el ruteo lo resuelve el cliente)
"""

import os
import logging

from flask import Blueprint, current_app, send_file, send_from_directory
from flask_login import login_required

logger = logging.getLogger(__name__)

cobranza_bp = Blueprint("cobranza", __name__, url_prefix="/admin/cobranza")

# TanStack Start en modo SPA emite `_shell.html`; un build estático clásico emite `index.html`.
_SHELL_CANDIDATES = ("_shell.html", "index.html")


def _build_dir() -> str:
    # Fuera de static/ a propósito: ahí Flask lo serviría sin pasar por @login_required.
    return os.path.join(os.path.dirname(current_app.static_folder), "spa", "cobranza")


def _shell_path() -> str | None:
    """Devuelve la ruta al shell del SPA, o None si aún no se ha compilado."""
    base = _build_dir()
    for name in _SHELL_CANDIDATES:
        candidate = os.path.join(base, name)
        if os.path.isfile(candidate):
            return candidate
    return None


@cobranza_bp.route("/assets/<path:filename>")
@login_required
def assets(filename: str):
    """Assets del build; el SPA los pide bajo su propio basepath, no bajo /static.

    Va tras login porque el bundle expone el esquema de las tablas cob_*.
    """
    return send_from_directory(os.path.join(_build_dir(), "assets"), filename)


@cobranza_bp.route("/", defaults={"subpath": ""})
@cobranza_bp.route("/<path:subpath>")
@login_required
def index(subpath: str):
    """Sirve el shell para cualquier ruta del SPA (permite recargar /clientes/123)."""
    shell = _shell_path()
    if shell is None:
        logger.warning("VALAC Cobranza no compilado: falta static/cobranza/%s", _SHELL_CANDIDATES)
        return (
            "VALAC Cobranza no está disponible. "
            "Ejecuta 'npm run build' en valac-cobranza-joyas/ primero."
        ), 404
    return send_file(shell)
