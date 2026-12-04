"""Configuración de valac-imports, leída solo de variables de entorno.

Nunca loguear valores: solo nombres de variables.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent


class MissingConfigError(RuntimeError):
    def __init__(self, names: list[str], purpose: str):
        self.names = names
        super().__init__(
            f"Faltan variables de entorno para {purpose}: {', '.join(names)}. "
            "Agrégalas a .env (ver BLOCKERS.md)."
        )


def _flag(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "si", "sí"}


@dataclass(frozen=True)
class Settings:
    supabase_url: str | None
    supabase_service_role_key: str | None
    gmail_client_id: str | None
    gmail_client_secret: str | None
    gmail_refresh_token: str | None
    fedex_api_key: str | None
    fedex_secret_key: str | None
    fedex_env: str
    ntfy_topic: str | None
    ntfy_server: str
    notify_dry_run: bool
    allow_gmail_drafts: bool
    storage_bucket: str
    customs_port: str | None
    importer_name: str | None
    importer_rfc: str | None
    importer_place: str | None
    simplified_limit_usd: str | None
    fedex_reply_to: str
    timezone: str
    public_url: str | None = None  # p. ej. https://www.valacjoyas.com (botón "Abrir en VALAC" en alertas)
    fedex_tracker: str = "17track"  # 17track = 17TRACK API (sin cuenta FedEx); api = Track API oficial de FedEx
    track17_token: str | None = None
    local_storage_dir: Path = field(default=REPO_ROOT / "tmp_imports")

    def require(self, purpose: str, *attrs: str) -> None:
        missing = [a.upper() for a in attrs if not getattr(self, a)]
        if missing:
            raise MissingConfigError(missing, purpose)


def load_settings(env_file: Path | None = None) -> Settings:
    load_dotenv(env_file or REPO_ROOT / ".env", override=False)
    g = os.environ.get
    return Settings(
        supabase_url=g("SUPABASE_URL"),
        supabase_service_role_key=g("SUPABASE_SERVICE_ROLE_KEY"),
        gmail_client_id=g("GMAIL_CLIENT_ID"),
        gmail_client_secret=g("GMAIL_CLIENT_SECRET"),
        gmail_refresh_token=g("GMAIL_REFRESH_TOKEN"),
        fedex_api_key=g("FEDEX_API_KEY"),
        fedex_secret_key=g("FEDEX_SECRET_KEY"),
        fedex_env=(g("FEDEX_ENV") or "sandbox").lower(),
        ntfy_topic=g("NTFY_TOPIC"),
        ntfy_server=g("NTFY_SERVER") or "https://ntfy.sh",
        notify_dry_run=_flag("NOTIFY_DRY_RUN", True),
        allow_gmail_drafts=_flag("ALLOW_GMAIL_DRAFTS", False),
        storage_bucket=g("IMPORTS_STORAGE_BUCKET") or "imports-docs",
        customs_port=g("IMPORTS_CUSTOMS_PORT") or "Toluca",
        importer_name=g("IMPORTER_NAME"),
        importer_rfc=g("IMPORTER_RFC"),
        importer_place=g("IMPORTER_PLACE"),
        simplified_limit_usd=g("SIMPLIFIED_LIMIT_USD"),
        fedex_reply_to=g("FEDEX_REPLY_TO") or "rosalba.martinez@fedex.com",
        timezone=g("IMPORTS_TZ") or "America/Mexico_City",
        public_url=g("IMPORTS_PUBLIC_URL"),
        fedex_tracker=(g("FEDEX_TRACKER") or "17track").lower(),
        track17_token=g("TRACK17_TOKEN"),
    )


def make_tracker(settings: Settings):
    """Cliente de rastreo según FEDEX_TRACKER. Ambos exponen track(numbers) -> {guía: TrackInfo}."""
    if settings.fedex_tracker == "api":
        from valac_imports.integrations.fedex_client import FedexClient

        return FedexClient.from_settings(settings)
    from valac_imports.integrations.track17 import Track17Client

    return Track17Client.from_settings(settings)
