from __future__ import annotations

import pytest

from valac_estudio.catalog import (
    MAX_PHOTO_BYTES,
    Product,
    SupabaseCatalog,
    catalog_context,
    ensure_notes,
)
from valac_estudio.llm import FakeProvider, _png
from valac_estudio.repo import MemoryRepo

from .fakes import FakeHTTP, FakeSupabase

pytestmark = pytest.mark.contract

PNG = _png(4, 4, (1, 2, 3))


def _seeded() -> FakeSupabase:
    db = FakeSupabase()
    db.seed("products", [
        {"id": 1, "nombre": "Arracadas Luna", "descripcion": "", "tipo_producto": "arracadas", "genero": "mujer",
         "tipo_oro": "14k", "imagen": "https://cdn/1.webp", "destacado": False, "stock_total": 0},
        {"id": 7, "nombre": "  Solitario Aurea ", "descripcion": "Solitario clásico", "tipo_producto": "anillo",
         "genero": "mujer", "tipo_oro": "18k amarillo", "imagen": "https://cdn/7-main.webp", "destacado": True,
         "stock_total": 1},
        {"id": 9, "nombre": "Cadena Torsal", "descripcion": None, "tipo_producto": "cadena", "genero": None,
         "tipo_oro": None, "imagen": "undefined", "destacado": True, "stock_total": None},
    ])
    db.seed("product_images", [
        {"product_id": 7, "imagen": "https://cdn/IMG_8812.webp", "orden": 2},
        {"product_id": 7, "imagen": "https://cdn/IMG_8801.webp", "orden": 1},
        {"product_id": 7, "imagen": "undefined", "orden": 0},
        {"product_id": 9, "imagen": "https://cdn/IMG_0001.webp", "orden": 1},
    ])
    return db


def test_supabase_catalog_orders_and_prefers_gallery():
    products = SupabaseCatalog(_seeded()).products()
    assert [p.id for p in products] == [9, 7, 1]  # destacados primero, luego id desc
    aurea = next(p for p in products if p.id == 7)
    assert aurea.nombre == "Solitario Aurea" and aurea.in_vitrina
    assert aurea.images == ("https://cdn/IMG_8801.webp", "https://cdn/IMG_8812.webp")  # por orden, sin 'undefined'
    torsal = next(p for p in products if p.id == 9)
    assert torsal.photo == "https://cdn/IMG_0001.webp" and not torsal.in_vitrina
    luna = next(p for p in products if p.id == 1)
    assert luna.photo == "https://cdn/1.webp"  # sin galería usa products.imagen


def test_catalog_without_products_does_not_query_gallery():
    db = FakeSupabase()
    assert SupabaseCatalog(db).products() == []
    assert ("public.product_images", "select") not in db.calls


class _Services:
    def __init__(self, http):
        self.repo = MemoryRepo()
        self.llm = FakeProvider()
        self.http = http


def _product(i: int, url: str | None) -> Product:
    return Product(id=i, nombre=f"Pieza {i}", images=(url,) if url else ())


def test_ensure_notes_caches_and_limits_per_run():
    http = FakeHTTP()
    products = [_product(i, f"https://cdn/{i}.webp") for i in range(1, 8)]
    for p in products:
        http.photos[p.photo] = (200, PNG)
    svc = _Services(http)
    ensure_notes(svc, products)
    assert len(svc.repo.notes) == 5  # tope diario
    ensure_notes(svc, products)
    assert len(svc.repo.notes) == 7
    describes = [c for c in svc.llm.calls if c[0] == "describe"]
    ensure_notes(svc, products)
    assert len([c for c in svc.llm.calls if c[0] == "describe"]) == len(describes) == 7  # ya no gasta


def test_ensure_notes_skips_bad_photos_without_failing():
    http = FakeHTTP()
    http.photos["https://cdn/404.webp"] = (404, b"")
    http.photos["https://cdn/huge.webp"] = (200, b"\x89PNG" + b"0" * MAX_PHOTO_BYTES)
    http.photos["https://cdn/html.webp"] = (200, b"<html>")
    products = [_product(1, "https://cdn/404.webp"), _product(2, "https://cdn/huge.webp"),
                _product(3, "https://cdn/html.webp"), _product(4, None)]
    svc = _Services(http)
    ensure_notes(svc, products)
    assert svc.repo.notes == {}

    class Broken(FakeProvider):
        def describe_media(self, data, mime):
            raise RuntimeError("visión caída")

    http.photos["https://cdn/ok.webp"] = (200, PNG)
    svc.llm = Broken()
    ensure_notes(svc, [_product(5, "https://cdn/ok.webp")])  # se loguea, no truena
    assert svc.repo.notes == {}


def test_catalog_context_exposes_only_what_the_llm_needs():
    svc = _Services(FakeHTTP())
    aurea = Product(id=7, nombre="Solitario Aurea", tipo_producto="anillo", tipo_oro="18k", stock_total=2,
                    descripcion="x" * 500, images=("https://cdn/a.webp",))
    svc.repo.set_product_note(7, "https://cdn/a.webp", "mano izquierda")
    ctx = catalog_context(svc, [aurea, _product(8, None), Product(id=9, nombre="")])
    assert ctx == [
        {"product_id": 7, "nombre": "Solitario Aurea", "tipo": "anillo", "oro": "18k", "genero": "",
         "en_vitrina": True, "descripcion": "x" * 200, "foto": "mano izquierda"},
        {"product_id": 8, "nombre": "Pieza 8", "tipo": "", "oro": "", "genero": "", "en_vitrina": False,
         "descripcion": "", "foto": None},
    ]
