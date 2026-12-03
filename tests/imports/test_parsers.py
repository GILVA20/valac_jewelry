import json
from datetime import date
from decimal import Decimal

import pytest

from valac_imports.domain import states as S
from valac_imports.parsers.base import NotSupportedYet, ParseError, find_parser

from .conftest import FIXTURES, all_fixtures, load_fixture


@pytest.mark.parametrize("path", all_fixtures(), ids=lambda p: f"{p.parent.name}/{p.stem}")
def test_each_fixture_routes_to_its_parser(path):
    email = load_fixture(path)
    parser = find_parser(email)
    assert parser is not None and parser.name == path.parent.name
    if json.loads(path.read_text(encoding="utf-8")).get("_expect_error"):
        with pytest.raises(ParseError):
            parser.parse(email)
    else:
        assert parser.parse(email)


def _parse(parser_dir, name):
    email = load_fixture(FIXTURES / parser_dir / name)
    return find_parser(email).parse(email)


def test_nivoda_order_natural():
    (ev,) = _parse("nivoda_order", "natural_oval_synthetic.json")
    d = ev.data
    assert ev.type == S.ORDER_CREATED
    assert d["order"] == "NIV-2611-17472631-1"
    assert (d["shape"], d["carat"], d["color"], d["clarity"]) == ("Oval", Decimal("0.80"), "G", "VS2")
    assert (d["lab"], d["cert"], d["origin"], d["hs_code"]) == ("GIA", "2567717179", "natural", "7102.39.01")
    assert (d["price_usd"], d["shipping_usd"], d["invoice_total"]) == (
        Decimal("1164.50"), Decimal("24.99"), Decimal("1189.49"))
    assert d["warnings"] == []


def test_nivoda_order_lab_grown():
    (ev,) = _parse("nivoda_order", "lab_princess_synthetic.json")
    assert (ev.data["cert"], ev.data["origin"], ev.data["hs_code"]) == ("LG844648782", "lab_grown", "7104.91.01")


def test_nivoda_order_missing_total_raises():
    with pytest.raises(ParseError, match="total"):
        _parse("nivoda_order", "error_missing_total_synthetic.json")


def test_igi_without_lg_prefix_does_not_guess_origin():
    from valac_imports.parsers.nivoda_order import origin_from_cert

    assert origin_from_cert("IGI", "123456789") is None


def test_proforma():
    (ev,) = _parse("nivoda_proforma", "natural_oval_synthetic.json")
    assert (ev.type, ev.data["proforma"], ev.data["amount"]) == (S.PROFORMA_ISSUED, "PF-17472631", Decimal("1189.49"))


def test_invoice_paid_and_issued():
    (paid,) = _parse("nivoda_invoice", "paid_natural_oval_synthetic.json")
    assert (paid.type, paid.data["invoice"], paid.data["invoice_date"]) == (
        S.INVOICE_PAID, "NL-306195041", date(2026, 11, 20))
    # el cuerpo real no trae pedido ni monto: salen del PDF adjunto
    assert (paid.data["order"], paid.data["cert"], paid.data["amount"]) == (
        "NIV-2611-17472631-1", "2567717179", Decimal("1189.49"))
    (issued,) = _parse("nivoda_invoice", "issued_lab_princess_synthetic.json")
    assert issued.type == S.INVOICE_ISSUED and issued.data["due_date"] == date(2026, 11, 30)


def test_invoice_without_pdf_has_no_link_and_no_amount():
    from dataclasses import replace

    email = load_fixture(FIXTURES / "nivoda_invoice" / "paid_natural_oval_synthetic.json")
    (ev,) = find_parser(email).parse(replace(email, attachments=()))
    assert ev.type == S.INVOICE_PAID
    assert (ev.data["order"], ev.data["cert"], ev.data["amount"]) == (None, None, None)


def test_pay_reminder():
    (ev,) = _parse("nivoda_pay_reminder", "lab_princess_synthetic.json")
    assert (ev.data["invoice"], ev.data["amount_pending"], ev.data["due_date"]) == (
        "NL-306195975", Decimal("666.99"), date(2026, 11, 30))


def test_qc():
    (ev,) = _parse("nivoda_qc", "lab_round_synthetic.json")
    assert (ev.type, ev.data["cert"], ev.data["order"]) == (S.QC_ACTION, "LG847630089", "NIV-2611-17490001-1")


def test_shipping_parsers():
    (direct,) = _parse("nivoda_ship_direct", "natural_oval_synthetic.json")
    assert (direct.data["tracking"], direct.data["order"], direct.data["ship_date"]) == (
        "385527340823", "NIV-2611-17472631-1", date(2026, 11, 30))
    (update,) = _parse("nivoda_ship_update", "lab_princess_synthetic.json")
    assert update.data["tracking"] == "385753121814"
    (change,) = _parse("nivoda_tracking_change", "lab_round_synthetic.json")
    assert (change.data["old_tracking"], change.data["tracking"]) == ("72490807780", "22348922")


def test_fedex_reply_strips_quoted_text():
    (ev,) = _parse("fedex_reply", "request_payment_proof_synthetic.json")
    assert ev.data["trackings"] == ["385527340823"]
    assert "comprobante de pago" in ev.data["text"] and "Adjunto documentos" not in ev.data["text"]
    assert ev.data["external_agent"] is False


def test_fedex_reply_detects_external_agent():
    (ev,) = _parse("fedex_reply", "external_agent_synthetic.json")
    assert ev.data["external_agent"] is True


def test_own_docs_sent_requires_sent_label_and_attachment():
    email = load_fixture(FIXTURES / "own_docs_sent" / "sent_natural_oval_synthetic.json")
    from dataclasses import replace

    assert find_parser(replace(email, label_ids=("INBOX",))) is None
    assert find_parser(replace(email, attachments=())) is None


def test_bbva_is_a_stub():
    from dataclasses import replace

    email = load_fixture(FIXTURES / "nivoda_qc" / "lab_round_synthetic.json")
    email = replace(email, sender="BBVA <notificaciones@bbva.mx>", subject="Transferencia")
    parser = find_parser(email)
    assert parser.name == "bbva_transfer"
    with pytest.raises(NotSupportedYet):
        parser.parse(email)


def test_unknown_nivoda_email_has_no_parser():
    from dataclasses import replace

    email = load_fixture(FIXTURES / "nivoda_qc" / "lab_round_synthetic.json")
    assert find_parser(replace(email, subject="Novedades de Nivoda")) is None
