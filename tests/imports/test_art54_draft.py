import base64
import email
import io
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from docx import Document

from valac_imports.domain import states as S
from valac_imports.domain.models import Email
from valac_imports.documents import email_draft
from valac_imports.documents.art54 import (
    Art54ConversionError, Art54Generator, Art54MissingFields, docx_to_pdf, find_soffice,
)
from valac_imports.documents.email_draft import GmailDraftCreator, build_mime
from valac_imports.integrations.gmail_client import GmailClient

from .conftest import ASSETS
from .test_package import World, dummy_pdf

NATURAL = {
    "nivoda_order": "NIV-2611-17472631-1", "tracking_number": "385527340823", "shape": "Oval",
    "carat": Decimal("0.80"), "color": "G", "clarity": "VS2", "grading": "EX VG None", "lab": "GIA",
    "cert_number": "2567717179", "origin": "natural", "hs_code": "7102.39.01", "customs_port": "Toluca",
    "nivoda_invoice": "NL-306195041", "commercial_invoice": "NL-MX26112602253",
    "invoice_date": date(2026, 11, 26), "commercial_value_usd": Decimal("1164.50"), "country_origin": "IN",
    "invoice_total": Decimal("1189.49"),
}
FIRMA = (ASSETS / "firma_dummy.png").read_bytes()


def generator(**kw):
    args = dict(importer_name="Importador Prueba", importer_rfc="XAXX010101000",
                importer_place="Ciudad Prueba, Estado", signature=lambda: FIRMA,
                today=lambda: date(2026, 12, 1), converter=lambda docx: dummy_pdf("carta"))
    args.update(kw)
    return Art54Generator(**args)


def _text(docx_bytes: bytes) -> str:
    doc = Document(io.BytesIO(docx_bytes))
    parts = [p.text for p in doc.paragraphs]
    for t in doc.tables:
        for row in t.rows:
            parts.extend(c.text for c in row.cells)
    return "\n".join(parts)


def test_art54_matches_real_letter_format():
    """Mismo texto que la carta que Gil mandó para la guía 385527340823 (1 dic 2026)."""
    text = _text(generator().render_docx(NATURAL))
    for expected in (
        "CIUDAD PRUEBA, ESTADO, A 1 DE DICIEMBRE DE 2026",
        "C. Titular de la Aduana de Toluca", "PRESENTE:",
        "artículos 36-A, fracción I, y 54 fracción I de la Ley Aduanera",
        "guía aérea No. 385527340823, con número de factura NL-MX26112602253, emitida por "
        "NIVODA (Países Bajos), de fecha 26 DE NOVIEMBRE DE 2026",
        "Nombre de la mercancía: DIAMANTE NATURAL TALLADO Y PULIDO, SIN MONTAR NI ENGARZAR",
        "Uso y función específico: INSUMO PARA LA FABRICACIÓN Y COMERCIALIZACIÓN DE JOYERÍA (USO NO INDUSTRIAL)",
        "Descripción: 1 PIEZA. DIAMANTE NATURAL, TALLA OVAL, PESO 0.80 QUILATES, COLOR G, PUREZA VS2, "
        "PULIDO EXCELENTE, SIMETRÍA MUY BUENA, CERTIFICADO GIA No. 2567717179. PAÍS DE ORIGEN: INDIA. "
        "VALOR FACTURA: USD 1,164.50",
        "Fracción: 7102.39.01 – DIAMANTES NO INDUSTRIALES, TRABAJADOS DE OTRO MODO, SIN MONTAR NI ENGARZAR",
        "Peligrosidad: NINGUNA", "IMPORTADOR PRUEBA", "RFC: XAXX010101000",
    ):
        assert expected in text, expected
    assert "{{" not in text


def test_art54_docx_has_signature():
    docx = generator().render_docx(NATURAL)
    assert len(Document(io.BytesIO(docx)).inline_shapes) == 1


def test_grading_text_round_includes_cut():
    from valac_imports.documents.art54 import grading_text

    assert grading_text("EX EX EX None") == "CORTE EXCELENTE, PULIDO EXCELENTE, SIMETRÍA EXCELENTE"
    assert grading_text(None) is None


def test_art54_without_grading_omits_polish():
    text = _text(generator().render_docx({**NATURAL, "grading": None}))
    assert "PUREZA VS2, CERTIFICADO GIA No. 2567717179" in text


def test_edited_template_file_is_used(tmp_path):
    from valac_imports.documents.art54 import build_template

    path = tmp_path / "carta.docx"
    build_template(path)
    text = _text(generator(template=path).render_docx(NATURAL))
    assert "NL-MX26112602253" in text


