"""Configuración del Estudio. Reutiliza las variables que la tienda ya tiene; lo propio lleva prefijo ESTUDIO_."""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Mapping
from zoneinfo import ZoneInfo

PACKAGE_DIR = Path(__file__).resolve().parent
ROOT = PACKAGE_DIR.parent


class ConfigError(RuntimeError):
    pass


def _flag(value: str | None, default: bool = False) -> bool:
    if value is None or not value.strip():
        return default
    return value.strip().lower() in {"1", "true", "yes", "si", "sí", "on"}


WHATSAPP_MODES = ("cloud", "simulado", "correo", "dry_run")


def _whatsapp_mode(mode: str, dry_run_flag: str | None) -> str:
    """cloud = Cloud API; simulado = chat en el admin; correo = autocorreo + links wa.me; dry_run = consola."""
    mode = (mode or "").strip().lower()
    if not mode:
        return "dry_run" if _flag(dry_run_flag) else "cloud"
    if mode not in WHATSAPP_MODES:
        raise ConfigError(f"WHATSAPP_MODE inválido: {mode} (usa {', '.join(WHATSAPP_MODES)})")
    return mode


@dataclass(frozen=True)
class Config:
    supabase_url: str
    supabase_service_role_key: str
    storage_bucket: str
    storage_prefix: str
    cdn_base_url: str
    llm_provider: str
    gemini_api_key: str
    anthropic_api_key: str
    claude_model: str
    text_model: str
    vision_model: str
    image_model: str
    whatsapp_token: str
    whatsapp_phone_number_id: str
    whatsapp_app_secret: str
    whatsapp_verify_token: str
    whatsapp_template_name: str
    whatsapp_template_lang: str
    gil_whatsapp: str
    graph_version: str
    whatsapp_mode: str
    mail_server: str
    mail_port: int
    mail_use_tls: bool
    mail_sender: str
    mail_password: str
    email_to: str
    base_url: str
    publish_time_default: str
    dm_check_times: str
    tz_name: str
    knowledge_dir: Path
    media_dir: Path
    demo: bool

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Config":
        e = os.environ if env is None else env

        def get(key: str, default: str = "") -> str:
            return (e.get(key) or default).strip()

        return cls(
            supabase_url=get("SUPABASE_URL").rstrip("/"),
            supabase_service_role_key=get("SUPABASE_SERVICE_ROLE_KEY"),
            storage_bucket=get("ESTUDIO_STORAGE_BUCKET", "CatalogoJoyasValacJoyas"),
            storage_prefix=get("ESTUDIO_STORAGE_PREFIX", "estudio").strip("/"),
            cdn_base_url=get("CDN_BASE_URL"),
            llm_provider=get("ESTUDIO_LLM_PROVIDER", "claude").lower(),
            gemini_api_key=get("GOOGLE_GENAI_API_KEY") or get("GEMINI_API_KEY"),
            anthropic_api_key=get("ANTHROPIC_API_KEY"),
            claude_model=get("ESTUDIO_CLAUDE_MODEL", "claude-opus-5-5"),
            # Revisado 10 dic 2026: la familia 2.5 se retiró (Google la redirige a 3.8 Flash / 3.5 Flash-Lite).
            text_model=get("ESTUDIO_TEXT_MODEL", "gemini-4-neon"),
            vision_model=get("ESTUDIO_VISION_MODEL", "gemini-4-hydrogen"),
            image_model=get("ESTUDIO_IMAGE_MODEL", "gemini-nano-banana-3"),
            whatsapp_token=get("WHATSAPP_TOKEN"),
            whatsapp_phone_number_id=get("WHATSAPP_PHONE_NUMBER_ID"),
            whatsapp_app_secret=get("WHATSAPP_APP_SECRET"),
            whatsapp_verify_token=get("WHATSAPP_VERIFY_TOKEN"),
            whatsapp_template_name=get("WHATSAPP_TEMPLATE_NAME", "valac_paquete_listo"),
            whatsapp_template_lang=get("WHATSAPP_TEMPLATE_LANG", "es_MX"),
            gil_whatsapp=get("GIL_WHATSAPP"),
            graph_version=get("GRAPH_VERSION", "v21.0"),
            whatsapp_mode=_whatsapp_mode(get("WHATSAPP_MODE"), e.get("WHATSAPP_DRY_RUN")),
            mail_server=get("MAIL_SERVER"),
            mail_port=int(get("MAIL_PORT", "587") or 587),
            mail_use_tls=get("MAIL_USE_TLS", "True").lower() in {"true", "1", "yes"},
            mail_sender=get("MAIL_SENDER"),
            mail_password=get("MAIL_PASSWORD"),
            email_to=get("ESTUDIO_EMAIL_TO") or get("MAIL_SENDER"),
            base_url=get("ESTUDIO_BASE_URL", "https://www.valacjoyas.com").rstrip("/"),
            publish_time_default=get("ESTUDIO_PUBLISH_TIME", "20:30"),
            dm_check_times=get("ESTUDIO_DM_CHECK_TIMES", "13:00 y 21:00"),
            tz_name=get("TZ_NAME", "America/Mexico_City"),
            knowledge_dir=Path(get("ESTUDIO_KNOWLEDGE_DIR", str(PACKAGE_DIR / "knowledge"))),
            media_dir=Path(get("ESTUDIO_MEDIA_DIR", str(ROOT / "instance" / "estudio_media"))),
            demo=_flag(e.get("ESTUDIO_DEMO")),
        )

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.tz_name)

    def now(self) -> datetime:
        return datetime.now(self.tz)

    def today(self) -> date:
        return self.now().date()

    @property
    def has_supabase(self) -> bool:
        return bool(self.supabase_url and self.supabase_service_role_key)

    @property
    def panel_url(self) -> str:
        return f"{self.base_url}/admin/contenido"

    @property
    def whatsapp_dry_run(self) -> bool:
        """True si no se manda nada a Meta (simulado o dry_run)."""
        return self.whatsapp_mode != "cloud"

    def missing_for_production(self) -> list[str]:
        """Variables obligatorias que faltan para operar en real (sin demo, fake ni dry-run)."""
        missing: list[str] = []
        if not self.demo and not self.has_supabase:
            missing += [n for n, v in (("SUPABASE_URL", self.supabase_url),
                                       ("SUPABASE_SERVICE_ROLE_KEY", self.supabase_service_role_key)) if not v]
        if self.llm_provider in ("gemini", "claude") and not self.gemini_api_key:
            missing.append("GOOGLE_GENAI_API_KEY")  # imágenes y chequeo visual siempre van con Gemini
        if self.llm_provider == "claude" and not self.anthropic_api_key:
            missing.append("ANTHROPIC_API_KEY")
        if self.whatsapp_mode == "cloud":
            missing += [name for name, value in (
                ("WHATSAPP_TOKEN", self.whatsapp_token),
                ("WHATSAPP_PHONE_NUMBER_ID", self.whatsapp_phone_number_id),
                ("WHATSAPP_APP_SECRET", self.whatsapp_app_secret),
                ("WHATSAPP_VERIFY_TOKEN", self.whatsapp_verify_token),
                ("GIL_WHATSAPP", self.gil_whatsapp),
            ) if not value]
        if self.whatsapp_mode == "correo":
            missing += [name for name, value in (
                ("MAIL_SERVER", self.mail_server), ("MAIL_SENDER", self.mail_sender), ("ESTUDIO_EMAIL_TO", self.email_to),
            ) if not value]
        return missing
