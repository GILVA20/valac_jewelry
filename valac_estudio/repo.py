"""Persistencia del Estudio: schema `estudio` de Supabase vía supabase-py (convención de la tienda: sin ORM).

MemoryRepo implementa la misma interfaz para pruebas y para ESTUDIO_DEMO=1.
"""
from __future__ import annotations

import copy
import itertools
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from typing import Any, Protocol


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class PackageRec:
    date: date
    status: str = "ready"
    data: dict[str, Any] = field(default_factory=dict)
    pillar: str | None = None
    caption_format: str | None = None
    scene: str | None = None
    keyword: str | None = None
    score: int | None = None
    warnings: list[str] = field(default_factory=list)
    delivered_at: datetime | None = None
    id: int | None = None


@dataclass
class AssetRec:
    kind: str
    mime: str
    url: str
    path: str
    user_description: str = ""
    ai_description: str = ""
    source: str = "panel"
    used_on: date | None = None
    created_at: datetime | None = None
    id: int | None = None

    @property
    def description(self) -> str:
        return " · ".join(p for p in (self.user_description, self.ai_description) if p)


@dataclass
class ResultRec:
    date: date
    views: int | None = None
    dms: int | None = None
    appointments: int | None = None
    note: str = ""


@dataclass
class JobRec:
    id: str
    kind: str
    args: dict[str, Any] = field(default_factory=dict)
    status: str = "queued"
    message: str = ""
    created_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    progress: list[dict[str, Any]] = field(default_factory=list)


class Repo(Protocol):
    def get_package(self, day: date) -> PackageRec | None: ...
    def save_package(self, rec: PackageRec) -> PackageRec: ...
    def packages_range(self, start: date, end: date) -> list[PackageRec]: ...
    def latest_package(self, max_date: date) -> PackageRec | None: ...
    def recent_packages(self, limit: int) -> list[PackageRec]: ...
    def get_asset(self, asset_id: int) -> AssetRec | None: ...
    def add_asset(self, rec: AssetRec) -> AssetRec: ...
    def list_assets(self, limit: int, unused_only: bool = False) -> list[AssetRec]: ...
    def mark_asset_used(self, asset_id: int, day: date) -> None: ...
    def release_assets(self, day: date) -> None: ...
    def get_result(self, day: date) -> ResultRec | None: ...
    def save_result(self, rec: ResultRec) -> None: ...
    def results_range(self, start: date, end: date) -> list[ResultRec]: ...
    def get_setting(self, key: str) -> str | None: ...
    def set_setting(self, key: str, value: str | None) -> None: ...
    def create_job(self, kind: str, args: dict[str, Any]) -> JobRec: ...
    def update_job(self, job_id: str, **values: Any) -> None: ...
    def get_job(self, job_id: str) -> JobRec | None: ...
    def active_jobs(self, kind: str) -> list[JobRec]: ...
    def recent_jobs(self, kind: str, limit: int) -> list[JobRec]: ...
    def claim_message(self, message_id: str) -> bool: ...
    def get_product_note(self, product_id: int, image_url: str) -> str | None: ...
    def product_notes_for(self, product_ids: list[int]) -> dict[tuple[int, str], str]: ...
    def set_product_note(self, product_id: int, image_url: str, description: str) -> None: ...
    def add_outbox(self, direction: str, payload: dict[str, Any]) -> None: ...
    def list_outbox(self, limit: int) -> list[dict[str, Any]]: ...


# ------------------------------------------------------------------ memoria


