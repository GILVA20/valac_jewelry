"""El doble de Supabase debe fallar como PostgreSQL/PostgREST; si miente, las pruebas de contrato no valen."""
from __future__ import annotations

from datetime import date

import pytest
from postgrest.exceptions import APIError

from .fakes import FakeSupabase, parse_migration

pytestmark = pytest.mark.unit


@pytest.fixture
def db() -> FakeSupabase:
    return FakeSupabase()


def test_migration_is_parsed_with_constraints():
    defs = parse_migration()
    assert set(defs) == {f"estudio.{t}" for t in (
        "packages", "assets", "results", "settings", "jobs", "processed_messages", "product_notes", "outbox")}
    packages = defs["estudio.packages"]
    assert packages.columns["id"].identity and ("date",) in packages.uniques
    assert packages.columns["status"].allowed == ("ready", "delivered", "error")
    assert defs["estudio.product_notes"].primary_key == ("product_id", "image_url")


def _err(fn) -> str:
    with pytest.raises(APIError) as info:
        fn()
    return str(info.value.code)


def test_unknown_column_is_rejected(db):
    assert _err(lambda: db.schema("estudio").table("settings").insert({"key": "a", "valor": "x"}).execute()) == "PGRST204"
    assert _err(lambda: db.schema("estudio").table("settings").select("*").eq("nope", 1).execute()) == "PGRST204"


def test_unique_not_null_check_and_identity(db):
    t = db.schema("estudio").table
    t("packages").insert({"date": "2026-12-11"}).execute()
    assert _err(lambda: t("packages").insert({"date": "2026-12-11"}).execute()) == "23505"
    assert _err(lambda: t("packages").insert({"status": "ready"}).execute()) == "23502"
    assert _err(lambda: t("packages").insert({"date": "2026-12-12", "status": "enviado"}).execute()) == "23514"
    assert _err(lambda: t("packages").insert({"id": 99, "date": "2026-12-13"}).execute()) == "428C9"
    assert _err(lambda: t("nope").select("*").execute()) == "42P01"


def test_defaults_and_identity_are_applied(db):
    row = db.schema("estudio").table("packages").insert({"date": "2026-12-11"}).execute().data[0]
    assert row["status"] == "ready" and row["data"] == {} and row["warnings"] == [] and row["id"] == 1
    assert row["created_at"].endswith("+00:00")


def test_upsert_requires_a_real_conflict_target(db):
    t = db.schema("estudio").table
    assert _err(lambda: t("packages").upsert({"date": "2026-12-11"}, on_conflict="keyword").execute()) == "42P10"
    t("packages").upsert({"date": "2026-12-11", "score": 80}, on_conflict="date").execute()
    t("packages").upsert({"date": "2026-12-11", "score": 91}, on_conflict="date").execute()
    assert [r["score"] for r in db.all("packages")] == [91]


def test_payload_must_be_json_serializable_like_httpx(db):
    with pytest.raises(TypeError):
        db.schema("estudio").table("results").insert({"date": date(2026, 12, 11)}).execute()


def test_filters_order_limit_and_projection(db):
    t = db.schema("estudio").table
    for d, s in (("2026-12-09", "ready"), ("2026-12-10", "error"), ("2026-12-11", "delivered")):
        t("packages").insert({"date": d, "status": s}).execute()
    rows = t("packages").select("date").neq("status", "error").lte("date", "2026-12-11").order("date", desc=True).limit(1).execute().data
    assert rows == [{"date": "2026-12-11"}]
    assert len(t("packages").select("*").in_("status", ["ready", "error"]).execute().data) == 2
    assert len(t("packages").select("*").gte("date", "2026-12-10").lt("date", "2026-12-11").execute().data) == 1


def test_is_null_and_delete(db):
    t = db.schema("estudio").table
    t("assets").insert({"kind": "image", "mime": "image/png", "url": "u", "path": "p"}).execute()
    t("assets").insert({"kind": "image", "mime": "image/png", "url": "u2", "path": "p2", "used_on": "2026-12-11"}).execute()
    assert [r["url"] for r in t("assets").select("*").is_("used_on", "null").execute().data] == ["u"]
    t("assets").delete().eq("url", "u").execute()
    assert [r["url"] for r in db.all("assets")] == ["u2"]


def test_injected_failure_is_raised_once(db):
    db.fail_next = APIError({"code": "57014", "message": "timeout"})
    assert _err(lambda: db.schema("estudio").table("settings").select("*").execute()) == "57014"
    assert db.schema("estudio").table("settings").select("*").execute().data == []


def test_schema_is_sticky_like_supabase_py(db):
    """Regresión: supabase-py cambia el schema del cliente; compartir un cliente entre schemas rompe consultas."""
    db.seed("products", [{"id": 1, "nombre": "Aurea"}])
    assert db.table("products").select("*").execute().data
    db.schema("estudio").table("settings").select("*").execute()
    assert _err(lambda: db.table("products").select("*").execute()) == "42P01"  # ahora apunta a estudio.products
    public = db.view("public")
    assert public.table("products").select("*").execute().data  # cliente propio: no le afecta
