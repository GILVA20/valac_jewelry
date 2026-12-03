"""Engine: aplica eventos a piedras (advance_states). Único lugar que cambia estados.

- process_email(): idempotencia por processed_messages → parser → eventos → engine.
- apply(): resuelve la piedra, registra el evento en stone_events y aplica TRANSITIONS.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Callable, Protocol

from valac_imports.domain import states as S
from valac_imports.domain.models import Email, Event, to_decimal
from valac_imports.integrations.repository import Repository, utcnow
from valac_imports.parsers.base import NotSupportedYet, ParseError, find_parser

log = logging.getLogger(__name__)


class StoneNotFound(Exception):
    pass


class AlertSink(Protocol):
    def alert(self, stone_id: str | None, reason: str, message: str, **kw) -> bool: ...


class CollectingAlerts:
    """Sink para dry-run y tests: guarda las alertas en memoria."""

    def __init__(self) -> None:
        self.sent: list[tuple[str | None, str, str]] = []

    def alert(self, stone_id, reason, message, **kw):
        self.sent.append((stone_id, reason, message))
        return True


@dataclass
class ProcessResult:
    result: str  # ok | ignored | error | skipped
    parser: str | None = None
    stone_ids: list[str] = field(default_factory=list)
    error: str | None = None


def _json(data: dict) -> dict:
    out = {}
    for k, v in data.items():
        if isinstance(v, Decimal):
            out[k] = str(v)
        elif isinstance(v, (datetime, date)):
            out[k] = v.isoformat()
        else:
            out[k] = v
    return out


def _proforma_digits(proforma: str) -> str:
    return proforma.split("-", 1)[1]


def with_pdf_data(email: Email, fetch) -> Email:
    """Descarga (una sola vez) los PDF adjuntos; ingest reutiliza los bytes."""
    from dataclasses import replace

    from valac_imports.documents.pdf_text import is_pdf

    atts = tuple(
        replace(a, data=fetch(email.message_id, a.attachment_id))
        if a.data is None and a.attachment_id and is_pdf(a.filename, a.mime_type) else a
        for a in email.attachments
    )
    return replace(email, attachments=atts)


class Engine:
    def __init__(self, repo: Repository, alerts: AlertSink | None = None, *,
                 customs_port: str | None = None,
                 documents=None,
                 on_enter_at_customs: Callable[[dict], list[Event]] | None = None,
                 now: Callable[[], datetime] = utcnow) -> None:
        self.repo = repo
        self.alerts = alerts or CollectingAlerts()
        self.customs_port = customs_port
        self.documents = documents
        self.on_enter_at_customs = on_enter_at_customs
        self.now = now

    # ------------------------------------------------------------ correos
    def process_email(self, email: Email, fetch_attachment=None) -> ProcessResult:
        if self.repo.is_processed(email.message_id):
            return ProcessResult("skipped")
        parser = find_parser(email)
        if parser is None:
            self.repo.record_processed(email.message_id, None, None, "ignored", None)
            return ProcessResult("ignored")
        if parser.wants_attachments and fetch_attachment is not None:
            # Errores de red se propagan: el correo no se marca y se reintenta en el siguiente poll.
            email = with_pdf_data(email, fetch_attachment)
        try:
            events = parser.parse(email)
            stone_ids: list[str] = []
            for ev in events:
                for stone in self.apply(ev):
                    stone_ids.append(stone["id"])
            if self.documents is not None and email.attachments:
                for sid in dict.fromkeys(stone_ids):
                    self.documents.ingest_email_attachments(email, self.repo.get_stone(sid), fetch_attachment)
        except NotSupportedYet as exc:
            self.repo.record_processed(email.message_id, parser.name, None, "ignored", str(exc))
            return ProcessResult("ignored", parser.name, error=str(exc))
        except (ParseError, StoneNotFound) as exc:
            self.repo.record_processed(email.message_id, parser.name, None, "error", str(exc))
            self.alerts.alert(None, f"revisar_correo:{email.message_id}",
                              f"Revisar correo «{email.subject}»: {exc}")
            return ProcessResult("error", parser.name, error=str(exc))
        first = stone_ids[0] if stone_ids else None
        self.repo.record_processed(email.message_id, parser.name, first, "ok", None)
        return ProcessResult("ok", parser.name, list(dict.fromkeys(stone_ids)))

    # ------------------------------------------------------------ resolución
    def resolve(self, data: dict) -> dict | None:
        r = self.repo
        for field_name, key in (("nivoda_order", "order"), ("nivoda_invoice", "invoice"),
                                ("tracking_number", "tracking"), ("tracking_number", "old_tracking"),
                                ("cert_number", "cert"), ("proforma", "proforma")):
            stone = r.find_stone(field_name, data.get(key))
            if stone:
                return stone
        if data.get("proforma"):
            digits = _proforma_digits(data["proforma"])
            matches = [s for s in r.list_stones() if f"-{digits}-" in f"{s['nivoda_order']}-"]
            if len(matches) == 1:
                return matches[0]
        return None

    def _require_stone(self, ev: Event) -> dict:
        stone = self.resolve(ev.data)
        if stone is None:
            keys = {k: ev.data.get(k) for k in ("order", "invoice", "tracking", "old_tracking", "cert", "proforma")
                    if ev.data.get(k)}
            raise StoneNotFound(f"no encontré la piedra para {ev.type} {keys}")
        return stone

    # ------------------------------------------------------------ eventos
    def apply(self, ev: Event) -> list[dict]:
        handler = getattr(self, f"_on_{ev.type.lower()}", None)
        if handler is not None:
            return handler(ev)
        stone = self._require_stone(ev)
        return [self.transition(stone, ev)]

    def transition(self, stone: dict, ev: Event, extra: dict | None = None) -> dict:
        """Registra el evento y aplica TRANSITIONS. Sin transición válida: solo registro."""
        current = stone["status"]
        target = S.next_state(current, ev.type)
        recorded = self.repo.add_event(stone["id"], ev.type, current, target, ev.source, ev.ref_id,
                                       _json(ev.data), ev.occurred_at)
        updates = dict(extra or {})
        if recorded and target and target != current:
            updates.update(status=target, status_changed_at=ev.occurred_at or self.now())
            if target in S.ACTION_STATES:
                updates.update(action_required=True,
                               action_reason=ev.data.get("action_reason") or S.STATE_ACTION_REASON[target])
            else:
                updates.update(action_required=False, action_reason=None)
        if updates:
            stone = self.repo.update_stone(stone["id"], updates)
        if recorded and target and target != current:
            stone = self._after_enter(stone, target, ev)
        return stone

    def _after_enter(self, stone: dict, state: str, ev: Event) -> dict:
        label = self._label(stone)
        if state == S.AT_CUSTOMS and self.on_enter_at_customs is not None:
            for follow in self.on_enter_at_customs(stone):
                stone = self.transition(self.repo.get_stone(stone["id"]), follow)
            if stone["status"] == S.AT_CUSTOMS:
                port = stone.get("customs_port") or "aduana"
                has_draft = any(e["event_type"] == "DRAFT_CREATED" for e in self.repo.list_events(stone["id"]))
                tail = "Borrador listo en Gmail." if has_draft else "Paquete .zip listo en el dashboard."
                self.alerts.alert(stone["id"], "at_customs", f"{label} llegó a {port}. {tail}")
        elif state == S.AT_CUSTOMS:
            self.alerts.alert(stone["id"], "at_customs", f"{label} llegó a aduana. Enviar documentos a FedEx.")
        elif state == S.DOCS_PENDING:
            self.alerts.alert(stone["id"], "docs_pending", f"{label}: {stone.get('action_reason')}")
        elif state == S.CUSTOMS_HOLD:
            self.alerts.alert(stone["id"], "customs_hold", f"{label}: FedEx retuvo el envío en aduana.")
        elif state == S.QC_PENDING:
            self.alerts.alert(stone["id"], "qc", f"Nivoda pide confirmar control de calidad de {stone.get('cert_number')}.")
        return stone

    @staticmethod
    def _label(stone: dict) -> str:
        desc = " ".join(str(x) for x in (stone.get("shape"), f"{stone.get('carat')}ct" if stone.get("carat") else None) if x)
        return f"{stone.get('tracking_number') or stone['nivoda_order']} ({desc})" if desc else (
            stone.get("tracking_number") or stone["nivoda_order"])

    # ---- handlers específicos
    def _on_order_created(self, ev: Event) -> list[dict]:
        d = ev.data
        fields = {
            "shape": d["shape"], "carat": d["carat"], "color": d["color"], "clarity": d["clarity"],
            "lab": d["lab"], "cert_number": d["cert"], "origin": d["origin"], "hs_code": d["hs_code"],
            "price_usd": d["price_usd"], "shipping_usd": d["shipping_usd"],
            "invoice_total": d["invoice_total"],
        }
        stone = self.repo.find_stone("nivoda_order", d["order"])
        if stone is None:
            stone = self.repo.create_stone({
                "nivoda_order": d["order"], **fields, "customs_port": self.customs_port,
                "status": S.ORDERED, "status_changed_at": ev.occurred_at or self.now(),
                "warnings": list(d.get("warnings") or []),
            })
            self.repo.add_event(stone["id"], ev.type, None, S.ORDERED, ev.source, ev.ref_id,
                                _json({k: v for k, v in d.items() if k != "warnings"}), ev.occurred_at)
            return [stone]
        # Pedido repetido: solo completa campos vacíos, nunca sobrescribe.
        missing = {k: v for k, v in fields.items() if stone.get(k) is None and v is not None}
        self.repo.add_event(stone["id"], ev.type, stone["status"], None, ev.source, ev.ref_id,
                            _json({"order": d["order"], "duplicate": True}), ev.occurred_at)
        return [self.repo.update_stone(stone["id"], missing) if missing else stone]

    def _on_proforma_issued(self, ev: Event) -> list[dict]:
        stone = self._require_stone(ev)
        extra = {} if stone.get("proforma") else {"proforma": ev.data["proforma"]}
        return [self.transition(stone, ev, extra)]

    def _invoice_fields(self, stone: dict, ev: Event) -> dict:
        d = ev.data
        extra: dict = {}
        warnings = list(stone.get("warnings") or [])
        if stone.get("nivoda_invoice") and stone["nivoda_invoice"] != d["invoice"]:
            raise ParseError(f"la piedra {stone['nivoda_order']} ya tiene la factura "
                             f"{stone['nivoda_invoice']}, no {d['invoice']}")
        if not stone.get("nivoda_invoice"):
            extra["nivoda_invoice"] = d["invoice"]
        amount = d.get("amount") or d.get("amount_pending")
        if d.get("amount") and stone.get("invoice_total") and d["amount"] != stone["invoice_total"]:
            warnings.append(f"factura {d['invoice']} USD {d['amount']} ≠ total del pedido USD {stone['invoice_total']}")
        if stone.get("invoice_total") is None and d.get("amount"):
            extra["invoice_total"] = amount
        if d.get("due_date"):
            extra["invoice_due_date"] = d["due_date"]
        if warnings != list(stone.get("warnings") or []):
            extra["warnings"] = warnings
        return extra

    def _on_invoice_issued(self, ev: Event) -> list[dict]:
        stone = self._require_stone(ev)
        return [self.transition(stone, ev, self._invoice_fields(stone, ev))]

    _on_invoice_paid = _on_invoice_issued

    def _on_payment_reminder(self, ev: Event) -> list[dict]:
        stone = self._require_stone(ev)
        stone = self.transition(stone, ev, self._invoice_fields(stone, ev))
        due = ev.data.get("due_date")
        if due and stone["status"] in (S.ORDERED, S.QC_PENDING):
            today = (ev.occurred_at or self.now()).date()
            if (due - today) <= timedelta(days=2):
                self.alerts.alert(stone["id"], "invoice_due",
                                  f"{ev.data['invoice']} vence el {due:%d/%m} (USD {ev.data['amount_pending']}).")
        return [stone]

    def _on_qc_action(self, ev: Event) -> list[dict]:
        stone = self._require_stone(ev)
        return [self.transition(stone, ev)]

    def _on_qc_resolved(self, ev: Event) -> list[dict]:
        stone = self._require_stone(ev)
        if stone["status"] != S.QC_PENDING:
            return [self.transition(stone, ev)]
        previous = next((e["from_status"] for e in reversed(self.repo.list_events(stone["id"]))
                         if e["to_status"] == S.QC_PENDING), S.ORDERED)
        self.repo.add_event(stone["id"], ev.type, S.QC_PENDING, previous, ev.source, ev.ref_id,
                            _json(ev.data), ev.occurred_at)
        return [self.repo.update_stone(stone["id"], {
            "status": previous, "status_changed_at": ev.occurred_at or self.now(),
            "action_required": False, "action_reason": None})]

    def _on_shipped(self, ev: Event) -> list[dict]:
        stone = self._require_stone(ev)
        extra = {}
        tracking = ev.data["tracking"]
        if stone.get("tracking_number") != tracking:
            extra["tracking_number"] = tracking
            if stone.get("tracking_number"):
                warnings = list(stone.get("warnings") or [])
                warnings.append(f"guía {stone['tracking_number']} reemplazada por {tracking}")
                extra["warnings"] = warnings
        return [self.transition(stone, ev, extra)]

    def _on_tracking_changed(self, ev: Event) -> list[dict]:
        old, new = ev.data["old_tracking"], ev.data["tracking"]
        stone = self.repo.find_stone("tracking_number", old) or self.resolve(
            {k: v for k, v in ev.data.items() if k in ("order", "cert")})
        if stone is None:
            if self.repo.find_stone("tracking_number", new):
                stone = self.repo.find_stone("tracking_number", new)
            else:
                raise StoneNotFound(f"no encontré la piedra con la guía {old}")
        return [self.transition(stone, ev, {"tracking_number": new})]

    def _stones_for_trackings(self, ev: Event) -> list[dict]:
        stones = [s for t in ev.data.get("trackings", []) if (s := self.repo.find_stone("tracking_number", t))]
        if not stones:
            raise StoneNotFound(f"ninguna guía conocida en {ev.data.get('trackings')}")
        return stones

    def _on_fedex_request(self, ev: Event) -> list[dict]:
        out = []
        for stone in self._stones_for_trackings(ev):
            if ev.data.get("external_agent"):
                reason = "FedEx propone agente externo: decide tú (no generar cartas)"
            else:
                first = next((ln for ln in ev.data["text"].splitlines() if ln.strip()
                              and not ln.strip().lower().startswith(("buen", "hola", "estimad"))), "")
                reason = "FedEx pide: " + (first.strip()[:120] or "revisar hilo")
            stone = self.transition(stone, ev, {"action_required": True, "action_reason": reason,
                                                "fedex_thread_id": ev.data.get("thread_id")})
            self.alerts.alert(stone["id"], "fedex_request:" + ev.ref_id,
                              f"{reason}. Hilo {stone.get('tracking_number')}.", dedupe=False)
            out.append(stone)
        return out

    def _on_docs_sent(self, ev: Event) -> list[dict]:
        out = []
        for stone in self._stones_for_trackings(ev):
            out.append(self.transition(stone, ev, {"fedex_thread_id": ev.data.get("thread_id")}))
        return out

    def _on_order_cancelled(self, ev: Event) -> list[dict]:
        return [self.transition(self._require_stone(ev), ev)]

    # ------------------------------------------------------------ pagos
    def record_payment(self, stone_id: str, amount: Decimal | str, paid_at: datetime | None, *,
                       note: str | None = None, reference: str | None = None,
                       receipt_doc: str | None = None, beneficiary: str | None = "Nivoda Limited") -> dict:
        """Crea un pago asignado completo a una piedra y recalcula paid_total."""
        amount = to_decimal(amount)
        payment = self.repo.add_payment(amount, paid_at, beneficiary, reference, receipt_doc)
        self.repo.allocate(payment["id"], stone_id, amount, note)
        return self.recompute_paid(stone_id, ref=f"payment:{payment['id']}", occurred_at=paid_at)

    def allocate_payment(self, payment_id: str, stone_id: str, amount: Decimal | str, note: str | None) -> dict:
        self.repo.allocate(payment_id, stone_id, to_decimal(amount), note)
        return self.recompute_paid(stone_id, ref=f"allocation:{payment_id}")

    def recompute_paid(self, stone_id: str, ref: str, occurred_at: datetime | None = None) -> dict:
        allocations = self.repo.list_allocations(stone_id)
        total = sum((a["amount_usd"] for a in allocations), Decimal("0.00"))
        self.repo.add_event(stone_id, "PAYMENT_ALLOCATED", None, None, "manual", ref,
                            {"paid_total": str(total)}, occurred_at or self.now())
        return self.repo.update_stone(stone_id, {"paid_total": total})


def days_in_state(stone: dict, now: datetime | None = None) -> int:
    changed = stone.get("status_changed_at")
    if not changed:
        return 0
    now = now or datetime.now(timezone.utc)
    return max(0, (now - changed).days)