class MemoryRepo:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.packages: dict[date, PackageRec] = {}
        self.assets: dict[int, AssetRec] = {}
        self.results: dict[date, ResultRec] = {}
        self.settings: dict[str, str] = {}
        self.jobs: dict[str, JobRec] = {}
        self.messages: set[str] = set()
        self.notes: dict[tuple[int, str], str] = {}
        self.outbox: list[dict[str, Any]] = []
        self._ids = itertools.count(1)

    def get_package(self, day: date) -> PackageRec | None:
        with self._lock:
            rec = self.packages.get(day)
            return copy.deepcopy(rec) if rec else None

    def save_package(self, rec: PackageRec) -> PackageRec:
        with self._lock:
            existing = self.packages.get(rec.date)
            rec = copy.deepcopy(rec)
            rec.id = existing.id if existing else next(self._ids)
            self.packages[rec.date] = rec
            return copy.deepcopy(rec)

    def packages_range(self, start: date, end: date) -> list[PackageRec]:
        with self._lock:
            return [copy.deepcopy(p) for d, p in sorted(self.packages.items()) if start <= d < end]

    def latest_package(self, max_date: date) -> PackageRec | None:
        with self._lock:
            found = [p for d, p in sorted(self.packages.items()) if d <= max_date and p.status != "error"]
            return copy.deepcopy(found[-1]) if found else None

    def recent_packages(self, limit: int) -> list[PackageRec]:
        with self._lock:
            return [copy.deepcopy(p) for _, p in sorted(self.packages.items(), reverse=True)[:limit]]

    def get_asset(self, asset_id: int) -> AssetRec | None:
        with self._lock:
            rec = self.assets.get(asset_id)
            return copy.deepcopy(rec) if rec else None

    def add_asset(self, rec: AssetRec) -> AssetRec:
        with self._lock:
            rec = copy.deepcopy(rec)
            rec.id = next(self._ids)
            rec.created_at = rec.created_at or utcnow()
            self.assets[rec.id] = rec
            return copy.deepcopy(rec)

    def list_assets(self, limit: int, unused_only: bool = False) -> list[AssetRec]:
        with self._lock:
            items = sorted(self.assets.values(), key=lambda a: (a.created_at, a.id), reverse=True)
            if unused_only:
                items = [a for a in items if a.used_on is None]
            return [copy.deepcopy(a) for a in items[:limit]]

    def mark_asset_used(self, asset_id: int, day: date) -> None:
        with self._lock:
            if asset_id in self.assets:
                self.assets[asset_id].used_on = day

    def release_assets(self, day: date) -> None:
        with self._lock:
            for asset in self.assets.values():
                if asset.used_on == day:
                    asset.used_on = None

    def get_result(self, day: date) -> ResultRec | None:
        with self._lock:
            rec = self.results.get(day)
            return copy.deepcopy(rec) if rec else None

    def save_result(self, rec: ResultRec) -> None:
        with self._lock:
            self.results[rec.date] = copy.deepcopy(rec)

    def results_range(self, start: date, end: date) -> list[ResultRec]:
        with self._lock:
            return [copy.deepcopy(r) for d, r in sorted(self.results.items()) if start <= d < end]

    def get_setting(self, key: str) -> str | None:
        with self._lock:
            return self.settings.get(key)

    def set_setting(self, key: str, value: str | None) -> None:
        with self._lock:
            if value is None:
                self.settings.pop(key, None)
            else:
                self.settings[key] = value

    def create_job(self, kind: str, args: dict[str, Any]) -> JobRec:
        with self._lock:
            job = JobRec(id=str(uuid.uuid4()), kind=kind, args=copy.deepcopy(args), created_at=utcnow())
            self.jobs[job.id] = job
            return copy.deepcopy(job)

    def update_job(self, job_id: str, **values: Any) -> None:
        with self._lock:
            job = self.jobs.get(job_id)
            if job is not None:
                for key, value in values.items():
                    setattr(job, key, value)

    def get_job(self, job_id: str) -> JobRec | None:
        with self._lock:
            job = self.jobs.get(job_id)
            return copy.deepcopy(job) if job else None

    def active_jobs(self, kind: str) -> list[JobRec]:
        with self._lock:
            return [copy.deepcopy(j) for j in self.jobs.values() if j.kind == kind and j.status in ("queued", "running")]

    def recent_jobs(self, kind: str, limit: int) -> list[JobRec]:
        with self._lock:
            jobs = [j for j in self.jobs.values() if j.kind == kind]
            jobs.sort(key=lambda j: j.created_at, reverse=True)
            return [copy.deepcopy(j) for j in jobs[:limit]]

    def claim_message(self, message_id: str) -> bool:
        with self._lock:
            if message_id in self.messages:
                return False
            self.messages.add(message_id)
            return True

    def get_product_note(self, product_id: int, image_url: str) -> str | None:
        with self._lock:
            return self.notes.get((product_id, image_url))

    def set_product_note(self, product_id: int, image_url: str, description: str) -> None:
        with self._lock:
            self.notes[(product_id, image_url)] = description

    def product_notes_for(self, product_ids: list[int]) -> dict[tuple[int, str], str]:
        with self._lock:
            wanted = set(product_ids)
            return {k: v for k, v in self.notes.items() if k[0] in wanted}

    def add_outbox(self, direction: str, payload: dict[str, Any]) -> None:
        with self._lock:
            self.outbox.append({"id": next(self._ids), "direction": direction, "payload": copy.deepcopy(payload),
                                "created_at": utcnow()})

    def list_outbox(self, limit: int) -> list[dict[str, Any]]:
        with self._lock:
            return copy.deepcopy(self.outbox[-limit:])


