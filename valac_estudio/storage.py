from __future__ import annotations

import logging
from pathlib import Path, PurePosixPath
from typing import Any

import requests

from .config import Config

log = logging.getLogger(__name__)


class StorageError(RuntimeError):
    pass


def safe_path(path: str) -> str:
    pure = PurePosixPath(path)
    if not path or "\\" in path or pure.is_absolute() or any(part in {"..", "."} for part in pure.parts):
        raise StorageError(f"Ruta de storage inválida: {path!r}")
    return pure.as_posix()


class Storage:
    """Bucket existente de la tienda bajo `estudio/` (REST + service role); URL pública vía CDN_BASE_URL.

    En ESTUDIO_DEMO=1 o sin Supabase guarda en disco y sirve en /admin/contenido/media/<path>.
    """

    def __init__(self, cfg: Config, http: Any = None) -> None:
        self.cfg = cfg
        self.http = http or requests.Session()

    @property
    def is_local(self) -> bool:
        return self.cfg.demo or not self.cfg.has_supabase

    def upload(self, data: bytes, path: str, content_type: str) -> str:
        key = safe_path(f"{self.cfg.storage_prefix}/{safe_path(path)}")
        if self.is_local:
            target = self.local_file(key)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            return f"{self.cfg.panel_url}/media/{key}"
        response = self.http.post(
            f"{self.cfg.supabase_url}/storage/v1/object/{self.cfg.storage_bucket}/{key}",
            data=data,
            headers={
                "Authorization": f"Bearer {self.cfg.supabase_service_role_key}",
                "apikey": self.cfg.supabase_service_role_key,
                "Content-Type": content_type,
                "x-upsert": "true",
                "Cache-Control": "max-age=31536000",
            },
            timeout=60,
        )
        if response.status_code >= 300:
            raise StorageError(f"Supabase Storage respondió {response.status_code} al subir {key}")
        return self.public_url(key)

    def public_url(self, key: str) -> str:
        # El Worker de CDN_BASE_URL solo sirve la carpeta products/ (responde 400 para estudio/...), así que los
        # archivos del Estudio se sirven con la URL pública de Supabase.
        return f"{self.cfg.supabase_url}/storage/v1/object/public/{self.cfg.storage_bucket}/{key}"

    def fix_url(self, url: str | None) -> str | None:
        return fix_legacy_url(self.cfg, url)

    def local_file(self, path: str) -> Path:
        root = self.cfg.media_dir.resolve()
        target = (root / safe_path(path)).resolve()
        if root not in target.parents:
            raise StorageError(f"Ruta fuera de la carpeta local: {path!r}")
        return target


def fix_legacy_url(cfg: Config, url: str | None) -> str | None:
    """Corrige URLs de paquetes viejos que apuntaban al CDN (CDN_BASE_URL + estudio/...)."""
    cdn = (cfg.cdn_base_url or "").rstrip("/")
    prefix = f"{cdn}/{cfg.storage_prefix}/"
    if url and cdn and cfg.supabase_url and url.startswith(prefix):
        return f"{cfg.supabase_url}/storage/v1/object/public/{cfg.storage_bucket}/{url[len(cdn) + 1:]}"
    return url
