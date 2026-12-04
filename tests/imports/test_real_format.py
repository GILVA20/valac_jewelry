"""Correos con el formato real de Nivoda/FedEx (nov–dic 2026, anonimizados)."""
import json
from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from valac_imports.domain import states as S
from valac_imports.integrations.repository import InMemoryRepo
from valac_imports.jobs.engine import CollectingAlerts, Engine
from valac_imports.parsers.base import find_parser, parse_date_dmy
from valac_imports.parsers.fedex_reply import FedexReplyParser
from valac_imports.scripts.fixtures import _attachment_bytes
from valac_imports.domain.models import Attachment, Email

FLOW = Path(__file__).parent / "fixtures_real" / "november_flow_realfmt.json"


def _emails() -> list[Email]:
    out = []
    for raw in json.loads(FLOW.read_text(encoding="utf-8"))["emails"]:
        atts = tuple(Attachment(a["filename"], "application/pdf", a.get("attachment_id"),
                                data=_attachment_bytes(a)) for a in raw.get("attachments", []))
        out.append(Email(raw["message_id"], raw["message_id"], raw["from"], raw["subject"],
                         datetime.fromisoformat(raw["date"]), raw["plaintextBody"], attachments=atts))
    return out


@pytest.fixture
def engine():
    eng = Engine(InMemoryRepo(), CollectingAlerts(), customs_port="Toluca")
    for email in _emails():
        res = eng.process_email(email)
        assert res.result == "ok", (email.subject, res.error)
    return eng


def _by_id(message_id):
    return next(e for e in _emails() if e.message_id == message_id)


@pytest.mark.parametrize("message_id,parser", [
    ("r01-prepay-oval", "nivoda_order"), ("r02-paid-oval", "nivoda_payment_received"),
    ("r03-unavailable-oval", "nivoda_unavailable"), ("r10-proforma-round", "nivoda_proforma"),
    ("r11-confirm-round", "nivoda_order"), ("r12-invoice-round", "nivoda_invoice"),
    ("r13-intl-round", "nivoda_ship_international"), ("r14-change-round", "nivoda_tracking_change"),
    ("r15-direct-round", "nivoda_ship_direct"), ("r16-update-round", "nivoda_ship_update"),
])
def test_real_subjects_route(message_id, parser):
    assert find_parser(_by_id(message_id)).name == parser


def test_proforma_pdf_creates_stone_with_origin_from_pdf():
    events = find_parser(_by_id("r10-proforma-round")).parse(_by_id("r10-proforma-round"))
    item, pf = events
    assert (item.type, pf.type) == (S.ORDER_CREATED, S.PROFORMA_ISSUED)
    d = item.data
    assert (d["order"], d["shape"], d["carat"], d["color"], d["clarity"]) == (
        "NIV-2611-12189431-1", "Round", Decimal("1.58"), "E", "VS1")
    assert (d["lab"], d["cert"], d["origin"], d["hs_code"]) == ("IGI", "LG847630089", "lab_grown", "7104.91.01")
    assert (d["price_usd"], d["shipping_usd"], d["invoice_total"]) == (
        Decimal("151.11"), Decimal("24.99"), Decimal("176.10"))
    assert (pf.data["proforma"], pf.data["amount"], pf.data["due_date"]) == (
        "PF-12189431", Decimal("176.10"), date(2026, 12, 1))


def test_prepay_request_and_fancy_color():
    (ev,) = find_parser(_by_id("r01-prepay-oval")).parse(_by_id("r01-prepay-oval"))
    assert (ev.data["order"], ev.data["price_usd"], ev.data["invoice_total"]) == (
        "NIV-2611-14767671-1", Decimal("985.40"), Decimal("1010.39"))
    fancy = _by_id("r01-prepay-oval")
    body = fancy.body.replace("Oval 0.90ct H SI2", "Oval 0.97ct Fancy Intense Green VS1").replace(
        "GIA 1569017498", "IGI LG789603906")
    (ev,) = find_parser(fancy).parse(replace(fancy, body=body))
    assert (ev.data["color"], ev.data["clarity"], ev.data["origin"]) == ("Fancy Intense Green", "VS1", "lab_grown")


def test_month_name_dates():
    assert parse_date_dmy("26 Nov 2026") == date(2026, 11, 26)


def test_real_flow_lab_round(engine):
    stone = engine.find_order("NIV-2611-12189431")
    assert stone["nivoda_order"] == "NIV-2611-12189431-1"
    assert (stone["proforma"], stone["nivoda_invoice"], stone["origin"]) == ("PF-12189431", "NL-306195975", "lab_grown")
    # El código de Malca-Amit (y su cambio) NO es guía FedEx: no reemplaza la guía final.
    assert stone["tracking_number"] == "385866802913"
    # "awaiting customs clearance" reenviado por Nivoda → en aduana, sin API de FedEx.
    assert stone["status"] == S.AT_CUSTOMS and stone["action_required"]
    assert "awaiting customs clearance" in stone["last_scan_desc"]
    path = [e["to_status"] for e in engine.repo.list_events(stone["id"]) if e["to_status"]]
    assert path == [S.ORDERED, S.PAID, S.SHIPPED, S.AT_CUSTOMS]
    hub = [e for e in engine.repo.list_events(stone["id"]) if e["event_type"] == S.HUB_SHIPPED]
    assert hub[0]["payload"]["carrier"] == "Malca-Amit"


