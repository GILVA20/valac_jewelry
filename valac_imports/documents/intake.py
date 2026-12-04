"""Entrada de documentos: adjuntos de Gmail y subidas manuales → Storage + tabla documents."""
from __future__ import annotations

import json
import logging
import mimetypes
import re
from typing import Callable

from valac_imports.domain.models import Email
from valac_imports.integrations.repository import Repository
from valac_imports.integrations.storage import Storage, sha256

log = logging.getLogger(__name__)

STATIC_PATHS = {"ine": "static/ine", "csf": "static/csf.pdf", "firma": "static/firma.png"}
_INE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".pdf")
_INE_CURRENT_PATH = "static/ine.current.json"
_SAFE = re.compile(r"[^A-Za-z0-9._-]+")

_CLASSIFIERS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"COMMERCIAL[_ ]?INVOICE|NL-MX\d+|showWindowAwbCi", re.I), "commercial_invoice"),
    (re.compile(r"^PF-\d+|proforma", re.I), "proforma"),
    (re.compile(r"^(INVOICE[_ ])?NL-\d+", re.I), "nivoda_invoice"),
    (re.compile(r"(?<![A-Za-z])(GIA|IGI|HRD)(?![A-Za-z])|cert", re.I), "certificate"),
    (re.compile(r"comprobante|receipt|transfer", re.I), "payment_receipt"),
]
COMMERCIAL_NUM_RE = re.compile(r"(NL-MX\d+)", re.I)


def classify(filename: str) -> str | None:
    for pattern, kind in _CLASSIFIERS:
        if pattern.search(filename):
            return kind
    return None


def safe_name(filename: str) -> str:
    return _SAFE.sub("_", filename).strip("_") or "archivo"


def static_ine_path(storage: Storage) -> str | None:
    if storage.exists(_INE_CURRENT_PATH):
        try:
            marker = json.loads(storage.get(_INE_CURRENT_PATH))
            allowed = tuple(STATIC_PATHS["ine"] + ext for ext in _INE_EXTENSIONS)
            if not isinstance(marker, dict) or marker.get("path") not in allowed:
                raise ValueError("Marcador de INE actual inválido")
            path = marker["path"]
            if not storage.exists(path):
                raise ValueError("El archivo indicado por el marcador de INE actual no existe")
        except Exception:
            log.error("No se pudo resolver la INE actual desde su marcador privado")
            raise
        return path
    for ext in _INE_EXTENSIONS:
        if storage.exists(STATIC_PATHS["ine"] + ext):
            return STATIC_PATHS["ine"] + ext
    return None


def static_present(storage: Storage) -> set[str]:
    present = set()
    if static_ine_path(storage):
        present.add("ine")
    if storage.exists(STATIC_PATHS["csf"]):
        present.add("csf")
    if storage.exists(STATIC_PATHS["firma"]):
        present.add("firma")
    return present


class DocumentService:
    def __init__(self, repo: Repository, storage: Storage) -> None:
        self.repo = repo
        self.storage = storage

    def recover_email(self, email: Email, *,
                      fetch_attachment: Callable[[str, str], bytes] | None = None,
                      dry_run: bool = False, allow_network: bool = True) -> dict:
        from valac_imports.documents.recovery import recover_email

        return recover_email(self, email, fetch_attachment=fetch_attachment,
                             dry_run=dry_run, allow_network=allow_network)

    def store(self, stone: dict, kind: str, filename: str, data: bytes, source: str,
              gmail_message_id: str | None = None) -> tuple[dict, bool]:
        digest = sha256(data)
        path = f"stones/{stone['nivoda_order']}/{kind}/{digest[:12]}_{safe_name(filename)}"
        mime = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        if not self.storage.exists(path):
            self.storage.put(path, data, mime)
        doc, created = self.repo.add_document(stone["id"], kind, filename, path, digest, source,
                                              gmail_message_id)
        if kind == "commercial_invoice" and not stone.get("commercial_invoice"):
            m = COMMERCIAL_NUM_RE.search(filename)
            if m:
                self.repo.update_stone(stone["id"], {"commercial_invoice": m.group(1).upper()})
        return doc, created

    def ingest_email_attachments(self, email: Email, stone: dict | None,
                                 fetch: Callable[[str, str], bytes] | None = None) -> list[dict]:
        result = self.recover_email(email, fetch_attachment=fetch)
        ids = {did for item in result["items"] for did in item["document_ids"]}
        return [doc for s in self.repo.list_stones()
                for doc in self.repo.list_documents(s["id"]) if doc["id"] in ids]

    def put_static(self, kind: str, filename: str, data: bytes) -> str:
        if kind == "ine":
            ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ".jpg"
            if ext not in _INE_EXTENSIONS:
                raise ValueError("Formato de INE no permitido")
            path = STATIC_PATHS["ine"] + ext
        else:
            path = STATIC_PATHS[kind]
        self.storage.put(path, data, mimetypes.guess_type(path)[0] or "application/octet-stream")
        if kind == "ine":
            try:
                self.storage.put(_INE_CURRENT_PATH, json.dumps({"path": path}).encode("utf-8"),
                                 "application/json")
            except Exception:
                log.error("No se pudo guardar el marcador privado de INE actual")
                raise
        return path