# ------------------------------------------------------------------ Supabase


def _d(value: Any) -> date | None:
    return date.fromisoformat(str(value)[:10]) if value else None


def _dt(value: Any) -> datetime | None:
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")) if value else None


def _iso(value: Any) -> Any:
    return value.isoformat() if isinstance(value, (date, datetime)) else value


def _package(row: dict[str, Any]) -> PackageRec:
    return PackageRec(
        id=row.get("id"), date=_d(row["date"]), status=row.get("status") or "ready", data=row.get("data") or {},
        pillar=row.get("pillar"), caption_format=row.get("caption_format"), scene=row.get("scene"),
        keyword=row.get("keyword"), score=row.get("score"), warnings=row.get("warnings") or [],
        delivered_at=_dt(row.get("delivered_at")),
    )


def _asset(row: dict[str, Any]) -> AssetRec:
    return AssetRec(
        id=row.get("id"), kind=row["kind"], mime=row["mime"], url=row["url"], path=row["path"],
        user_description=row.get("user_description") or "", ai_description=row.get("ai_description") or "",
        source=row.get("source") or "panel", used_on=_d(row.get("used_on")), created_at=_dt(row.get("created_at")),
    )


def _result(row: dict[str, Any]) -> ResultRec:
    return ResultRec(date=_d(row["date"]), views=row.get("views"), dms=row.get("dms"),
                     appointments=row.get("appointments"), note=row.get("note") or "")


def _job(row: dict[str, Any]) -> JobRec:
    return JobRec(
        id=row["id"], kind=row["kind"], args=row.get("args") or {}, status=row["status"], message=row.get("message") or "",
        created_at=_dt(row.get("created_at")), started_at=_dt(row.get("started_at")),
        finished_at=_dt(row.get("finished_at")), progress=row.get("progress") or [],
    )