def test_real_flow_unavailable_oval_is_cancelled(engine):
    stone = engine.find_order("NIV-2611-14767671-1")
    path = [e["to_status"] for e in engine.repo.list_events(stone["id"]) if e["to_status"]]
    assert path == [S.ORDERED, S.PAID, S.CANCELLED]


def test_hub_change_before_fedex_does_not_set_tracking():
    eng = Engine(InMemoryRepo(), CollectingAlerts(), customs_port="Toluca")
    for mid in ("r10-proforma-round", "r13-intl-round", "r14-change-round"):
        assert eng.process_email(_by_id(mid)).result == "ok"
    stone = eng.find_order("NIV-2611-12189431-1")
    assert stone["tracking_number"] is None
    assert "Malca-Amit 72490807780" in stone["last_scan_desc"]


def test_fedex_arrival_mail_moves_to_customs_and_flags_request():
    eng = Engine(InMemoryRepo(), CollectingAlerts(), customs_port="Toluca")
    stone = eng.repo.create_stone({"nivoda_order": "NIV-2611-15430711-1", "status": S.SHIPPED,
                                   "tracking_number": "385056996446"})
    email = Email("f1", "t-fx", "Agente FedEx <agente@fedex.com>", "FDX AWB R /// 385056996446",
                  datetime(2026, 11, 21, 17, tzinfo=timezone.utc),
                  "Buen día estimado cliente,\n\nEl motivo de correo es para notificarle el arribo de la guía a "
                  "Toluca, Debido al tipo de mercancía ... sujeta a la LFPIORPI (Ley Antilavado).\n\n"
                  "Favor de apoyarme con los siguientes documentos para proceder con su liberación\n  *   INE\n"
                  "  * CSF actualizada\n  *   Factura o comprobante de pago")
    assert isinstance(find_parser(email), FedexReplyParser)
    assert eng.process_email(email).result == "ok"
    after = eng.repo.get_stone(stone["id"])
    assert after["status"] == S.AT_CUSTOMS and after["action_required"]
    assert after["action_reason"] == ("FedEx pide: Favor de apoyarme con los siguientes documentos "
                                      "para proceder con su liberación")
    # Gil responde con adjuntos → DOCS_SENT y se limpia la acción.
    sent = Email("s1", "t-fx", "Yo <yo@example.com>", "Re: FDX AWB R /// 385056996446",
                 datetime(2026, 11, 21, 18, tzinfo=timezone.utc), "Adjunto documentos",
                 label_ids=("SENT",), attachments=(Attachment("docs.zip", "application/zip"),))
    assert eng.process_email(sent).result == "ok"
    after = eng.repo.get_stone(stone["id"])
    assert after["status"] == S.DOCS_SENT and not after["action_required"]


def test_later_fedex_reply_after_docs_sent_flags_again_then_clears():
    eng = Engine(InMemoryRepo(), CollectingAlerts(), customs_port="Toluca")
    stone = eng.repo.create_stone({"nivoda_order": "NIV-1-1-1", "status": S.DOCS_SENT, "tracking_number": "384986162778"})
    ask = Email("f2", "t2", "Agente <a@fedex.com>", "Re: 384986162778", datetime(2026, 11, 23, tzinfo=timezone.utc),
                "Buen día,\nNecesitamos la factura firmada.\n\nEl lun escribió:\n> anterior")
    eng.process_email(ask)
    assert eng.repo.get_stone(stone["id"])["action_reason"] == "FedEx pide: Necesitamos la factura firmada."
    reply = Email("s2", "t2", "Yo <yo@example.com>", "Re: 384986162778", datetime(2026, 11, 23, 2, tzinfo=timezone.utc),
                  "Adjunto", label_ids=("SENT",), attachments=(Attachment("factura.pdf", "application/pdf"),))
    eng.process_email(reply)
    assert not eng.repo.get_stone(stone["id"])["action_required"]


SIGNATURE = ("Quedo pendiente de sus comentarios u observaciones.\nSALUDOS.\nAgente FedEx\nSr Clearance Specialist\n"
             "Conforme al Art.15 de la Ley Aduanera el Recinto Fiscalizado permite el almacenamiento ... favor de ...")