@pytest.mark.parametrize("field,label", [
    ("tracking_number", "guía"),
    ("commercial_invoice", "número de factura comercial"),
    ("invoice_date", "fecha de factura comercial"),
    ("commercial_value_usd", "valor de factura comercial"),
    ("country_origin", "país de origen"),
    ("origin", "origen natural/laboratorio"),
    ("shape", "datos de la piedra"),
    ("cert_number", "datos de la piedra"),
    ("hs_code", "fracción arancelaria"),
    ("customs_port", "aduana"),
])
def test_art54_fails_if_any_stone_field_is_missing(field, label):
    stone = {**NATURAL, field: None}
    with pytest.raises(Art54MissingFields) as exc:
        generator().render_docx(stone)
    assert any(label in m for m in exc.value.missing)


def test_art54_unknown_country_code_is_not_guessed():
    missing = generator().missing_fields({**NATURAL, "country_origin": "XX"})
    assert any("código XX" in m for m in missing)


def test_art54_lab_grown_needs_confirmed_hs_text():
    lab = {**NATURAL, "origin": "lab_grown", "hs_code": "7104.91.01"}
    missing = generator().missing_fields(lab)
    assert any("texto de la fracción 7104.91.01" in m for m in missing)


@pytest.mark.parametrize("kw,label", [
    ({"importer_name": None}, "IMPORTER_NAME"),
    ({"importer_rfc": ""}, "IMPORTER_RFC"),
    ({"importer_place": None}, "IMPORTER_PLACE"),
    ({"signature": lambda: None}, "firma"),
])
def test_art54_fails_if_importer_data_or_signature_missing(kw, label):
    with pytest.raises(Art54MissingFields) as exc:
        generator(**kw).render_pdf(NATURAL)
    assert any(label in m for m in exc.value.missing)


def test_art54_rejects_hs_code_that_does_not_match_origin():
    missing = generator().missing_fields({**NATURAL, "hs_code": "7104.91.01"})
    assert any("no corresponde" in m for m in missing)


def test_art54_conversion_fails_clearly_without_soffice(monkeypatch):
    monkeypatch.setattr("valac_imports.documents.art54.find_soffice", lambda: None)
    with pytest.raises(Art54ConversionError, match="LibreOffice"):
        docx_to_pdf(b"x")


@pytest.mark.skipif(find_soffice() is None, reason="LibreOffice no instalado")
def test_art54_real_pdf():
    pdf = generator(converter=docx_to_pdf).render_pdf(NATURAL)
    assert pdf[:4] == b"%PDF"


def _fedex_thread():
    return [
        Email("m1", "t-385527340823", "Importador <importador@example.com>", "385527340823",
              datetime(2026, 12, 1, tzinfo=timezone.utc), "docs", to="agente.prueba@fedex.com",
              label_ids=("SENT",), rfc_message_id="<a1@example.com>"),
        Email("m2", "t-385527340823", "Agente <agente.prueba@fedex.com>", "RE: 385527340823",
              datetime(2026, 12, 2, tzinfo=timezone.utc), "Necesitamos...", rfc_message_id="<f2@fedex.com>"),
    ]


def test_draft_mime_replies_in_thread_with_zip():
    msg = build_mime(NATURAL, "385527340823_Oval_0.80ct_GIA-2567717179.zip", b"PK-zip",
                     ["Factura_NL-306195041_Nivoda.pdf", "Carta_Art54.pdf"], sender=None,
                     importer_name="Importador Prueba", importer_rfc="XAXX010101000",
                     default_to="default@fedex.com", thread=_fedex_thread())
    parsed = email.message_from_bytes(msg.as_bytes())
    assert parsed["To"] == "agente.prueba@fedex.com"
    assert parsed["Subject"] == "RE: 385527340823"
    assert parsed["In-Reply-To"] == "<f2@fedex.com>"
    assert parsed["References"] == "<a1@example.com> <f2@fedex.com>"
    body = msg.get_body(("plain",)).get_content()
    for expected in ("385527340823", "XAXX010101000", "despacho simplificado", "Carta_Art54.pdf",
                     "Valor (factura comercial): USD 1164.50", "NL-MX26112602253"):
        assert expected in body
    (att,) = list(msg.iter_attachments())
    assert att.get_filename() == "385527340823_Oval_0.80ct_GIA-2567717179.zip"
    assert att.get_content_type() == "application/zip"


