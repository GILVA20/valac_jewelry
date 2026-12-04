"""build_package: al entrar a AT_CUSTOMS (o con un clic) revisa, arma el .zip y el borrador.

Idempotente: el .zip es determinista (mismo contenido → mismo sha256 → no se
duplica en documents) y el borrador se crea una sola vez por sha del .zip.
La carta Art. 54 se reutiliza mientras su contenido (huella) no cambie: el PDF
lleva fecha de creación y regenerarla cambiaría el sha del .zip.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Callable, Protocol

from valac_imports.domain import states as S
from valac_imports.domain.models import Event
from valac_imports.domain.rules import PackageCheck, needs_art54, package_ready
from valac_imports.documents.intake import DocumentService, static_present
from valac_imports.documents.package import build_zip
from valac_imports.integrations.repository import Repository, utcnow
from valac_imports.integrations.storage import Storage

log = logging.getLogger(__name__)


class Art54Generator(Protocol):
    def missing_fields(self, stone: dict) -> list[str]: ...
    def render_pdf(self, stone: dict) -> bytes: ...


class DraftCreator(Protocol):
    def create_for_package(self, stone: dict, zip_name: str, zip_bytes: bytes,
                           files: list[str]) -> str | None: ...


class PackageBuilder:
    def __init__(self, repo: Repository, storage: Storage, importer_name: str | None,
                 art54: Art54Generator | None = None, drafts: DraftCreator | None = None,
                 now: Callable[[], datetime] = utcnow) -> None:
        self.repo = repo
        self.storage = storage
        self.docs = DocumentService(repo, storage)
        self.importer_name = importer_name
        self.art54 = art54
        self.drafts = drafts
        self.now = now

    def check(self, stone: dict) -> PackageCheck:
        art54_missing: list[str] = []
        if needs_art54(stone):
            art54_missing = (self.art54.missing_fields(stone) if self.art54
                             else ["generador de carta no configurado"])
        return package_ready(stone, self.repo.list_documents(stone["id"]),
                             static_present(self.storage), art54_missing)

    def on_enter_at_customs(self, stone: dict) -> list[Event]:
        check = self.check(stone)
        if check.ok:
            try:
                self.build(stone)
                return []
            except Exception as exc:  # noqa: BLE001 - se reporta como faltante, no se silencia
                log.exception("build_package falló para %s", stone["nivoda_order"])
                check = PackageCheck([f"no se pudo generar el paquete ({type(exc).__name__}: {exc})"])
        return [Event(S.PACKAGE_INCOMPLETE, "system", f"pkg-incomplete:{self.now().isoformat()}",
                      self.now(), {"missing": check.missing, "action_reason": check.reason})]

    def retry(self, stone_id: str) -> list[Event]:
        """Botón "rearmar paquete" del dashboard."""
        stone = self.repo.get_stone(stone_id)
        if stone["status"] == S.DOCS_PENDING:
            check = self.check(stone)
            if check.ok:
                return [Event(S.PACKAGE_COMPLETE, "manual", f"pkg-complete:{self.now().isoformat()}",
                              self.now(), {})]
            self.repo.update_stone(stone_id, {"action_reason": check.reason})
            return []
        if stone["status"] in (S.AT_CUSTOMS, S.CUSTOMS_HOLD):
            self.build(stone)
        return []

    def build(self, stone: dict) -> dict:
        art54_pdf = self._art54_letter(stone) if needs_art54(stone) else None
        name, data, files = build_zip(stone, self.repo.list_documents(stone["id"]),
                                      self.repo.list_allocations(stone["id"]), self.storage,
                                      self.importer_name or "", art54_pdf)
        doc, created = self.docs.store(stone, "zip_package", name, data, "generated")
        if created:
            self.repo.add_event(stone["id"], "PACKAGE_BUILT", stone["status"], None, "system",
                                f"zip:{doc['sha256']}", {"zip": name, "files": files}, self.now())
        if self.drafts is not None and not self.repo.has_event(stone["id"], "system", f"draft:{doc['sha256']}"):
            try:
                draft_id = self.drafts.create_for_package(self.repo.get_stone(stone["id"]), name, data, files)
            except Exception as exc:  # noqa: BLE001 - el .zip ya existe; se registra y se reintenta
                log.exception("no se pudo crear el borrador para %s", name)
                self.repo.add_event(stone["id"], "DRAFT_FAILED", stone["status"], None, "system",
                                    f"draft-failed:{self.now().isoformat()}",
                                    {"zip": name, "error": f"{type(exc).__name__}: {exc}"[:300]}, self.now())
                draft_id = None
            if draft_id:
                self.repo.add_event(stone["id"], "DRAFT_CREATED", stone["status"], None, "system",
                                    f"draft:{doc['sha256']}", {"draft_id": draft_id, "zip": name}, self.now())
        return doc

    def _art54_letter(self, stone: dict) -> bytes:
        fingerprint = getattr(self.art54, "fingerprint", None)
        ref = f"art54:{fingerprint(stone)}" if fingerprint else None
        if ref:
            sha = next((e["payload"].get("sha256") for e in self.repo.list_events(stone["id"])
                        if e["source"] == "system" and e["ref_id"] == ref), None)
            doc = next((d for d in self.repo.list_documents(stone["id"])
                        if d["kind"] == "art54_letter" and d["sha256"] == sha), None) if sha else None
            if doc and self.storage.exists(doc["storage_path"]):
                return self.storage.get(doc["storage_path"])
        pdf = self.art54.render_pdf(stone)
        doc, _ = self.docs.store(stone, "art54_letter", "Carta_Art54.pdf", pdf, "generated")
        if ref:
            self.repo.add_event(stone["id"], "ART54_RENDERED", stone["status"], None, "system", ref,
                                {"sha256": doc["sha256"]}, self.now())
        return pdf
