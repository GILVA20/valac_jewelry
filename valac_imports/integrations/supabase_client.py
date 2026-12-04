"""Cliente Supabase propio con service_role (solo worker y vistas admin protegidas)."""
from __future__ import annotations

import logging
from functools import lru_cache
from typing import TYPE_CHECKING

from valac_imports.config import Settings, load_settings

if TYPE_CHECKING:
    from supabase import Client


@lru_cache(maxsize=1)
def _client(url: str, key: str):
    from supabase import create_client

    return create_client(url, key)


def configure_transport_logging() -> None:
    # HTTP/2 DEBUG dumps include credentials, even when HPACK marks them sensitive.
    for name in ("hpack", "httpcore", "httpx"):
        logging.getLogger(name).setLevel(logging.WARNING)


def service_client(settings: Settings | None = None) -> Client:
    configure_transport_logging()
    settings = settings or load_settings()
    settings.require("Supabase (service_role)", "supabase_url", "supabase_service_role_key")
    return _client(settings.supabase_url, settings.supabase_service_role_key)


def service_repo(settings: Settings | None = None):
    from valac_imports.integrations.repository import SupabaseRepo

    return SupabaseRepo(service_client(settings))
