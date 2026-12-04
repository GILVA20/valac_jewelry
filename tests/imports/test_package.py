import io
import zipfile
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from PIL import Image

from valac_imports.domain import states as S
from valac_imports.domain.models import Event
from valac_imports.domain.rules import package_ready
from valac_imports.documents.intake import DocumentService, classify
from valac_imports.documents.package import PackageError, zip_name
from valac_imports.integrations.repository import InMemoryRepo
from valac_imports.integrations.storage import LocalStorage
from valac_imports.jobs.build_package import PackageBuilder
from valac_imports.jobs.engine import CollectingAlerts, Engine
from valac_imports.scripts.fixtures import load_dir

from .conftest import ASSETS, FIXTURES

ZIP_OVAL = "385527340823_Oval_0.80ct_GIA-2567717179.zip"


def dummy_pdf(text: str) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (200, 100), "white").save(buf, format="PDF", title=text)
    return buf.getvalue()


def dummy_jpg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (120, 80), "gray").save(buf, format="JPEG")
    return buf.getvalue()


class FakeArt54:
    def __init__(self, missing=None):
        self.missing = missing or []
        self.renders = 0

    def missing_fields(self, stone):
        return list(self.missing)

    def render_pdf(self, stone):
        self.renders += 1  # como el PDF real (fecha de creación): bytes distintos en cada render
        return dummy_pdf(f"carta {self.renders}")

    def fingerprint(self, stone):
        return "fake-carta"


class World:
    """Backfill de fixtures + documentos dummy + pagos."""

    def __init__(self, tmp_path, art54=None):
        self.repo = InMemoryRepo()
        self.storage = LocalStorage(tmp_path / "storage")
        self.docs = DocumentService(self.repo, self.storage)
        self.builder = PackageBuilder(self.repo, self.storage, "Importador Prueba", art54 or FakeArt54())
        self.alerts = CollectingAlerts()
        self.engine = Engine(self.repo, self.alerts, customs_port="Toluca", documents=self.docs,
                             on_enter_at_customs=self.builder.on_enter_at_customs)
        for email in load_dir(FIXTURES):
            self.engine.process_email(email)
        self.oval = self.repo.find_stone("nivoda_order", "NIV-2611-17472631-1")

    def statics(self):
        self.docs.put_static("ine", "ine.jpg", (ASSETS / "ine_dummy.jpg").read_bytes())
        self.docs.put_static("csf", "csf.pdf", (ASSETS / "csf_dummy.pdf").read_bytes())

    def certificate(self):
        self.docs.store(self.repo.get_stone(self.oval["id"]), "certificate",
                        "GIA_2567717179.pdf", dummy_pdf("cert"), "upload")

    def split_payment(self):
        """Pago partido real: 1,010.39 (9 nov) + 179.10 (23 nov) = 1,189.49."""
        stone = self.repo.get_stone(self.oval["id"])
        r1, _ = self.docs.store(stone, "payment_receipt", "comprobante_9nov.pdf", dummy_pdf("r1"), "upload")
        r2, _ = self.docs.store(stone, "payment_receipt", "comprobante_23nov.jpg", dummy_jpg(), "upload")
        self.engine.record_payment(self.oval["id"], "1010.39", datetime(2026, 11, 9, tzinfo=timezone.utc),
                                   note="saldo a favor de pedido anterior", receipt_doc=r1["id"])
        return self.engine.record_payment(self.oval["id"], "179.10", datetime(2026, 11, 23, tzinfo=timezone.utc),
                                          receipt_doc=r2["id"])

    def arrive_toluca(self, ref="scan-ar-1"):
        stone = self.repo.get_stone(self.oval["id"])
        return self.engine.transition(stone, Event(S.FX_AT_CUSTOMS, "fedex_api", ref,
                                                   datetime(2026, 12, 2, tzinfo=timezone.utc)))


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def test_attachments_are_classified():
    assert classify("NL-306195041.pdf") == "nivoda_invoice"
    assert classify("COMMERCIAL_INVOICE_NL-MX26112602253.pdf") == "commercial_invoice"
    assert classify("PF-17472631.pdf") == "proforma"
    assert classify("Certificado_GIA_2567717179.pdf") == "certificate"
    assert classify("foto.png") is None


def test_gmail_attachments_are_stored_and_commercial_invoice_number_extracted(world):
    kinds = {d["kind"] for d in world.repo.list_documents(world.oval["id"])}
    assert kinds == {"proforma", "nivoda_invoice", "commercial_invoice"}
    assert world.repo.get_stone(world.oval["id"])["commercial_invoice"] == "NL-MX26112602253"


def test_split_payment_sums_to_invoice_total(world):
    stone = world.split_payment()
    assert stone["paid_total"] == Decimal("1189.49") == stone["invoice_total"]
    assert [a["amount_usd"] for a in world.repo.list_allocations(stone["id"])] == [
        Decimal("1010.39"), Decimal("179.10")]


