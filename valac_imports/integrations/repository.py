"""Acceso a datos. Dos implementaciones con la misma interfaz:

- InMemoryRepo: tests y --dry-run (no escribe nada fuera del proceso).
- SupabaseRepo: producción, schema `imports` con la service_role key.

Las piedras son dicts con montos en Decimal y fechas en datetime/date.
"""
from __future__ import annotations

import itertools
import uuid
from abc import ABC, abstractmethod
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from valac_imports.domain.models import to_decimal

MONEY_FIELDS = ("carat", "price_usd", "shipping_usd", "invoice_total", "paid_total",
                "commercial_value_usd", "amount_usd")
DATETIME_FIELDS = ("status_changed_at", "fedex_polled_at", "last_scan_at", "estimated_delivery",
                   "created_at", "updated_at", "occurred_at", "processed_at", "paid_at")
DATE_FIELDS = ("invoice_date", "invoice_due_date")

STONE_DEFAULTS: dict[str, Any] = {
    "nivoda_invoice": None, "proforma": None, "commercial_invoice": None, "invoice_date": None,
    "commercial_value_usd": None, "shape": None, "carat": None, "color": None, "clarity": None,
    "grading": None,
    "lab": None, "cert_number": None, "origin": None, "country_origin": None, "hs_code": None,
    "price_usd": None, "shipping_usd": None, "invoice_total": None, "paid_total": Decimal("0.00"),
    "invoice_due_date": None, "tracking_number": None, "customs_port": None, "status": "ORDERED",
    "action_required": False, "action_reason": None, "art54_requested": False,
    "fedex_thread_id": None, "fedex_polled_at": None, "last_scan_desc": None,
    "last_scan_location": None, "last_scan_at": None, "estimated_delivery": None, "warnings": [],
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class DuplicateError(Exception):
    pass


class Repository(ABC):
    # --- stones
    @abstractmethod
    def get_stone(self, stone_id: str) -> dict | None: ...
    @abstractmethod
    def find_stone(self, field: str, value: str) -> dict | None: ...
    @abstractmethod
    def list_stones(self) -> list[dict]: ...
    @abstractmethod
    def create_stone(self, fields: dict) -> dict: ...
    @abstractmethod
    def update_stone(self, stone_id: str, fields: dict) -> dict: ...

    # --- events
    @abstractmethod
    def add_event(self, stone_id: str | None, event_type: str, from_status: str | None,
                  to_status: str | None, source: str, ref_id: str | None,
                  payload: dict | None, occurred_at: datetime | None) -> bool:
        """False si (stone_id, source, ref_id) ya existía."""
    @abstractmethod
    def has_event(self, stone_id: str, source: str, ref_id: str) -> bool: ...
    @abstractmethod
    def list_events(self, stone_id: str) -> list[dict]: ...

    # --- processed messages
    @abstractmethod
    def is_processed(self, message_id: str) -> bool: ...
    @abstractmethod
    def record_processed(self, message_id: str, parser: str | None, stone_id: str | None,
                         result: str, error: str | None) -> None: ...
    @abstractmethod
    def list_processed(self, result: str | None = None) -> list[dict]: ...

    # --- documents
    @abstractmethod
    def add_document(self, stone_id: str | None, kind: str, filename: str, storage_path: str,
                     sha256: str, source: str, gmail_message_id: str | None) -> tuple[dict, bool]:
        """(documento, creado). Idempotente por (stone_id, kind, sha256)."""
    @abstractmethod
    def list_documents(self, stone_id: str | None) -> list[dict]: ...

    # --- payments
    @abstractmethod
    def add_payment(self, amount_usd: Decimal, paid_at: datetime | None, beneficiary: str | None,
                    reference: str | None, receipt_doc: str | None, bank: str = "BBVA") -> dict: ...
    @abstractmethod
    def allocate(self, payment_id: str, stone_id: str, amount_usd: Decimal, note: str | None) -> None: ...
    @abstractmethod
    def list_allocations(self, stone_id: str) -> list[dict]:
        """[{payment_id, stone_id, amount_usd, note, payment: {...}}]"""

    # --- alerts
    @abstractmethod
    def record_alert(self, stone_id: str | None, reason: str, message: str,
                     channels: list[str], dry_run: bool, created_at: datetime | None = None) -> None: ...
    @abstractmethod
    def last_alert_at(self, stone_id: str | None, reason: str) -> datetime | None: ...

    # --- sync state
    @abstractmethod
    def get_sync(self, key: str) -> str | None: ...
    @abstractmethod
    def set_sync(self, key: str, value: str) -> None: ...


class InMemoryRepo(Repository):
    def __init__(self) -> None:
        self.stones: dict[str, dict] = {}
        self.events: list[dict] = []
        self.processed: dict[str, dict] = {}
        self.documents: list[dict] = []
        self.payments: dict[str, dict] = {}
        self.allocations: list[dict] = []
        self.alerts: list[dict] = []
        self.sync: dict[str, str] = {}
        self._ids = itertools.count(1)

    def get_stone(self, stone_id):
        s = self.stones.get(stone_id)
        return dict(s) if s else None

    def find_stone(self, field, value):
        if not value:
            return None
        for s in self.stones.values():
            if s.get(field) == value:
                return dict(s)
        return None

    def list_stones(self):
        return [dict(s) for s in self.stones.values()]

    def create_stone(self, fields):
        order = fields["nivoda_order"]
        if self.find_stone("nivoda_order", order):
            raise DuplicateError(order)
        now = utcnow()
        stone = {**STONE_DEFAULTS, "warnings": [], **fields, "id": str(uuid.uuid4()),
                 "created_at": now, "updated_at": now,
                 "status_changed_at": fields.get("status_changed_at") or now}
        self.stones[stone["id"]] = stone
        return dict(stone)

    def update_stone(self, stone_id, fields):
        stone = self.stones[stone_id]
        stone.update(fields)
        stone["updated_at"] = utcnow()
        return dict(stone)

    def add_event(self, stone_id, event_type, from_status, to_status, source, ref_id, payload, occurred_at):
        if ref_id is not None and stone_id is not None and self.has_event(stone_id, source, ref_id):
            return False
        self.events.append({
            "id": next(self._ids), "stone_id": stone_id, "event_type": event_type,
            "from_status": from_status, "to_status": to_status, "source": source,
            "ref_id": ref_id, "payload": payload or {}, "occurred_at": occurred_at,
            "created_at": utcnow(),
        })
        return True

    def has_event(self, stone_id, source, ref_id):
        return any(e["stone_id"] == stone_id and e["source"] == source and e["ref_id"] == ref_id
                   for e in self.events)

    def list_events(self, stone_id):
        return [dict(e) for e in self.events if e["stone_id"] == stone_id]

    def is_processed(self, message_id):
        return message_id in self.processed

    def record_processed(self, message_id, parser, stone_id, result, error):
        self.processed[message_id] = {"gmail_message_id": message_id, "parser": parser,
                                      "stone_id": stone_id, "result": result, "error": error,
                                      "processed_at": utcnow()}

    def list_processed(self, result=None):
        return [dict(p) for p in self.processed.values() if result is None or p["result"] == result]

    def add_document(self, stone_id, kind, filename, storage_path, sha256, source, gmail_message_id):
        for d in self.documents:
            if d["stone_id"] == stone_id and d["kind"] == kind and d["sha256"] == sha256:
                return dict(d), False
        doc = {"id": str(uuid.uuid4()), "stone_id": stone_id, "kind": kind, "filename": filename,
               "storage_path": storage_path, "sha256": sha256, "source": source,
               "gmail_message_id": gmail_message_id, "created_at": utcnow()}
        self.documents.append(doc)
        return dict(doc), True

    def list_documents(self, stone_id):
        return [dict(d) for d in self.documents if d["stone_id"] == stone_id]

    def add_payment(self, amount_usd, paid_at, beneficiary, reference, receipt_doc, bank="BBVA"):
        p = {"id": str(uuid.uuid4()), "bank": bank, "amount_usd": to_decimal(amount_usd),
             "paid_at": paid_at, "beneficiary": beneficiary, "reference": reference,
             "receipt_doc": receipt_doc, "created_at": utcnow()}
        self.payments[p["id"]] = p
        return dict(p)

    def allocate(self, payment_id, stone_id, amount_usd, note):
        for a in self.allocations:
            if a["payment_id"] == payment_id and a["stone_id"] == stone_id:
                raise DuplicateError(f"{payment_id}/{stone_id}")
        self.allocations.append({"payment_id": payment_id, "stone_id": stone_id,
                                 "amount_usd": to_decimal(amount_usd), "note": note})

    def list_allocations(self, stone_id):
        return [{**a, "payment": dict(self.payments[a["payment_id"]])}
                for a in self.allocations if a["stone_id"] == stone_id]

    def record_alert(self, stone_id, reason, message, channels, dry_run, created_at=None):
        self.alerts.append({"stone_id": stone_id, "reason": reason, "message": message,
                            "channels": list(channels), "dry_run": dry_run,
                            "created_at": created_at or utcnow()})

    def last_alert_at(self, stone_id, reason):
        times = [a["created_at"] for a in self.alerts if a["stone_id"] == stone_id and a["reason"] == reason]
        return max(times) if times else None

    def get_sync(self, key):
        return self.sync.get(key)

    def set_sync(self, key, value):
        self.sync[key] = value


# ---------------------------------------------------------------- Supabase

def _to_db(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def _from_db(row: dict | None) -> dict | None:
    if row is None:
        return None
    out = dict(row)
    for k in MONEY_FIELDS:
        if out.get(k) is not None:
            out[k] = to_decimal(str(out[k]))
    for k in DATETIME_FIELDS:
        if isinstance(out.get(k), str):
            out[k] = datetime.fromisoformat(out[k].replace("Z", "+00:00"))
    for k in DATE_FIELDS:
        if isinstance(out.get(k), str):
            out[k] = date.fromisoformat(out[k][:10])
    return out


class SupabaseRepo(Repository):
    """Requiere SUPABASE_SERVICE_ROLE_KEY y `imports` en Exposed schemas."""

    def __init__(self, client) -> None:
        self._db = client.schema("imports")

    def _t(self, name: str):
        return self._db.table(name)

    @staticmethod
    def _clean(fields: dict) -> dict:
        return {k: _to_db(v) for k, v in fields.items()}

    def get_stone(self, stone_id):
        r = self._t("stones").select("*").eq("id", stone_id).limit(1).execute()
        return _from_db(r.data[0]) if r.data else None

    def find_stone(self, field, value):
        if not value:
            return None
        r = self._t("stones").select("*").eq(field, value).limit(1).execute()
        return _from_db(r.data[0]) if r.data else None

    def list_stones(self):
        r = self._t("stones").select("*").order("created_at").execute()
        return [_from_db(x) for x in r.data or []]

    def create_stone(self, fields):
        if self.find_stone("nivoda_order", fields["nivoda_order"]):
            raise DuplicateError(fields["nivoda_order"])
        r = self._t("stones").insert(self._clean(fields)).execute()
        return _from_db(r.data[0])

    def update_stone(self, stone_id, fields):
        payload = self._clean({**fields, "updated_at": utcnow()})
        r = self._t("stones").update(payload).eq("id", stone_id).execute()
        return _from_db(r.data[0])

    def add_event(self, stone_id, event_type, from_status, to_status, source, ref_id, payload, occurred_at):
        if ref_id is not None and stone_id is not None and self.has_event(stone_id, source, ref_id):
            return False
        self._t("stone_events").insert(self._clean({
            "stone_id": stone_id, "event_type": event_type, "from_status": from_status,
            "to_status": to_status, "source": source, "ref_id": ref_id,
            "payload": payload or {}, "occurred_at": occurred_at,
        })).execute()
        return True

    def has_event(self, stone_id, source, ref_id):
        r = (self._t("stone_events").select("id").eq("stone_id", stone_id).eq("source", source)
             .eq("ref_id", ref_id).limit(1).execute())
        return bool(r.data)

    def list_events(self, stone_id):
        r = self._t("stone_events").select("*").eq("stone_id", stone_id).order("id").execute()
        return [_from_db(x) for x in r.data or []]

    def is_processed(self, message_id):
        r = self._t("processed_messages").select("gmail_message_id").eq("gmail_message_id", message_id).execute()
        return bool(r.data)

    def record_processed(self, message_id, parser, stone_id, result, error):
        self._t("processed_messages").upsert({
            "gmail_message_id": message_id, "parser": parser, "stone_id": stone_id,
            "result": result, "error": error,
        }).execute()

    def list_processed(self, result=None):
        q = self._t("processed_messages").select("*").order("processed_at", desc=True)
        if result:
            q = q.eq("result", result)
        return [_from_db(x) for x in q.execute().data or []]

    def add_document(self, stone_id, kind, filename, storage_path, sha256, source, gmail_message_id):
        q = self._t("documents").select("*").eq("kind", kind).eq("sha256", sha256)
        q = q.eq("stone_id", stone_id) if stone_id else q.is_("stone_id", "null")
        existing = q.limit(1).execute().data
        if existing:
            return _from_db(existing[0]), False
        r = self._t("documents").insert({
            "stone_id": stone_id, "kind": kind, "filename": filename, "storage_path": storage_path,
            "sha256": sha256, "source": source, "gmail_message_id": gmail_message_id,
        }).execute()
        return _from_db(r.data[0]), True

    def list_documents(self, stone_id):
        q = self._t("documents").select("*")
        q = q.eq("stone_id", stone_id) if stone_id else q.is_("stone_id", "null")
        return [_from_db(x) for x in q.order("created_at").execute().data or []]

    def add_payment(self, amount_usd, paid_at, beneficiary, reference, receipt_doc, bank="BBVA"):
        r = self._t("payments").insert(self._clean({
            "bank": bank, "amount_usd": to_decimal(amount_usd), "paid_at": paid_at,
            "beneficiary": beneficiary, "reference": reference, "receipt_doc": receipt_doc,
        })).execute()
        return _from_db(r.data[0])

    def allocate(self, payment_id, stone_id, amount_usd, note):
        self._t("payment_allocations").insert(self._clean({
            "payment_id": payment_id, "stone_id": stone_id,
            "amount_usd": to_decimal(amount_usd), "note": note,
        })).execute()

    def list_allocations(self, stone_id):
        r = (self._t("payment_allocations").select("*, payment:payments(*)")
             .eq("stone_id", stone_id).execute())
        out = []
        for row in r.data or []:
            item = _from_db(row)
            item["payment"] = _from_db(row.get("payment"))
            out.append(item)
        return out

    def record_alert(self, stone_id, reason, message, channels, dry_run, created_at=None):
        self._t("alerts").insert({"stone_id": stone_id, "reason": reason, "message": message,
                                  "channels": list(channels), "dry_run": dry_run,
                                  "created_at": (created_at or utcnow()).isoformat()}).execute()

    def last_alert_at(self, stone_id, reason):
        q = self._t("alerts").select("created_at").eq("reason", reason)
        q = q.eq("stone_id", stone_id) if stone_id else q.is_("stone_id", "null")
        r = q.order("created_at", desc=True).limit(1).execute()
        if not r.data:
            return None
        return datetime.fromisoformat(r.data[0]["created_at"].replace("Z", "+00:00"))

    def get_sync(self, key):
        r = self._t("sync_state").select("value").eq("key", key).execute()
        return r.data[0]["value"] if r.data else None

    def set_sync(self, key, value):
        self._t("sync_state").upsert({"key": key, "value": value,
                                      "updated_at": utcnow().isoformat()}).execute()
