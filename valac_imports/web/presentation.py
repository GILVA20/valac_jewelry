"""Fechas y datos visuales del dashboard; solo usa evidencia del historial."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from valac_imports.domain import states as S

STAGES = (
    ("Compra", {S.ORDER_CREATED}, {S.ORDERED}),
    ("Pago", {S.INVOICE_PAID, S.PAYMENT_CONFIRMED}, {S.PAID}),
    ("Envío", {S.SHIPPED_EVT}, {S.SHIPPED}),
    ("Aduana", {S.FX_AT_CUSTOMS}, {S.AT_CUSTOMS}),
    ("Liberado", {S.FX_RELEASED}, {S.RELEASED}),
    ("Reparto", {S.FX_OUT_FOR_DELIVERY}, {S.OUT_FOR_DELIVERY}),
    ("Entregado", {S.FX_DELIVERED}, {S.DELIVERED}),
)
DOCUMENT_LABELS = {
    "nivoda_invoice": "Factura Nivoda", "commercial_invoice": "Factura comercial",
    "proforma": "Proforma", "certificate": "Certificado", "payment_receipt": "Comprobante",
    "art54_letter": "Carta Art. 54", "zip_package": "Paquete .zip",
}


def event_time(event: dict) -> datetime | None:
    return event.get("occurred_at")


def purchase_time(events: list[dict]) -> datetime | None:
    dates = [at for event in events
             if event.get("event_type") == S.ORDER_CREATED and (at := event_time(event))]
    return min(dates) if dates else None


def shipment_timeline(events: list[dict], tz: ZoneInfo) -> list[dict]:
    result = []
    for label, types, targets in STAGES:
        dates = [at for event in events
                 if (event.get("event_type") in types or event.get("to_status") in targets)
                 and (at := event_time(event))]
        result.append({"label": label, "at": min(dates).astimezone(tz) if dates else None})
    return result


def latest_documents(documents: list[dict]) -> dict[str, dict]:
    result = {}
    for doc in sorted(documents, key=lambda d: d["created_at"]):
        result[doc["kind"]] = doc
    return result


def dashboard_data(stones: list[dict], histories: dict[str, list[dict]], *,
                   now: datetime, timezone_name: str, period: str = "30d",
                   month: str = "", status: str = "", origin: str = "") -> dict:
    tz = ZoneInfo(timezone_name)
    today = now.astimezone(tz).date()
    start = end = None
    if month:
        try:
            start = datetime.strptime(month, "%Y-%m").date().replace(day=1)
        except ValueError as exc:
            raise ValueError("Mes inválido; usa AAAA-MM") from exc
        end = (start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        period_label = f"Mes {month}"
    elif period in ("30d", "90d"):
        start, end = today - timedelta(days=int(period[:-1]) - 1), today
        period_label = f"Últimos {period[:-1]} días"
    elif period == "all":
        period_label = "Todo el historial"
    else:
        raise ValueError("Periodo inválido")
    if status and status not in S.ALL_STATES:
        raise ValueError("Estado inválido")
    if origin and origin not in ("natural", "lab_grown"):
        raise ValueError("Origen inválido")

    purchases = {s["id"]: purchase_time(histories[s["id"]]) for s in stones}

    def in_period(stone: dict) -> bool:
        at = purchases[stone["id"]]
        return start is None or (at is not None and start <= at.astimezone(tz).date() <= end)

    filtered = [s for s in stones if in_period(s)
                and (not status or s["status"] == status)
                and (not origin or s.get("origin") == origin)]
    filtered.sort(key=lambda s: (
        0 if s.get("action_required") else (2 if s["status"] in S.FINAL_STATES else 1),
        -(s.get("status_changed_at") or now).timestamp(),
    ))
    counts = Counter(s["status"] for s in filtered)
    activity: Counter = Counter()
    for stone in filtered:
        for event in histories[stone["id"]]:
            at = event_time(event)
            if at and (event.get("to_status") or event.get("event_type") == S.ORDER_CREATED):
                day = at.astimezone(tz).date()
                if start is None or start <= day <= end:
                    activity[day] += 1
    chart_start = start or min(activity, default=today)
    chart_end = end or max(activity, default=today)
    peak = max(activity.values(), default=1)
    days = []
    for offset in range((chart_end - chart_start).days + 1):
        day = chart_start + timedelta(days=offset)
        count = activity[day]
        days.append({"date": day, "count": count, "height": count * 100 // peak})
    return {
        "stones": filtered, "period_label": period_label,
        "purchases": {sid: at.astimezone(tz) if at else None for sid, at in purchases.items()},
        "timelines": {s["id"]: shipment_timeline(histories[s["id"]], tz) for s in filtered},
        "counters": {
            "action": sum(bool(s.get("action_required")) for s in filtered),
            "transit": sum(s["status"] in S.TRACKABLE_STATES and not s.get("action_required") for s in filtered),
            "delivered": counts[S.DELIVERED],
        },
        "status_counts": [(state, counts[state]) for state in S.ALL_STATES if counts[state]],
        "activity": days, "activity_total": sum(activity.values()),
        "outside_action": sum(bool(s.get("action_required")) and not in_period(s) for s in stones),
    }