@pytest.mark.parametrize("body,needs,external,arrival,line", [
    ("Buen día,\nConfirmo de recibido y comparto con el área correspondiente, gracias!\n" + SIGNATURE,
     False, False, False, None),
    ("Buen día,\nFavor de hacer caso omiso, yo le estaré dando seguimiento a su guía.\n" + SIGNATURE,
     False, False, False, None),
    ("Gracias por los documentos proporcionados. Ya se enviaron al agente aduanal para su revisión.\n"
     "Quedo atenta a tus comentarios.", False, False, False, None),
    ("Buen día\nConfirmo de recibido.\nSin embargo, me puede compartir por favor las siguientes cartas faltantes.\n"
     "*   Carta tránsito (adjunto formato)\n*   Carta general de especificaciones (adjunto formato)\nSaludos.",
     True, True, False, None),
    ("Buen día\nEntiendo. Me podría compartir un comprobante de pago.\nQuedo pendiente.", True, False, False,
     "Entiendo. Me podría compartir un comprobante de pago."),
    ("Buen día estimado cliente:\nEl motivo del presente correo es para notificarle el arribo a Toluca del embarque "
     "con el número de guía 385753121814.\nLe comento que este tipo de productos deben cumplir con la Ley Antilavado.",
     True, False, True, None),
])
def test_fedex_reply_classification_real_texts(body, needs, external, arrival, line):
    from valac_imports.parsers.fedex_reply import classify_reply, request_text

    info = classify_reply(request_text(body))
    assert (info["needs_action"], info["external_agent"], info["arrival"]) == (needs, external, arrival)
    if line:
        assert info["request_line"] == line


# Factura comercial real (texto de pypdf), sin datos personales del consignatario.
CI_LINES = [
    "1 1.00 0.01 PCS Polished Natural Diamond OVAL 0.8 Ct 71023910 IN 1,164.500000 1,164.50",
    "Special Instruction:", "For Non Industrial Use", "Page _______ of _______ COMMERCIAL INVOICE",
    "DAP", "1,164.50", "NETHERLANDS, HOLLAND", "385527340823", "MEXICO", "USD", "26 Nov, 2026",
    "Nivoda", "NL-MX26112602253", "SOLD", "26 Nov, 2026", "Commercial Invoice", "1,164.50",
]
CI_LAB_LINES = [
    "1 1.00 0.01 PCS Polished Labgrown Diamond PRINCESS", "1.6 Ct", "7104910000 IN 158.700000 158.70",
    "COMMERCIAL INVOICE", "385753121814", "USD", "30 Nov, 2026", "NL-MX26113002616", "158.70",
]


def test_parse_commercial_invoice_natural_and_wrapped_lab():
    from valac_imports.documents.commercial_invoice import parse_commercial_invoice

    ci = parse_commercial_invoice("\n".join(CI_LINES))
    assert (ci["number"], ci["invoice_date"], ci["value"], ci["country"], ci["hs_code"], ci["carat"]) == (
        "NL-MX26112602253", date(2026, 11, 26), Decimal("1164.50"), "IN", "71023910", Decimal("0.80"))
    lab = parse_commercial_invoice("\n".join(CI_LAB_LINES + CI_LAB_LINES[:3]))  # página duplicada
    assert (lab["number"], lab["value"], lab["hs_code"], lab["carat"]) == (
        "NL-MX26113002616", Decimal("158.70"), "7104910000", Decimal("1.60"))
    assert parse_commercial_invoice("Factura fiscal NL-306195041") is None


def test_fedex_arrival_with_commercial_invoice_fills_letter_data():
    from valac_imports.documents.pdf_text import text_pdf

    eng = Engine(InMemoryRepo(), CollectingAlerts(), customs_port="Toluca")
    stone = eng.repo.create_stone({"nivoda_order": "NIV-2611-17472631-1", "status": S.SHIPPED, "shape": "Oval",
                                   "carat": Decimal("0.80"), "origin": "natural", "price_usd": Decimal("1164.50"),
                                   "tracking_number": "385527340823"})
    email = Email("f9", "t9", "Agente <agente@fedex.com>", "385527340823", datetime(2026, 12, 1, tzinfo=timezone.utc),
                  "Buen día estimado cliente:\nEl motivo del presente correo es para notificarle el arribo a Toluca "
                  "del embarque con el número de guía 385527340823.",
                  attachments=(Attachment("showWindowAwbCi_385527340823.pdf", "application/pdf", "a1",
                                          data=text_pdf(CI_LINES)),))
    assert eng.process_email(email).result == "ok"
    after = eng.repo.get_stone(stone["id"])
    assert (after["commercial_invoice"], after["invoice_date"], after["commercial_value_usd"],
            after["country_origin"]) == ("NL-MX26112602253", date(2026, 11, 26), Decimal("1164.50"), "IN")
    assert after["status"] == S.AT_CUSTOMS and not after["warnings"]


def test_order_grading_is_captured():
    (ev,) = find_parser(_by_id("r01-prepay-oval")).parse(_by_id("r01-prepay-oval"))
    assert ev.data["grading"] == "EX VG None"
    item, _ = find_parser(_by_id("r10-proforma-round")).parse(_by_id("r10-proforma-round"))
    assert item.data["grading"] == "EX EX EX None"
