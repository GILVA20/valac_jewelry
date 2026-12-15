from __future__ import annotations

import logging
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import requests

from .catalog import Catalog, StaticCatalog, SupabaseCatalog
from .config import Config, ConfigError
from .jobs import JobRunner
from .knowledge import RUTA_SETTING_KEY, Knowledge, load_knowledge
from .llm import Provider, build_provider
from .repo import MemoryRepo, Repo, SupabaseRepo
from .storage import Storage
from .whatsapp import WhatsApp, build_transport

log = logging.getLogger(__name__)


@dataclass
class Services:
    cfg: Config
    repo: Repo
    llm: Provider
    storage: Storage
    wa: WhatsApp
    jobs: JobRunner
    catalog: Catalog
    http: Any

    def knowledge(self) -> Knowledge:
        return load_knowledge(self.cfg.knowledge_dir, self.repo.get_setting(RUTA_SETTING_KEY))


@lru_cache(maxsize=4)
def _client(url: str, key: str, schema: str) -> Any:
    from supabase import ClientOptions, create_client

    from .supabase_safe import ThreadLocalClient

    return ThreadLocalClient(lambda: create_client(url, key, options=ClientOptions(schema=schema)))


def service_clients(cfg: Config) -> tuple[Any, Any]:
    """(cliente del schema `estudio`, cliente de `public` para el catálogo), propios del Estudio.

    `client.schema(x)` de supabase-py cambia el schema del cliente para todas las consultas siguientes; por eso
    no se comparte el cliente cacheado de valac_imports ni se mezclan schemas en un mismo cliente.
    """
    if not cfg.has_supabase:
        raise ConfigError("Faltan SUPABASE_URL o SUPABASE_SERVICE_ROLE_KEY (o usa ESTUDIO_DEMO=1)")
    from valac_imports.integrations.supabase_client import configure_transport_logging

    configure_transport_logging()
    url, key = cfg.supabase_url, cfg.supabase_service_role_key
    return _client(url, key, "estudio"), _client(url, key, "public")


def build_services(
    cfg: Config,
    *,
    repo: Repo | None = None,
    llm: Provider | None = None,
    catalog: Catalog | None = None,
    http: Any = None,
    sync_jobs: bool = False,
) -> Services:
    http = http or requests.Session()
    if repo is None or catalog is None:
        if cfg.demo:
            repo = repo or MemoryRepo()
            catalog = catalog or StaticCatalog()
        else:
            data_client, public_client = service_clients(cfg)
            repo = repo or SupabaseRepo(data_client)
            catalog = catalog or SupabaseCatalog(public_client)
    wa = WhatsApp(cfg, http=http, transport=build_transport(cfg, repo, http))
    return Services(
        cfg=cfg,
        repo=repo,
        llm=llm or build_provider(cfg),
        storage=Storage(cfg, http=http),
        wa=wa,
        jobs=JobRunner(repo, notify=wa.notify, sync=sync_jobs),
        catalog=catalog,
        http=http,
    )
