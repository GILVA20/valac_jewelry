"""daily_digest (8:30) y recordatorios diarios (arquitectura §10.3)."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta

from valac_imports.domain import states as S
from valac_imports.domain.rules import value_limit_warning
from valac_imports.domain.models import to_decimal
from valac_imports.integrations.repository import Repository
from valac_imports.jobs.engine import days_in_state

HOLD_REMINDER_AFTER = timedelta(hours=48)


def _label(s: dict) -> str:
    return s.get("tracking_number") or s["nivoda_order"]


def digest_text(stones: list[dict], now: datetime) -> str:
    active = [s for s in stones if s["status"] not in S.FINAL_STATES]
    by_status = Counter(s["status"] for s in active)
    delivered_month = sum(1 for s in stones if s["status"] == S.DELIVERED
                          and s.get("status_changed_at") and s["status_changed_at"].strftime("%Y-%m") == now.strftime("%Y-%m"))
    lines = [f"Activas: {len(active)} · Entregadas este mes: {delivered_month}"]
    if by_status:
        lines.append(" · ".join(f"{k} {v}" for k, v in sorted(by_status.items())))
    actions = [s for s in active if s.get("action_required")]
    if actions:
        lines.append("Requieren acción:")
        lines += [f"- {_label(s)}: {s.get('action_reason')}" for s in actions]
    customs = [s for s in active if s["status"] in (S.AT_CUSTOMS, S.DOCS_PENDING, S.DOCS_SENT, S.CUSTOMS_HOLD)]
    if customs:
        lines.append("En aduana:")
        lines += [f"- {_label(s)}: {s['status']} día {days_in_state(s, now) + 1}" for s in customs]
    if not active:
        lines.append("Sin piedras activas.")
    return "\n".join(lines)


def daily_digest(repo: Repository, notifier, now: datetime, simplified_limit: str | None = None) -> str:
    stones = repo.list_stones()
    text = digest_text(stones, now)
    notifier.alert(None, f"daily_digest:{now.date().isoformat()}", text, title="Resumen VALAC imports")
    for s in stones:
        if s["status"] == S.CUSTOMS_HOLD and s.get("status_changed_at") and now - s["status_changed_at"] >= HOLD_REMINDER_AFTER:
            day = days_in_state(s, now) + 1
            notifier.alert(s["id"], f"hold_reminder:{now.date().isoformat()}",
                           f"{_label(s)}: día {day} en aduana; el almacenaje ya corre.", priority="high")
        if s["status"] in (S.ORDERED, S.QC_PENDING) and s.get("invoice_due_date"):
            if s["invoice_due_date"] - now.date() <= timedelta(days=2):
                notifier.alert(s["id"], "invoice_due",
                               f"{s.get('nivoda_invoice') or s['nivoda_order']} vence el {s['invoice_due_date']:%d/%m}.")
        if s["status"] not in S.FINAL_STATES:
            warning = value_limit_warning(s, to_decimal(simplified_limit) if simplified_limit else None)
            if warning:
                notifier.alert(s["id"], "value_limit", f"{_label(s)}: {warning}")
    return text
