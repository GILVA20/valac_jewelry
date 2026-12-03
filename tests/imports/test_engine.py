from dataclasses import replace
from datetime import datetime, timezone

import pytest

from valac_imports.domain import states as S
from valac_imports.domain.models import Event
from valac_imports.integrations.repository import InMemoryRepo
from valac_imports.jobs.engine import CollectingAlerts, Engine
from valac_imports.scripts.fixtures import load_dir

from .conftest import FIXTURES, load_fixture


@pytest.fixture
def engine():
    return Engine(InMemoryRepo(), CollectingAlerts(), customs_port="Toluca")


def _backfill(engine):
    return [engine.process_email(e) for e in load_dir(FIXTURES)]


def test_backfill_reconstructs_november_stones(engine):
    _backfill(engine)
    repo = engine.repo
    oval = repo.find_stone("nivoda_order", "NIV-2611-17472631-1")
    assert oval["status"] == S.SHIPPED
    assert (oval["tracking_number"], oval["nivoda_invoice"], oval["proforma"]) == (
        "385527340823", "NL-306195041", "PF-17472631")
    assert oval["action_required"] and "comprobante de pago" in oval["action_reason"]
    princess = repo.find_stone("nivoda_order", "NIV-2611-17480012-1")
    assert (princess["status"], princess["tracking_number"]) == (S.SHIPPED, "385753121814")
    assert "agente externo" in princess["action_reason"]
    round_ = repo.find_stone("cert_number", "LG847630089")
    assert (round_["status"], round_["tracking_number"]) == (S.SHIPPED, "22348922")
    # cambio de guía: la anterior queda en stone_events
    assert any(e["payload"].get("old_tracking") == "72490807780" for e in repo.list_events(round_["id"]))
    # QC pasó por QC_PENDING antes de SHIPPED
    assert [e["to_status"] for e in repo.list_events(round_["id"]) if e["to_status"]] == [
        S.ORDERED, S.PAID, S.QC_PENDING, S.SHIPPED]
    errors = repo.list_processed("error")
    assert sorted(p["gmail_message_id"] for p in errors) == ["syn-inv-orphan", "syn-order-broken"]


def test_backfill_is_idempotent(engine):
    _backfill(engine)
    snapshot = (len(engine.repo.events), len(engine.repo.stones), len(engine.alerts.sent))
    second = _backfill(engine)
    assert {r.result for r in second} == {"skipped"}
    assert (len(engine.repo.events), len(engine.repo.stones), len(engine.alerts.sent)) == snapshot


def test_parse_error_alerts_review(engine):
    email = load_fixture(FIXTURES / "nivoda_order" / "error_missing_total_synthetic.json")
    res = engine.process_email(email)
    assert res.result == "error"
    assert engine.alerts.sent[0][1].startswith("revisar_correo:")
    assert engine.repo.list_stones() == []


def test_unknown_email_is_ignored(engine):
    email = load_fixture(FIXTURES / "nivoda_qc" / "lab_round_synthetic.json")
    res = engine.process_email(replace(email, message_id="x1", subject="Newsletter Nivoda"))
    assert res.result == "ignored"
    assert engine.repo.list_processed("ignored")[0]["gmail_message_id"] == "x1"


def test_shipping_before_order_is_an_error_not_a_guess(engine):
    email = load_fixture(FIXTURES / "nivoda_ship_direct" / "natural_oval_synthetic.json")
    assert engine.process_email(email).result == "error"
    assert engine.repo.list_stones() == []


def test_invalid_event_is_recorded_without_changing_state(engine):
    _backfill(engine)
    oval = engine.repo.find_stone("nivoda_order", "NIV-2611-17472631-1")
    ev = Event(S.FX_RELEASED, "fedex_api", "late-1", datetime(2026, 12, 1, tzinfo=timezone.utc))
    engine.transition(engine.repo.get_stone(oval["id"]), replace(ev, type=S.ORDER_CREATED))
    after = engine.repo.get_stone(oval["id"])
    assert after["status"] == S.SHIPPED
    assert engine.repo.list_events(oval["id"])[-1]["to_status"] is None


def test_qc_resolved_returns_to_previous_state(engine):
    for name in ("lab_round_synthetic.json",):
        engine.process_email(load_fixture(FIXTURES / "nivoda_order" / name))
    engine.process_email(load_fixture(FIXTURES / "nivoda_invoice" / "paid_lab_round_synthetic.json"))
    engine.process_email(load_fixture(FIXTURES / "nivoda_qc" / "lab_round_synthetic.json"))
    stone = engine.repo.find_stone("cert_number", "LG847630089")
    assert stone["status"] == S.QC_PENDING and stone["action_required"]
    (after,) = engine.apply(Event(S.QC_RESOLVED, "manual", "qc-ok", None, {"cert": "LG847630089"}))
    assert after["status"] == S.PAID and not after["action_required"]


def test_invoice_conflict_is_an_error(engine):
    engine.process_email(load_fixture(FIXTURES / "nivoda_order" / "natural_oval_synthetic.json"))
    engine.process_email(load_fixture(FIXTURES / "nivoda_invoice" / "paid_natural_oval_synthetic.json"))
    email = load_fixture(FIXTURES / "nivoda_invoice" / "paid_natural_oval_synthetic.json")
    other = replace(email, message_id="dup", subject="Factura NL-999999999 de Nivoda")
    assert engine.process_email(other).result == "error"


def test_real_invoice_email_downloads_pdf_once_and_links_stone(tmp_path):
    """Como en Gmail: el adjunto llega sin bytes; se baja, se lee el pedido del PDF y se guarda."""
    from valac_imports.documents.intake import DocumentService
    from valac_imports.integrations.storage import LocalStorage

    repo = InMemoryRepo()
    docs = DocumentService(repo, LocalStorage(tmp_path))
    engine = Engine(repo, CollectingAlerts(), customs_port="Toluca", documents=docs)
    engine.process_email(load_fixture(FIXTURES / "nivoda_order" / "natural_oval_synthetic.json"))
    email = load_fixture(FIXTURES / "nivoda_invoice" / "paid_natural_oval_synthetic.json")
    pdf = email.attachments[0].data
    gmail_like = replace(email, attachments=(replace(email.attachments[0], data=None),))
    calls = []

    def fetch(message_id, attachment_id):
        calls.append((message_id, attachment_id))
        return pdf

    res = engine.process_email(gmail_like, fetch)
    assert res.result == "ok" and calls == [("syn-inv-oval-paid", "att-oval-inv")]
    stone = repo.find_stone("nivoda_order", "NIV-2611-17472631-1")
    assert (stone["status"], stone["nivoda_invoice"]) == (S.PAID, "NL-306195041")
    (doc,) = repo.list_documents(stone["id"])
    assert (doc["kind"], doc["filename"]) == ("nivoda_invoice", "NL-306195041.pdf")


def test_invoice_whose_pdf_has_no_order_is_review_error(engine):
    res = engine.process_email(load_fixture(FIXTURES / "nivoda_invoice" / "paid_orphan_error_synthetic.json"))
    assert res.result == "error" and "NL-306199999" in res.error
    assert engine.alerts.sent[-1][1] == "revisar_correo:syn-inv-orphan"
