"""Contrato del repositorio: MemoryRepo y SupabaseRepo (sobre el doble de PostgREST) se comportan igual."""
from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from valac_estudio.repo import AssetRec, MemoryRepo, PackageRec, ResultRec, SupabaseRepo

from .fakes import FakeSupabase

pytestmark = pytest.mark.contract

D = date(2026, 12, 11)


@pytest.fixture(params=["memory", "supabase"])
def repo(request):
    if request.param == "memory":
        return MemoryRepo()
    return SupabaseRepo(FakeSupabase())


def test_package_roundtrip_keeps_types(repo):
    when = datetime(2026, 12, 11, 12, 5, tzinfo=UTC)
    saved = repo.save_package(PackageRec(date=D, data={"package": {"post": {"caption": "Él"}}}, pillar="momento",
                                         caption_format="nota", scene="valet", keyword="TALLA", score=91,
                                         warnings=["⚠ revisar"], delivered_at=when, status="delivered"))
    got = repo.get_package(D)
    assert saved.id is not None and got.id == saved.id
    assert (got.date, got.delivered_at, got.score, got.warnings) == (D, when, 91, ["⚠ revisar"])
    assert got.data["package"]["post"]["caption"] == "Él"


def test_save_package_is_upsert_by_date(repo):
    first = repo.save_package(PackageRec(date=D, score=80))
    second = repo.save_package(PackageRec(date=D, score=91))
    assert first.id == second.id
    assert [p.score for p in repo.recent_packages(10)] == [91]


def test_ranges_are_half_open_and_ordered(repo):
    for day in (9, 10, 11, 12):
        repo.save_package(PackageRec(date=date(2026, 12, day), status="error" if day == 12 else "ready"))
    assert [p.date.day for p in repo.packages_range(date(2026, 12, 10), date(2026, 12, 12))] == [10, 11]
    assert repo.latest_package(date(2026, 12, 31)).date.day == 11  # el de error no cuenta
    assert repo.latest_package(date(2026, 12, 8)) is None
    assert [p.date.day for p in repo.recent_packages(2)] == [12, 11]


def test_assets_unused_used_and_released(repo):
    a = repo.add_asset(AssetRec(kind="image", mime="image/jpeg", url="u1", path="p1", user_description="Aurea"))
    b = repo.add_asset(AssetRec(kind="video", mime="video/mp4", url="u2", path="p2"))
    assert a.id != b.id and a.created_at is not None
    assert {x.id for x in repo.list_assets(10, unused_only=True)} == {a.id, b.id}
    repo.mark_asset_used(a.id, D)
    assert [x.id for x in repo.list_assets(10, unused_only=True)] == [b.id]
    assert repo.get_asset(a.id).used_on == D
    repo.release_assets(D)
    assert repo.get_asset(a.id).used_on is None
    assert repo.get_asset(999) is None


def test_results_upsert_and_range(repo):
    repo.save_result(ResultRec(date=D, views=100))
    repo.save_result(ResultRec(date=D, views=1200, dms=3, appointments=1, note="ok"))
    repo.save_result(ResultRec(date=date(2026, 12, 12), views=5))
    got = repo.get_result(D)
    assert (got.views, got.dms, got.appointments, got.note) == (1200, 3, 1, "ok")
    assert [r.date for r in repo.results_range(D, date(2026, 12, 12))] == [D]


def test_settings_set_overwrite_delete(repo):
    assert repo.get_setting("ruta_mes") is None
    repo.set_setting("ruta_mes", "A")
    repo.set_setting("ruta_mes", "B")
    assert repo.get_setting("ruta_mes") == "B"
    repo.set_setting("ruta_mes", None)
    assert repo.get_setting("ruta_mes") is None
    repo.set_setting("no_existe", None)  # borrar algo inexistente no truena


def test_job_lifecycle(repo):
    job = repo.create_job("daily", {"date": "2026-12-11"})
    assert [j.id for j in repo.active_jobs("daily")] == [job.id]
    repo.update_job(job.id, status="running", started_at=datetime.now(UTC))
    assert repo.get_job(job.id).status == "running" and repo.active_jobs("daily")
    repo.update_job(job.id, status="done", message="ok", finished_at=datetime.now(UTC))
    assert repo.active_jobs("daily") == [] and repo.get_job(job.id).message == "ok"
    assert repo.get_job("00000000-0000-0000-0000-000000000000") is None


def test_claim_message_is_idempotent(repo):
    assert repo.claim_message("wamid.1") is True
    assert repo.claim_message("wamid.1") is False
    assert repo.claim_message("wamid.2") is True


def test_product_notes_upsert(repo):
    assert repo.get_product_note(7, "https://x/a.webp") is None
    repo.set_product_note(7, "https://x/a.webp", "mano sobre travertino")
    repo.set_product_note(7, "https://x/a.webp", "mano izquierda, luz lateral")
    assert repo.get_product_note(7, "https://x/a.webp") == "mano izquierda, luz lateral"
    assert repo.get_product_note(7, "https://x/b.webp") is None


def test_outbox_keeps_order_and_limit(repo):
    for i in range(5):
        repo.add_outbox("out" if i % 2 else "in", {"type": "text", "text": {"body": str(i)}})
    last = repo.list_outbox(3)
    assert [m["payload"]["text"]["body"] for m in last] == ["2", "3", "4"]
    assert [m["direction"] for m in last] == ["in", "out", "in"]


def test_supabase_repo_surfaces_database_errors():
    from postgrest.exceptions import APIError

    db = FakeSupabase()
    repo = SupabaseRepo(db)
    db.fail_next = APIError({"code": "57014", "message": "canceling statement due to statement timeout"})
    with pytest.raises(APIError):
        repo.claim_message("wamid.9")  # solo 23505 se traduce a False; lo demás se propaga
