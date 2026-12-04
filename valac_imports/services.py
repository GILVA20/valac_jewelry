"""Wiring: arma repo, storage, alertas, engine y builder para worker, dashboard y demo."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal

from valac_imports.config import MissingConfigError, Settings, load_settings
from valac_imports.documents.art54 import Art54Generator, find_soffice
from valac_imports.documents.intake import STATIC_PATHS, DocumentService
from valac_imports.integrations.repository import InMemoryRepo, Repository
from valac_imports.integrations.storage import LocalStorage, Storage
from valac_imports.jobs.build_package import PackageBuilder
from valac_imports.jobs.engine import CollectingAlerts, Engine

log = logging.getLogger(__name__)


@dataclass
class Runtime:
    settings: Settings
    repo: Repository
    storage: Storage
    alerts: object
    engine: Engine
    builder: PackageBuilder
    docs: DocumentService
    gmail: object | None = None
    fedex: object | None = None
    demo: bool = False


def _signature(storage: Storage):
    def load() -> bytes | None:
        return storage.get(STATIC_PATHS["firma"]) if storage.exists(STATIC_PATHS["firma"]) else None
    return load


def _assemble(settings: Settings, repo: Repository, storage: Storage, alerts, *, gmail=None, fedex=None,
              art54_converter=None, demo: bool = False) -> Runtime:
    art54_kw = {"converter": art54_converter} if art54_converter else {}
    art54 = Art54Generator(importer_name=settings.importer_name, importer_rfc=settings.importer_rfc,
                           importer_place=settings.importer_place, signature=_signature(storage), **art54_kw)
    drafts = None
    if gmail is not None:
        from valac_imports.documents.email_draft import GmailDraftCreator

        drafts = GmailDraftCreator(gmail, importer_name=settings.importer_name or "",
                                   importer_rfc=settings.importer_rfc or "", default_to=settings.fedex_reply_to)
    builder = PackageBuilder(repo, storage, settings.importer_name, art54, drafts)
    docs = DocumentService(repo, storage)
    engine = Engine(repo, alerts, customs_port=settings.customs_port, documents=docs,
                    on_enter_at_customs=builder.on_enter_at_customs)
    return Runtime(settings, repo, storage, alerts, engine, builder, docs, gmail, fedex, demo)


def build_runtime(settings: Settings | None = None) -> Runtime:
    """Producción: Supabase (service_role) + Storage privado + ntfy. Gmail/FedEx si hay credenciales."""
    settings = settings or load_settings()
    from valac_imports.integrations.notify import Notifier
    from valac_imports.integrations.repository import SupabaseRepo
    from valac_imports.integrations.storage import SupabaseStorage
    from valac_imports.integrations.supabase_client import service_client

    client = service_client(settings)
    repo = SupabaseRepo(client)
    storage = SupabaseStorage(client, settings.storage_bucket)
    gmail = fedex = None
    try:
        from valac_imports.integrations.gmail_client import GmailClient

        gmail = GmailClient.from_settings(settings)
    except MissingConfigError as exc:
        log.warning("Gmail deshabilitado: %s", exc)
    try:
        from valac_imports.integrations.fedex_client import FedexClient

        fedex = FedexClient.from_settings(settings)
    except MissingConfigError as exc:
        log.warning("FedEx deshabilitado: %s", exc)
    return _assemble(settings, repo, storage, Notifier(settings, repo), gmail=gmail, fedex=fedex)


def build_demo_runtime(settings: Settings | None = None) -> Runtime:
    """Demo local sin red: fixtures sintéticos + scans simulados + dummies. Nada sale del proceso."""
    from valac_imports.config import REPO_ROOT
    from valac_imports.integrations.fedex_client import parse_track_response
    from valac_imports.jobs.poll_fedex import apply_track_info
    from valac_imports.scripts.fixtures import load_dir

    settings = settings or load_settings()
    from dataclasses import replace

    settings = replace(settings, importer_name=settings.importer_name or "Importador Demo",
                       importer_rfc=settings.importer_rfc or "XAXX010101000",
                       importer_place=settings.importer_place or "Ciudad Demo")
    storage = LocalStorage(settings.local_storage_dir / "demo")
    converter = None if find_soffice() else _demo_pdf
    rt = _assemble(settings, InMemoryRepo(), storage, CollectingAlerts(), art54_converter=converter, demo=True)
    assets = REPO_ROOT / "tests" / "imports" / "assets"
    rt.docs.put_static("ine", "ine.jpg", (assets / "ine_dummy.jpg").read_bytes())
    rt.docs.put_static("csf", "csf.pdf", (assets / "csf_dummy.pdf").read_bytes())
    rt.docs.put_static("firma", "firma.png", (assets / "firma_dummy.png").read_bytes())
    for email in load_dir():
        rt.engine.process_email(email)

    oval = rt.repo.find_stone("tracking_number", "385527340823")
    rt.docs.store(oval, "certificate", "GIA_2567717179.pdf", _demo_pdf(b""), "upload")
    r1, _ = rt.docs.store(oval, "payment_receipt", "comprobante_9nov.pdf", _demo_pdf(b"1"), "upload")
    r2, _ = rt.docs.store(oval, "payment_receipt", "comprobante_23nov.pdf", _demo_pdf(b"2"), "upload")
    rt.engine.record_payment(oval["id"], "1010.39", datetime(2026, 11, 9, tzinfo=timezone.utc),
                             note="saldo a favor de pedido anterior", receipt_doc=r1["id"])
    rt.engine.record_payment(oval["id"], "179.10", datetime(2026, 11, 23, tzinfo=timezone.utc), receipt_doc=r2["id"])
    rt.repo.update_stone(oval["id"], {"invoice_date": date(2026, 11, 26), "commercial_value_usd": Decimal("1164.50"),
                                      "commercial_invoice": "NL-MX26112602253", "country_origin": "IN"})

    def scans(tracking, items):
        return parse_track_response({"output": {"completeTrackResults": [{"trackingNumber": tracking, "trackResults": [{
            "scanEvents": [{"date": d, "eventType": c, "eventDescription": t,
                            "scanLocation": {"city": city, "countryCode": cc}} for d, c, t, city, cc in items],
            "dateAndTimes": [{"type": "ESTIMATED_DELIVERY", "dateTime": "2026-12-04T19:00:00-06:00"}]}]}]}})[tracking]

    now = datetime(2026, 12, 2, 15, tzinfo=timezone.utc)
    trip = [("2026-11-30T18:00:00-06:00", "PU", "Picked up", "MUMBAI", "IN"),
            ("2026-12-01T20:00:00-06:00", "AR", "Arrived at FedEx location", "MEMPHIS", "US"),
            ("2026-12-02T08:00:00-06:00", "AR", "Arrived at FedEx location", "TOLUCA", "MX")]
    apply_track_info(rt.engine, rt.repo.get_stone(oval["id"]), scans("385527340823", trip), now)
    princess = rt.repo.find_stone("tracking_number", "385753121814")
    apply_track_info(rt.engine, princess, scans("385753121814", trip), now)
    round_ = rt.repo.find_stone("tracking_number", "22348922")
    apply_track_info(rt.engine, round_, scans("22348922", [
        ("2026-11-19T10:00:00-06:00", "PU", "Picked up", "ANTWERP", "BE"),
        ("2026-11-21T08:00:00-06:00", "AR", "Arrived at FedEx location", "TOLUCA", "MX"),
        ("2026-11-22T10:00:00-06:00", "CC", "International shipment release - Import", "TOLUCA", "MX"),
        ("2026-11-23T09:00:00-06:00", "OD", "On FedEx vehicle for delivery", "PACHUCA", "MX"),
        ("2026-11-23T14:00:00-06:00", "DL", "Delivered", "PACHUCA", "MX")]), now)
    return rt


def _demo_pdf(data: bytes = b"") -> bytes:
    import io

    from PIL import Image, ImageDraw

    img = Image.new("RGB", (612, 792), "white")
    ImageDraw.Draw(img).text((40, 40), "DOCUMENTO DEMO - NO VALIDO", fill="black")
    buf = io.BytesIO()
    img.save(buf, format="PDF")
    return buf.getvalue()
