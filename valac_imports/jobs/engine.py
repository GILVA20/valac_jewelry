"""Engine: aplica eventos a piedras (advance_states). Único lugar que cambia estados.

- process_email(): idempotencia por processed_messages → parser → eventos → engine.
- apply(): resuelve la piedra, registra el evento en stone_events y aplica TRANSITIONS.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Callable, Protocol

from valac_imports.domain import states as S
from valac_imports.domain.models import Email, Event, to_decimal
from valac_imports.integrations.repository import Repository, utcnow
from valac_imports.parsers.base import NotSupportedYet, ParseError, find_parser

log = logging.getLogger(__name__)

# Avisos informativos (sin acción) al cambiar de estado por el rastreo.
TRACKING_NEWS = {
    S.RELEASED: "liberado de aduana",
    S.OUT_FOR_DELIVERY: "salió a reparto, llega hoy",
    S.DELIVERED: "entregado",
}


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


def with_pdf_data(email: Email, fetch: Callable[[str, str], bytes]) -> Email:
    """Descarga (una sola vez) los PDF adjuntos; ingest reutiliza los bytes."""
    from dataclasses import replace

    from valac_imports.documents.pdf_text import is_pdf
    from valac_imports.integrations.document_links import MAX_PDF_BYTES

    atts = tuple(
        replace(a, data=fetch(email.message_id, a.attachment_id))
        if a.data is None and a.attachment_id and is_pdf(a.filename, a.mime_type)
        and a.size <= MAX_PDF_BYTES
        and not re.search(r"\b(ine|csf|firma|signature|passport)\b",
                          a.filename.replace("_", " "), re.I) else a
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
    def _recover_documents(self, email: Email, fetch_attachment: Callable | None) -> None:
        if self.documents is None:
            return
        try:
            self.documents.recover_email(email, fetch_attachment=fetch_attachment)
        except Exception:
            log.error("document recovery failed message=%s (repository or storage unavailable)",
                      email.message_id)

    def process_email(self, email: Email,
                      fetch_attachment: Callable[[str, str], bytes] | None = None,
                      force: bool = False) -> ProcessResult:
        """force=True reprocesa correos ya vistos: los eventos se deduplican por ref_id."""
        if not force and self.repo.is_processed(email.message_id):
            self._recover_documents(email, fetch_attachment)
            return ProcessResult("skipped")
        parser = find_parser(email)
        if parser is None:
            self._recover_documents(email, fetch_attachment)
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
            self._recover_documents(email, fetch_attachment)
        except NotSupportedYet as exc:
            self._recover_documents(email, fetch_attachment)
            self.repo.record_processed(email.message_id, parser.name, None, "ignored", str(exc))
            return ProcessResult("ignored", parser.name, error=str(exc))
        except (ParseError, StoneNotFound) as exc:
            self._recover_documents(email, fetch_attachment)
            self.repo.record_processed(email.message_id, parser.name, None, "error", str(exc))
            self.alerts.alert(None, f"revisar_correo:{email.message_id}",
                              f"Revisar correo «{email.subject}»: {exc}")
            return ProcessResult("error", parser.name, error=str(exc))
        first = stone_ids[0] if stone_ids else None
        self.repo.record_processed(email.message_id, parser.name, first, "ok", None)
        return ProcessResult("ok", parser.name, list(dict.fromkeys(stone_ids)))

    # ------------------------------------------------------------ resolución
    def find_order(self, value: str | None) -> dict | None:
        """Busca por referencia de artículo (NIV-…-N) o número de pedido (NIV-…).

        Con referencia de artículo: exacta, o la piedra guardada con el pedido base.
        Con pedido base: la única piedra de ese pedido (si hay varias, no adivina).
        """
        if not value:
            return None
        stone = self.repo.find_stone("nivoda_order", value)
        if stone:
            return stone
        parts = value.split("-")
        if len(parts) == 4:
            return self.repo.find_stone("nivoda_order", "-".join(parts[:3]))
        matches = [s for s in self.repo.list_stones() if s["nivoda_order"].startswith(value + "-")]
        return matches[0] if len(matches) == 1 else None

    def resolve(self, data: dict) -> dict | None:
        r = self.repo
        stone = self.find_order(data.get("order"))
        if stone:
            return stone
        for field_name, key in (("nivoda_invoice", "invoice"),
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
        extra = {}
        if ev.type.startswith("FX_") and ev.source == "gmail" and ev.data.get("description"):
            # Estatus de FedEx que llega por correo (Nivoda o FedEx): sirve de rastreo sin API.
            last = stone.get("last_scan_at")
            if last is None or (ev.occurred_at and ev.occurred_at >= last):
                extra = {"last_scan_desc": ev.data["description"][:200], "last_scan_at": ev.occurred_at}
        return [self.transition(stone, ev, extra)]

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
        elif state in TRACKING_NEWS:
            where = f" ({stone['last_scan_location']})" if stone.get("last_scan_location") else ""
            self.alerts.alert(stone["id"], state.lower(), f"{label}: {TRACKING_NEWS[state]}{where}.")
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
            "invoice_total": d["invoice_total"], "grading": d.get("grading"),
        }
        stone = self.find_order(d["order"])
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
        warnings = [w for w in (stone.get("warnings") or [])
                    if not (missing.get("origin") and w.startswith("origen sin confirmar"))]
        for key in ("origin", "cert_number", "carat"):
            if stone.get(key) is not None and fields.get(key) is not None and stone[key] != fields[key]:
                warnings.append(f"{key}: {stone[key]} en un correo, {fields[key]} en otro (revisar)")
        warnings = list(dict.fromkeys(warnings))
        if warnings != list(stone.get("warnings") or []):
            missing["warnings"] = warnings
        # Si el evento ya existía (reproceso) solo se completan vacíos: llenar es idempotente.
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
        extra = self._invoice_fields(stone, ev) if ev.data.get("invoice") else {}
        stone = self.transition(stone, ev, extra)
        if stone["status"] in (S.ORDERED, S.QC_PENDING):
            doc = ev.data.get("invoice") or ev.data.get("proforma")
            due = ev.data.get("due_date")
            when = f" (vence el {due:%d/%m})" if due else ""
            amount = f" USD {ev.data['amount_pending']}" if ev.data.get("amount_pending") else ""
            self.alerts.alert(stone["id"], "invoice_due", f"Nivoda pide pagar {doc}{amount}{when}.")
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
        """Solo cambia la guía si la vieja es la guía FedEx de la piedra.

        Nivoda también cambia códigos del tramo a Amsterdam (Malca-Amit/Ferrari): esos
        se registran en el historial sin tocar tracking_number.
        """
        old, new = ev.data["old_tracking"], ev.data["tracking"]
        stone = (self.repo.find_stone("tracking_number", old)
                 or self.resolve({k: v for k, v in ev.data.items() if k in ("order", "cert")})
                 or self.repo.find_stone("tracking_number", new))
        if stone is None:
            raise StoneNotFound(f"no encontré la piedra con la guía {old}")
        extra = {"tracking_number": new} if stone.get("tracking_number") == old else {}
        return [self.transition(stone, ev, extra)]

    def _hub(self, ev: Event, desc: str) -> list[dict]:
        stone = self._require_stone(ev)
        extra = {}
        if not stone.get("tracking_number"):  # aún sin guía FedEx: es lo más reciente que sabemos
            extra = {"last_scan_desc": desc, "last_scan_location": "Amsterdam, NL", "last_scan_at": ev.occurred_at}
        return [self.transition(stone, ev, extra)]

    def _on_hub_shipped(self, ev: Event) -> list[dict]:
        carrier = ev.data.get("carrier") or "transportista"
        return self._hub(ev, f"En camino a la oficina de Nivoda ({carrier} {ev.data.get('hub_tracking')})")

    def _on_hub_arrived(self, ev: Event) -> list[dict]:
        return self._hub(ev, "En la oficina de Nivoda en Amsterdam")

    def _stones_for_trackings(self, ev: Event) -> list[dict]:
        stones = [s for t in ev.data.get("trackings", []) if (s := self.repo.find_stone("tracking_number", t))]
        if not stones:
            raise StoneNotFound(f"ninguna guía conocida en {ev.data.get('trackings')}")
        return stones

    def _on_commercial_invoice(self, ev: Event) -> list[dict]:
        """Datos de la factura comercial NL-MX: número, fecha, valor y país de origen (carta Art. 54).

        Llena solo campos vacíos; si difieren de lo ya guardado o del pedido, deja aviso.
        """
        from valac_imports.documents.commercial_invoice import hs_matches_origin

        d = ev.data
        stone = next((s for t in d.get("trackings", []) if (s := self.repo.find_stone("tracking_number", t))), None)
        if stone is None:
            log.info("factura comercial %s sin guía conocida %s", d.get("number"), d.get("trackings"))
            return []
        new = {"commercial_invoice": d["number"], "invoice_date": d.get("invoice_date"),
               "commercial_value_usd": d.get("value"), "country_origin": d.get("country")}
        extra = {k: v for k, v in new.items() if v is not None and stone.get(k) is None}
        warnings = list(stone.get("warnings") or [])
        for k, v in new.items():
            if v is not None and stone.get(k) is not None and stone[k] != v:
                warnings.append(f"factura comercial {d['number']}: {k} {v} ≠ {stone[k]} (revisar)")
        if d.get("value") is not None and stone.get("price_usd") is not None and d["value"] != stone["price_usd"]:
            warnings.append(f"valor factura comercial USD {d['value']} ≠ precio Nivoda USD {stone['price_usd']}")
        if d.get("carat") is not None and stone.get("carat") is not None and d["carat"] != stone["carat"]:
            warnings.append(f"factura comercial dice {d['carat']} ct, el pedido {stone['carat']} ct")
        if stone.get("origin") and d.get("hs_code") and not hs_matches_origin(d["hs_code"], stone["origin"]):
            warnings.append(f"fracción {d['hs_code']} de la factura comercial no corresponde a origen {stone['origin']}")
        warnings = list(dict.fromkeys(warnings))
        if warnings != list(stone.get("warnings") or []):
            extra["warnings"] = warnings
        return [self.transition(stone, ev, extra)]

    def _on_fedex_request(self, ev: Event) -> list[dict]:
        out = []
        for stone in self._stones_for_trackings(ev):
            if not ev.data.get("needs_action", True):
                # Acuse o aviso informativo: solo historial y el hilo, sin alerta.
                out.append(self.transition(stone, ev, {"fedex_thread_id": ev.data.get("thread_id")}))
                continue
            if ev.data.get("external_agent"):
                reason = "FedEx propone agente externo: decide tú (no generar cartas)"
            else:
                first = ev.data.get("request_line") or next(
                    (ln for ln in ev.data["text"].splitlines() if ln.strip()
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
            extra = {"fedex_thread_id": ev.data.get("thread_id")}
            if stone.get("action_required") and stone["status"] not in S.ACTION_STATES:
                # Gil respondió en el hilo después del requerimiento de FedEx.
                extra.update(action_required=False, action_reason=None)
            out.append(self.transition(stone, ev, extra))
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
