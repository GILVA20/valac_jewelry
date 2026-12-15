"""Catálogo de la tienda dentro del panel: ver, filtrar y descargar fotos de productos (solo lectura).

Las descargas pasan por el servidor para poder ponerles un nombre útil (los archivos originales se llaman
IMG_8801.webp) y solo se permiten fotos que pertenecen al producto pedido: nunca una URL arbitraria.
"""
from __future__ import annotations

import io
import re
import unicodedata
import zipfile
from typing import Any
from urllib.parse import urlparse

from flask import (
    Response,
    abort,
    flash,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)

from valac_estudio.llm import sniff_image_mime
from valac_estudio.pipeline import preferred_products, set_preferred_products
from valac_estudio.web import get_services
from valac_estudio.web.dashboard import bp

MAX_PRODUCTS_PAGE = 500
MAX_PHOTO_BYTES = 20 * 1024 * 1024
EXT = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}


def slug(text: str) -> str:
    folded = unicodedata.normalize("NFD", text or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", folded.lower()).strip("-") or "pieza"


def _product(product_id: int) -> Any:
    found = get_services().catalog.products(limit=None, ids=[product_id])
    if not found:
        abort(404)
    return found[0]


def _download(url: str) -> tuple[bytes, str]:
    response = get_services().http.get(url, timeout=30)
    if response.status_code >= 300 or not response.content:
        abort(502, "La foto no está disponible en el CDN")
    if len(response.content) > MAX_PHOTO_BYTES:
        abort(502, "La foto es demasiado grande")
    mime = sniff_image_mime(response.content)
    return response.content, mime


def _supabase_table_url() -> str | None:
    host = urlparse(get_services().cfg.supabase_url or "").hostname or ""
    ref = host.split(".")[0] if host.endswith(".supabase.co") else ""
    return f"https://supabase.com/dashboard/project/{ref}/editor" if ref else None


@bp.get("/catalogo")
def catalog() -> Any:
    services = get_services()
    q = (request.args.get("q") or "").strip()
    tipo = (request.args.get("tipo") or "").strip()
    vitrina = request.args.get("vitrina") == "1"
    destacado = request.args.get("destacado") == "1"
    fotos = request.args.getlist("foto")  # el form manda foto=0 (oculto) y foto=1 si la casilla está marcada
    con_foto = not fotos or "1" in fotos
    try:
        all_products = services.catalog.products(limit=MAX_PRODUCTS_PAGE)
    except Exception:
        flash("No pude leer el catálogo de la tienda. Intenta de nuevo en un momento.")
        all_products = []
    tipos = sorted({p.tipo_producto for p in all_products if p.tipo_producto})
    needle = slug(q).replace("-", " ") if q else ""
    products = [
        p for p in all_products
        if (not needle or needle in slug(p.nombre).replace("-", " ") or needle in slug(p.descripcion).replace("-", " "))
        and (not tipo or p.tipo_producto == tipo)
        and (not vitrina or p.in_vitrina)
        and (not destacado or p.destacado)
        and (not con_foto or p.images)
    ]
    notes = services.repo.product_notes_for([p.id for p in products]) if products else {}
    return render_template(
        "estudio/catalogo.html", products=products, total=len(all_products), tipos=tipos, notes=notes,
        preferred=set(preferred_products(services.repo)), supabase_url=_supabase_table_url(),
        filters={"q": q, "tipo": tipo, "vitrina": vitrina, "destacado": destacado, "foto": con_foto},
    )


@bp.get("/catalogo/<int:product_id>/foto/<int:index>")
def catalog_photo(product_id: int, index: int) -> Any:
    product = _product(product_id)
    if index >= len(product.images):  # <int:> no acepta negativos
        abort(404)
    data, mime = _download(product.images[index])
    name = f"{slug(product.nombre)}-{index + 1}.{EXT.get(mime, 'jpg')}"
    return send_file(io.BytesIO(data), mimetype=mime, as_attachment=True, download_name=name)


@bp.get("/catalogo/<int:product_id>/zip")
def catalog_zip(product_id: int) -> Any:
    product = _product(product_id)
    if not product.images:
        abort(404)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as archive:  # las fotos ya vienen comprimidas
        for i, url in enumerate(product.images, start=1):
            data, mime = _download(url)
            archive.writestr(f"{slug(product.nombre)}-{i}.{EXT.get(mime, 'jpg')}", data)
    buffer.seek(0)
    return send_file(buffer, mimetype="application/zip", as_attachment=True,
                     download_name=f"{slug(product.nombre)}-fotos.zip")


@bp.post("/catalogo/<int:product_id>/preferir")
def catalog_prefer(product_id: int) -> Response:
    services = get_services()
    product = _product(product_id)
    ids = preferred_products(services.repo)
    if product_id in ids:
        ids.remove(product_id)
        flash(f"{product.nombre} ya no está marcada para el próximo paquete.")
    else:
        ids.append(product_id)
        flash(f"{product.nombre} se tomará en cuenta en el próximo paquete.")
    set_preferred_products(services.repo, ids)
    next_url = request.form.get("next") or ""
    # Empieza con /admin/contenido/ → siempre es una ruta de este sitio, nunca //otro-dominio.
    return redirect(next_url if next_url.startswith("/admin/contenido/") else url_for("estudio.catalog"))
