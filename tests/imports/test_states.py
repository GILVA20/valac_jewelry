import pytest

from valac_imports.domain import states as S


@pytest.mark.parametrize("current,event,expected", [
    (S.ORDERED, S.INVOICE_PAID, S.PAID),
    (S.PAID, S.SHIPPED_EVT, S.SHIPPED),
    (S.ORDERED, S.SHIPPED_EVT, S.SHIPPED),
    (S.PAID, S.QC_ACTION, S.QC_PENDING),
    (S.QC_PENDING, S.SHIPPED_EVT, S.SHIPPED),
    (S.SHIPPED, S.FX_IN_TRANSIT, S.IN_TRANSIT),
    (S.SHIPPED, S.FX_AT_CUSTOMS, S.AT_CUSTOMS),
    (S.IN_TRANSIT, S.FX_AT_CUSTOMS, S.AT_CUSTOMS),
    (S.AT_CUSTOMS, S.PACKAGE_INCOMPLETE, S.DOCS_PENDING),
    (S.DOCS_PENDING, S.PACKAGE_COMPLETE, S.AT_CUSTOMS),
    (S.AT_CUSTOMS, S.DOCS_SENT_EVT, S.DOCS_SENT),
    (S.DOCS_SENT, S.FX_RELEASED, S.RELEASED),
    (S.RELEASED, S.FX_OUT_FOR_DELIVERY, S.OUT_FOR_DELIVERY),
    (S.OUT_FOR_DELIVERY, S.FX_DELIVERED, S.DELIVERED),
    (S.IN_TRANSIT, S.FX_DELIVERED, S.DELIVERED),  # scans saltados
    # Excepción: CUSTOMS_HOLD desde IN_TRANSIT, AT_CUSTOMS o DOCS_SENT
    (S.IN_TRANSIT, S.FX_CUSTOMS_HOLD, S.CUSTOMS_HOLD),
    (S.AT_CUSTOMS, S.FX_CUSTOMS_HOLD, S.CUSTOMS_HOLD),
    (S.DOCS_SENT, S.FX_CUSTOMS_HOLD, S.CUSTOMS_HOLD),
    (S.CUSTOMS_HOLD, S.DOCS_SENT_EVT, S.DOCS_SENT),
    (S.CUSTOMS_HOLD, S.FX_RELEASED, S.RELEASED),
    (S.SHIPPED, S.ORDER_CANCELLED, S.CANCELLED),
])
def test_valid_transitions(current, event, expected):
    assert S.next_state(current, event) == expected


@pytest.mark.parametrize("current,event", [
    (S.RELEASED, S.FX_IN_TRANSIT),        # scan tardío no regresa
    (S.RELEASED, S.FX_AT_CUSTOMS),
    (S.DELIVERED, S.FX_OUT_FOR_DELIVERY),
    (S.DOCS_SENT, S.FX_AT_CUSTOMS),
    (S.OUT_FOR_DELIVERY, S.FX_CUSTOMS_HOLD),  # hold solo hasta liberar en definitiva
    (S.ORDERED, S.FX_IN_TRANSIT),         # FedEx no aplica sin envío
    (S.SHIPPED, S.DOCS_SENT_EVT),         # no hay docs antes de aduana
    (S.CUSTOMS_HOLD, S.FX_AT_CUSTOMS),
    (S.DELIVERED, S.ORDER_CANCELLED),
    (S.PAID, S.INVOICE_PAID),
])
def test_invalid_transitions_do_not_change_state(current, event):
    assert S.next_state(current, event) is None


def test_fedex_events_never_go_backwards():
    for (current, event), target in S.TRANSITIONS.items():
        if event.startswith("FX_") and event != S.FX_CUSTOMS_HOLD and current != S.CUSTOMS_HOLD:
            assert S.rank(target) > S.rank(current), (current, event, target)


def test_every_action_state_has_reason():
    assert S.ACTION_STATES <= set(S.STATE_ACTION_REASON)
