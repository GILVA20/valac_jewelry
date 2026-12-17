"""URLs públicas de imágenes del catálogo (siempre vía CDN_BASE_URL)."""

from __future__ import annotations

import os

from flask import current_app


def _cfg(key: str) -> str | None:
    return current_app.config.get(key) or os.environ.get(key)


def build_cdn_url(storage_key: str) -> str:
    """Construye URL pública via CDN_BASE_URL con fallback a Supabase."""
    cdn = _cfg("CDN_BASE_URL")
    if cdn:
        if storage_key.startswith("products/") and cdn.rstrip("/").endswith("/products"):
            filename = storage_key[len("products/"):]
            return f"{cdn}{filename}" if cdn.endswith("/") else f"{cdn}/{filename}"
        return f"{cdn.rstrip('/')}/{storage_key.lstrip('/')}"
    base = _cfg("SUPABASE_URL")
    return f"{base}/storage/v1/object/public/CatalogoJoyasValacJoyas/{storage_key}"


def public_image_url(imagen: str | None) -> str | None:
    """`products.imagen` puede ser una URL completa o una llave de Storage."""
    if not imagen:
        return None
    if imagen.startswith(("http://", "https://")):
        return imagen
    return build_cdn_url(imagen)