def test_complete_package_builds_standard_zip(world):
    world.statics(); world.certificate(); world.split_payment()
    stone = world.arrive_toluca()
    assert stone["status"] == S.AT_CUSTOMS and stone["action_reason"] == "Enviar documentos a FedEx"
    (zdoc,) = [d for d in world.repo.list_documents(stone["id"]) if d["kind"] == "zip_package"]
    assert zdoc["filename"] == ZIP_OVAL
    with zipfile.ZipFile(io.BytesIO(world.storage.get(zdoc["storage_path"]))) as zf:
        names = set(zf.namelist())
        desc = zf.read("DESCRIPCION.txt").decode("utf-8")
    assert names == {
        "Factura_NL-306195041_Nivoda.pdf", "Factura_Comercial_NL-MX26112602253.pdf",
        "Certificado_GIA_2567717179.pdf", "Comprobante_Pago.pdf", "INE_Importador_Prueba.jpg",
        "CSF_Importador_Prueba.pdf", "Carta_Art54.pdf", "DESCRIPCION.txt",
    }
    assert "PF-" not in " ".join(names)  # la proforma nunca entra
    assert "Diamante natural tallado y pulido" in desc and "7102.39.01" in desc
    assert "USD 1010.39 (saldo a favor de pedido anterior)" in desc


def test_receipts_merged_into_one_pdf(world):
    from pypdf import PdfReader

    world.statics(); world.certificate(); world.split_payment()
    world.arrive_toluca()
    (zdoc,) = [d for d in world.repo.list_documents(world.oval["id"]) if d["kind"] == "zip_package"]
    with zipfile.ZipFile(io.BytesIO(world.storage.get(zdoc["storage_path"]))) as zf:
        assert len(PdfReader(io.BytesIO(zf.read("Comprobante_Pago.pdf"))).pages) == 2


def test_missing_documents_go_to_docs_pending_with_exact_list(world):
    world.statics(); world.split_payment()
    stone = world.arrive_toluca()
    assert stone["status"] == S.DOCS_PENDING
    assert stone["action_reason"] == "Falta: certificado"
    assert not [d for d in world.repo.list_documents(stone["id"]) if d["kind"] == "zip_package"]
    # sube el certificado y "rearmar" → vuelve a AT_CUSTOMS con zip
    world.certificate()
    for ev in world.builder.retry(stone["id"]):
        stone = world.engine.transition(world.repo.get_stone(stone["id"]), ev)
    assert stone["status"] == S.AT_CUSTOMS
    assert [d["filename"] for d in world.repo.list_documents(stone["id"]) if d["kind"] == "zip_package"] == [ZIP_OVAL]


def test_partial_payment_blocks_package(world):
    world.statics(); world.certificate()
    world.engine.record_payment(world.oval["id"], "1010.39", None)
    stone = world.arrive_toluca()
    assert stone["status"] == S.DOCS_PENDING
    assert "pagos (USD 1010.39 de USD 1189.49)" in stone["action_reason"]


def test_missing_art54_fields_block_package(tmp_path):
    w = World(tmp_path, art54=FakeArt54(missing=["fecha de factura"]))
    w.statics(); w.certificate(); w.split_payment()
    stone = w.arrive_toluca()
    assert stone["status"] == S.DOCS_PENDING and "carta Art. 54: fecha de factura" in stone["action_reason"]


def test_build_is_idempotent(world):
    world.statics(); world.certificate(); world.split_payment()
    stone = world.arrive_toluca()
    world.builder.build(world.repo.get_stone(stone["id"]))
    world.builder.build(world.repo.get_stone(stone["id"]))
    zips = [d for d in world.repo.list_documents(stone["id"]) if d["kind"] == "zip_package"]
    assert len(zips) == 1
    assert len([e for e in world.repo.list_events(stone["id"]) if e["event_type"] == "PACKAGE_BUILT"]) == 1


def test_package_ready_lists_everything_when_empty():
    check = package_ready({"invoice_total": None}, [], set())
    assert not check.ok
    for item in ("factura Nivoda", "factura comercial", "certificado", "comprobante de pago",
                 "INE", "CSF", "guía", "total de factura"):
        assert item in check.missing


def test_zip_name_requires_all_fields():
    with pytest.raises(PackageError, match="tracking_number"):
        zip_name({"shape": "Oval", "carat": Decimal("0.80"), "lab": "GIA", "cert_number": "1"})
    assert zip_name({"tracking_number": "385753121814", "shape": "Princess", "carat": Decimal("1.6"),
                     "lab": "IGI", "cert_number": "LG844648782"}) == "385753121814_Princess_1.60ct_IGI-LG844648782.zip"