def test_draft_mime_new_thread_uses_default_and_tracking_subject():
    msg = build_mime(NATURAL, "x.zip", b"PK", [], sender="importador@example.com",
                     importer_name="Importador Prueba", importer_rfc="XAXX010101000",
                     default_to="rosalba@fedex.com", thread=[])
    assert (msg["To"], msg["Subject"], msg["In-Reply-To"]) == ("rosalba@fedex.com", "385527340823", None)


def test_large_zip_is_split_into_files(monkeypatch):
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("Factura.pdf", b"%PDF-1")
        zf.writestr("DESCRIPCION.txt", b"hola")
    monkeypatch.setattr(email_draft, "MAX_ATTACHMENT_BYTES", 10)
    msg = build_mime(NATURAL, "x.zip", buf.getvalue(), [], sender=None, importer_name="I",
                     importer_rfc="R", default_to="d@fedex.com")
    assert sorted(a.get_filename() for a in msg.iter_attachments()) == ["DESCRIPCION.txt", "Factura.pdf"]


class FakeGmail:
    def __init__(self, allow=True):
        self.allow = allow
        self.drafts = []

    def thread_messages(self, thread_id):
        return _fedex_thread()

    def create_draft(self, raw, thread_id):
        from valac_imports.integrations.gmail_client import DraftsDisabledError

        if not self.allow:
            raise DraftsDisabledError("off")
        self.drafts.append((raw, thread_id))
        return {"id": f"draft-{len(self.drafts)}"}


def test_gmail_client_create_draft_sends_raw_and_thread():
    calls = {}

    class Svc:
        def users(self): return self
        def drafts(self): return self
        def create(self, userId, body):
            calls["body"] = body
            return self
        def execute(self, **kw):
            calls["execute_kw"] = kw
            return {"id": "d1"}

    GmailClient(Svc(), allow_drafts=True, min_interval=0).create_draft(b"MIME", "t1")
    assert calls["execute_kw"] == {"num_retries": 7}
    assert calls["body"]["message"]["threadId"] == "t1"
    assert base64.urlsafe_b64decode(calls["body"]["message"]["raw"]) == b"MIME"


def _world_with_drafts(tmp_path, gmail, converter=None):
    w = World(tmp_path)
    gen = generator(converter=converter or (lambda d: dummy_pdf("carta")))
    w.builder.art54 = gen
    w.builder.drafts = GmailDraftCreator(gmail, importer_name="Importador Prueba",
                                         importer_rfc="XAXX010101000", default_to="d@fedex.com")
    w.statics(); w.certificate(); w.split_payment()
    w.repo.update_stone(w.oval["id"], {"invoice_date": date(2026, 11, 26),
                                       "commercial_value_usd": Decimal("1164.50"), "country_origin": "IN"})
    w.docs.put_static("firma", "firma.png", FIRMA)
    return w


def test_package_with_real_letter_creates_one_draft_in_thread(tmp_path):
    gmail = FakeGmail()
    w = _world_with_drafts(tmp_path, gmail)
    stone = w.arrive_toluca()
    assert stone["status"] == S.AT_CUSTOMS
    w.builder.build(w.repo.get_stone(stone["id"]))  # repetir no duplica el borrador
    assert len(gmail.drafts) == 1
    raw, thread_id = gmail.drafts[0]
    assert thread_id == "thread-385527340823"
    assert b"In-Reply-To: <f2@fedex.com>" in raw
    kinds = [d["kind"] for d in w.repo.list_documents(stone["id"])]
    assert kinds.count("art54_letter") == 1 and kinds.count("zip_package") == 1
    assert any("Borrador listo en Gmail" in m for _, _, m in w.alerts.sent)


def test_drafts_disabled_still_builds_zip(tmp_path):
    w = _world_with_drafts(tmp_path, FakeGmail(allow=False))
    stone = w.arrive_toluca()
    assert stone["status"] == S.AT_CUSTOMS
    assert not [e for e in w.repo.list_events(stone["id"]) if e["event_type"] == "DRAFT_CREATED"]
    assert any("Paquete .zip listo" in m for _, _, m in w.alerts.sent)


def test_letter_conversion_failure_goes_to_docs_pending(tmp_path):
    def broken(_):
        raise Art54ConversionError("LibreOffice (soffice) no está instalado")

    w = _world_with_drafts(tmp_path, FakeGmail(), converter=broken)
    stone = w.arrive_toluca()
    assert stone["status"] == S.DOCS_PENDING
    assert "LibreOffice" in stone["action_reason"]


def test_art54_fingerprint_changes_only_with_letter_content():
    g = generator()
    assert g.fingerprint(NATURAL) == g.fingerprint(dict(NATURAL))
    assert g.fingerprint(NATURAL) != g.fingerprint({**NATURAL, "commercial_value_usd": Decimal("1100.00")})