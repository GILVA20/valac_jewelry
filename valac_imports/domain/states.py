"""Máquina de estados por diamante (arquitectura §4).

Toda transición pasa por TRANSITIONS. Un evento sin transición válida se
registra en stone_events y no cambia el estado.
"""
from __future__ import annotations

# 11 estados del flujo principal
ORDERED = "ORDERED"
PAID = "PAID"
SHIPPED = "SHIPPED"
IN_TRANSIT = "IN_TRANSIT"
AT_CUSTOMS = "AT_CUSTOMS"
DOCS_PENDING = "DOCS_PENDING"
DOCS_SENT = "DOCS_SENT"
CUSTOMS_HOLD = "CUSTOMS_HOLD"
RELEASED = "RELEASED"
OUT_FOR_DELIVERY = "OUT_FOR_DELIVERY"
DELIVERED = "DELIVERED"
# Laterales
QC_PENDING = "QC_PENDING"
CANCELLED = "CANCELLED"

ALL_STATES = (
    ORDERED, PAID, SHIPPED, IN_TRANSIT, AT_CUSTOMS, DOCS_PENDING, DOCS_SENT,
    CUSTOMS_HOLD, RELEASED, OUT_FOR_DELIVERY, DELIVERED, QC_PENDING, CANCELLED,
)
FINAL_STATES = frozenset({DELIVERED, CANCELLED})
ACTION_STATES = frozenset({AT_CUSTOMS, CUSTOMS_HOLD, DOCS_PENDING, QC_PENDING})
# Piedras que FedEx debe consultar
TRACKABLE_STATES = frozenset({
    SHIPPED, IN_TRANSIT, AT_CUSTOMS, DOCS_PENDING, DOCS_SENT, CUSTOMS_HOLD,
    RELEASED, OUT_FOR_DELIVERY,
})
FAST_POLL_STATES = frozenset({AT_CUSTOMS, DOCS_PENDING, DOCS_SENT, CUSTOMS_HOLD, RELEASED, OUT_FOR_DELIVERY})

# Eventos
ORDER_CREATED = "ORDER_CREATED"
PROFORMA_ISSUED = "PROFORMA_ISSUED"
PAYMENT_REMINDER = "PAYMENT_REMINDER"
INVOICE_ISSUED = "INVOICE_ISSUED"
INVOICE_PAID = "INVOICE_PAID"
QC_ACTION = "QC_ACTION"
QC_RESOLVED = "QC_RESOLVED"  # manual: Gil ya confirmó con Nivoda
SHIPPED_EVT = "SHIPPED"
TRACKING_CHANGED = "TRACKING_CHANGED"
FEDEX_REQUEST = "FEDEX_REQUEST"
PAYMENT_SENT = "PAYMENT_SENT"
PAYMENT_CONFIRMED = "PAYMENT_CONFIRMED"  # "Pedido de Nivoda: Pago recibido"
HUB_SHIPPED = "HUB_SHIPPED"  # tramo proveedor → oficina Nivoda Amsterdam (no es guía FedEx)
HUB_ARRIVED = "HUB_ARRIVED"  # llegó a la oficina de Amsterdam
COMMERCIAL_INVOICE = "COMMERCIAL_INVOICE"  # datos de la factura comercial NL-MX (carta Art. 54)
DOCS_SENT_EVT = "DOCS_SENT"
ORDER_CANCELLED = "ORDER_CANCELLED"
PACKAGE_INCOMPLETE = "PACKAGE_INCOMPLETE"
PACKAGE_COMPLETE = "PACKAGE_COMPLETE"
# Eventos FedEx (salen de fedex_rules)
FX_IN_TRANSIT = "FX_IN_TRANSIT"
FX_AT_CUSTOMS = "FX_AT_CUSTOMS"
FX_CUSTOMS_HOLD = "FX_CUSTOMS_HOLD"
FX_RELEASED = "FX_RELEASED"
FX_OUT_FOR_DELIVERY = "FX_OUT_FOR_DELIVERY"
FX_DELIVERED = "FX_DELIVERED"
FX_UNMAPPED = "FX_UNMAPPED"  # scan que no cae en ninguna regla: solo se registra

