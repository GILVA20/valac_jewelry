"""Catálogo de la tienda (solo lectura) como material real para los pilares Pieza y Web/Vitrina.

Los nombres de archivo de las fotos no son descriptivos: lo que el LLM sabe de cada pieza sale de la tabla
`products` y de una descripción por visión que se genera una vez por foto y se guarda en estudio.product_notes.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Protocol

from .llm import sniff_image_mime

log = logging.getLogger(__name__)

MAX_PRODUCTS = 40
NOTES_PER_RUN = 5
MAX_PHOTO_BYTES = 10 * 1024 * 1024


@dataclass(frozen=True)
class Product:
    id: int
    nombre: str
    tipo_producto: str = ""
    tipo_oro: str = ""
    genero: str = ""
    descripcion: str = ""
    stock_total: int | None = None
    destacado: bool = False
    images: tuple[str, ...] = ()

    @property
    def photo(self) -> str | None:
        return self.images[0] if self.images else None

    @property
    def in_vitrina(self) -> bool:
        return (self.stock_total or 0) > 0


class Catalog(Protocol):
    def products(self, limit: int | None = MAX_PRODUCTS, ids: list[int] | None = None) -> list[Product]: ...


def _valid_url(value: Any) -> bool:
    return isinstance(value, str) and value.startswith(("http://", "https://"))


class SupabaseCatalog:
    def __init__(self, client: Any) -> None:
        self.client = client

    def products(self, limit: int | None = MAX_PRODUCTS, ids: list[int] | None = None) -> list[Product]:
        query = (self.client.table("products")
                 .select("id,nombre,descripcion,tipo_producto,genero,tipo_oro,imagen,destacado,stock_total"))
        if ids is not None:
            if not ids:
                return []
            query = query.in_("id", [int(i) for i in ids])
        query = query.order("destacado", desc=True).order("id", desc=True)
        if limit is not None:
            query = query.limit(limit)
        rows = query.execute().data or []
        ids = [r["id"] for r in rows]
        gallery: dict[int, list[str]] = {}
        if ids:
            images = (
                self.client.table("product_images").select("product_id,imagen,orden").in_("product_id", ids)
                .order("orden").execute().data
            ) or []
            for img in images:
                if _valid_url(img.get("imagen")):
                    gallery.setdefault(img["product_id"], []).append(img["imagen"])
        products = []
        for r in rows:
            urls = gallery.get(r["id"]) or ([r["imagen"]] if _valid_url(r.get("imagen")) else [])
            products.append(Product(
                id=r["id"], nombre=(r.get("nombre") or "").strip(), tipo_producto=r.get("tipo_producto") or "",
                tipo_oro=r.get("tipo_oro") or "", genero=r.get("genero") or "",
                descripcion=(r.get("descripcion") or "").strip(), stock_total=r.get("stock_total"),
                destacado=bool(r.get("destacado")), images=tuple(dict.fromkeys(urls)),
            ))
        return products


class StaticCatalog:
    def __init__(self, products: list[Product] | None = None) -> None:
        self._products = products or []

    def products(self, limit: int | None = MAX_PRODUCTS, ids: list[int] | None = None) -> list[Product]:
        items = [p for p in self._products if ids is None or p.id in ids]
        return items[:limit] if limit is not None else items


def ensure_notes(services: Any, products: list[Product], limit: int = NOTES_PER_RUN) -> None:
    """Describe con visión hasta `limit` fotos sin descripción; el resto queda para los próximos días."""
    pending = [p for p in products if p.photo and services.repo.get_product_note(p.id, p.photo) is None][:limit]
    for product in pending:
        try:
            response = services.http.get(product.photo, timeout=20)
            if response.status_code >= 300 or len(response.content) > MAX_PHOTO_BYTES:
                continue
            mime = sniff_image_mime(response.content)
            if not mime.startswith("image/"):
                continue
            description = services.llm.describe_media(response.content, mime)
            if description:
                services.repo.set_product_note(product.id, product.photo, description[:1000])
        except Exception:
            log.exception("No pude describir la foto del producto %s", product.id)


def catalog_context(services: Any, products: list[Product]) -> list[dict[str, Any]]:
    return [
        {
            "product_id": p.id,
            "nombre": p.nombre,
            "tipo": p.tipo_producto,
            "oro": p.tipo_oro,
            "genero": p.genero,
            "en_vitrina": p.in_vitrina,
            "descripcion": p.descripcion[:200],
            "foto": (services.repo.get_product_note(p.id, p.photo) or "sin descripción todavía") if p.photo else None,
        }
        for p in products
        if p.nombre
    ]