class SupabaseRepo:
    """Requiere la migración 012_estudio_schema.sql y `estudio` en Exposed schemas."""

    def __init__(self, client: Any) -> None:
        self.client = client

    def _t(self, name: str) -> Any:
        return self.client.schema("estudio").table(name)

    @staticmethod
    def _first(rows: list[dict[str, Any]] | None) -> dict[str, Any] | None:
        return rows[0] if rows else None

    def get_package(self, day: date) -> PackageRec | None:
        row = self._first(self._t("packages").select("*").eq("date", day.isoformat()).limit(1).execute().data)
        return _package(row) if row else None

    def save_package(self, rec: PackageRec) -> PackageRec:
        row = {k: _iso(v) for k, v in asdict(rec).items() if k != "id"}
        row["updated_at"] = utcnow().isoformat()
        data = self._t("packages").upsert(row, on_conflict="date").execute().data
        return _package(data[0]) if data else rec

    def packages_range(self, start: date, end: date) -> list[PackageRec]:
        rows = (self._t("packages").select("*").gte("date", start.isoformat()).lt("date", end.isoformat())
                .order("date").execute().data)
        return [_package(r) for r in rows or []]

    def latest_package(self, max_date: date) -> PackageRec | None:
        row = self._first(
            self._t("packages").select("*").neq("status", "error").lte("date", max_date.isoformat())
            .order("date", desc=True).limit(1).execute().data
        )
        return _package(row) if row else None

    def recent_packages(self, limit: int) -> list[PackageRec]:
        rows = self._t("packages").select("*").order("date", desc=True).limit(limit).execute().data
        return [_package(r) for r in rows or []]

    def get_asset(self, asset_id: int) -> AssetRec | None:
        row = self._first(self._t("assets").select("*").eq("id", asset_id).limit(1).execute().data)
        return _asset(row) if row else None

    def add_asset(self, rec: AssetRec) -> AssetRec:
        row = {k: _iso(v) for k, v in asdict(rec).items() if k not in {"id", "created_at"}}
        return _asset(self._t("assets").insert(row).execute().data[0])

    def list_assets(self, limit: int, unused_only: bool = False) -> list[AssetRec]:
        query = self._t("assets").select("*")
        if unused_only:
            query = query.is_("used_on", "null")
        rows = query.order("created_at", desc=True).limit(limit).execute().data
        return [_asset(r) for r in rows or []]

    def mark_asset_used(self, asset_id: int, day: date) -> None:
        self._t("assets").update({"used_on": day.isoformat()}).eq("id", asset_id).execute()

    def release_assets(self, day: date) -> None:
        self._t("assets").update({"used_on": None}).eq("used_on", day.isoformat()).execute()

    def get_result(self, day: date) -> ResultRec | None:
        row = self._first(self._t("results").select("*").eq("date", day.isoformat()).limit(1).execute().data)
        return _result(row) if row else None

    def save_result(self, rec: ResultRec) -> None:
        row = {k: _iso(v) for k, v in asdict(rec).items()}
        row["updated_at"] = utcnow().isoformat()
        self._t("results").upsert(row, on_conflict="date").execute()

    def results_range(self, start: date, end: date) -> list[ResultRec]:
        rows = (self._t("results").select("*").gte("date", start.isoformat()).lt("date", end.isoformat())
                .order("date").execute().data)
        return [_result(r) for r in rows or []]

    def get_setting(self, key: str) -> str | None:
        row = self._first(self._t("settings").select("value").eq("key", key).limit(1).execute().data)
        return row["value"] if row else None

    def set_setting(self, key: str, value: str | None) -> None:
        if value is None:
            self._t("settings").delete().eq("key", key).execute()
        else:
            self._t("settings").upsert({"key": key, "value": value, "updated_at": utcnow().isoformat()},
                                       on_conflict="key").execute()

    def create_job(self, kind: str, args: dict[str, Any]) -> JobRec:
        row = {"id": str(uuid.uuid4()), "kind": kind, "args": args, "status": "queued"}
        return _job(self._t("jobs").insert(row).execute().data[0])

    def update_job(self, job_id: str, **values: Any) -> None:
        self._t("jobs").update({k: _iso(v) for k, v in values.items()}).eq("id", job_id).execute()

    def get_job(self, job_id: str) -> JobRec | None:
        row = self._first(self._t("jobs").select("*").eq("id", job_id).limit(1).execute().data)
        return _job(row) if row else None

    def active_jobs(self, kind: str) -> list[JobRec]:
        rows = self._t("jobs").select("*").eq("kind", kind).in_("status", ["queued", "running"]).execute().data
        return [_job(r) for r in rows or []]

    def recent_jobs(self, kind: str, limit: int) -> list[JobRec]:
        rows = self._t("jobs").select("*").eq("kind", kind).order("created_at", desc=True).limit(limit).execute().data
        return [_job(r) for r in rows or []]

    def claim_message(self, message_id: str) -> bool:
        from postgrest.exceptions import APIError

        try:
            self._t("processed_messages").insert({"id": message_id}).execute()
        except APIError as exc:
            if str(getattr(exc, "code", "")) == "23505":
                return False
            raise
        return True

    def get_product_note(self, product_id: int, image_url: str) -> str | None:
        row = self._first(
            self._t("product_notes").select("description").eq("product_id", product_id).eq("image_url", image_url)
            .limit(1).execute().data
        )
        return row["description"] if row else None

    def set_product_note(self, product_id: int, image_url: str, description: str) -> None:
        self._t("product_notes").upsert(
            {"product_id": product_id, "image_url": image_url, "description": description},
            on_conflict="product_id,image_url",
        ).execute()

    def product_notes_for(self, product_ids: list[int]) -> dict[tuple[int, str], str]:
        if not product_ids:
            return {}
        rows = (self._t("product_notes").select("product_id,image_url,description")
                .in_("product_id", list(product_ids)).execute().data) or []
        return {(r["product_id"], r["image_url"]): r["description"] for r in rows}

    def add_outbox(self, direction: str, payload: dict[str, Any]) -> None:
        self._t("outbox").insert({"direction": direction, "payload": payload}).execute()

    def list_outbox(self, limit: int) -> list[dict[str, Any]]:
        rows = self._t("outbox").select("*").order("id", desc=True).limit(limit).execute().data or []
        return [{**r, "created_at": _dt(r.get("created_at"))} for r in reversed(rows)]