# Orden del flujo para "solo avanzan". DOCS_PENDING está al nivel de AT_CUSTOMS.
_RANK = {
    ORDERED: 0, PAID: 1, SHIPPED: 2, IN_TRANSIT: 3, AT_CUSTOMS: 4,
    DOCS_PENDING: 4, DOCS_SENT: 5, RELEASED: 6, OUT_FOR_DELIVERY: 7, DELIVERED: 8,
}
_FEDEX_TARGETS = {
    FX_IN_TRANSIT: IN_TRANSIT,
    FX_AT_CUSTOMS: AT_CUSTOMS,
    FX_RELEASED: RELEASED,
    FX_OUT_FOR_DELIVERY: OUT_FOR_DELIVERY,
    FX_DELIVERED: DELIVERED,
}


def _build_transitions() -> dict[tuple[str, str], str]:
    t: dict[tuple[str, str], str] = {
        (ORDERED, INVOICE_PAID): PAID,
        (ORDERED, PAYMENT_CONFIRMED): PAID,
        (QC_PENDING, PAYMENT_CONFIRMED): PAID,
        (ORDERED, SHIPPED_EVT): SHIPPED,
        (PAID, SHIPPED_EVT): SHIPPED,
        (ORDERED, QC_ACTION): QC_PENDING,
        (PAID, QC_ACTION): QC_PENDING,
        (QC_PENDING, INVOICE_PAID): PAID,
        (QC_PENDING, SHIPPED_EVT): SHIPPED,
        # QC_RESOLVED regresa al estado previo; el engine lo resuelve con el historial.
        (AT_CUSTOMS, PACKAGE_INCOMPLETE): DOCS_PENDING,
        (DOCS_PENDING, PACKAGE_COMPLETE): AT_CUSTOMS,
        (AT_CUSTOMS, DOCS_SENT_EVT): DOCS_SENT,
        (DOCS_PENDING, DOCS_SENT_EVT): DOCS_SENT,
        (CUSTOMS_HOLD, DOCS_SENT_EVT): DOCS_SENT,
        # Excepción "solo avanzan": FedEx puede retener antes de que mandes nada.
        (IN_TRANSIT, FX_CUSTOMS_HOLD): CUSTOMS_HOLD,
        (AT_CUSTOMS, FX_CUSTOMS_HOLD): CUSTOMS_HOLD,
        (DOCS_PENDING, FX_CUSTOMS_HOLD): CUSTOMS_HOLD,
        (DOCS_SENT, FX_CUSTOMS_HOLD): CUSTOMS_HOLD,
        # FedEx a veces marca "release - Import" y después "Clearance delay" (caso real guía 385056996446).
        (RELEASED, FX_CUSTOMS_HOLD): CUSTOMS_HOLD,
        (CUSTOMS_HOLD, FX_RELEASED): RELEASED,
        (CUSTOMS_HOLD, FX_OUT_FOR_DELIVERY): OUT_FOR_DELIVERY,
        (CUSTOMS_HOLD, FX_DELIVERED): DELIVERED,
    }
    # Scans de FedEx: solo hacia adelante desde SHIPPED en adelante.
    for event, target in _FEDEX_TARGETS.items():
        for state, rank in _RANK.items():
            if rank >= _RANK[SHIPPED] and rank < _RANK[target]:
                t.setdefault((state, event), target)
    for state in ALL_STATES:
        if state not in FINAL_STATES:
            t[(state, ORDER_CANCELLED)] = CANCELLED
    return t


TRANSITIONS: dict[tuple[str, str], str] = _build_transitions()

# Motivo corto para el dashboard al entrar a un estado con acción.
STATE_ACTION_REASON = {
    AT_CUSTOMS: "Enviar documentos a FedEx",
    CUSTOMS_HOLD: "FedEx retuvo el envío en aduana",
    DOCS_PENDING: "Faltan documentos",
    QC_PENDING: "Nivoda pide confirmar control de calidad",
}


def next_state(current: str, event_type: str) -> str | None:
    """Estado destino, o None si el evento no tiene transición válida."""
    return TRANSITIONS.get((current, event_type))


def rank(state: str) -> int | None:
    return _RANK.get(state)
