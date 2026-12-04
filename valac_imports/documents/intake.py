"""Entrada de documentos: adjuntos de Gmail y subidas manuales → Storage + tabla documents."""
from __future__ import annotations

import logging
import mimetypes
import re

from valac_imports.domain.models import Email
from valac_imports.integrations.repository import Repository
from valac_imports.integrations.storage import Storage, sha256

log = logging.getLogger(__name__)

STATIC_PATHS = {"ine": "static/ine", "csf": "static/csf.pdf", "firma": "static/firma.png"}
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
    for ext in (".jpg", ".jpeg", ".png", ".pdf"):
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

    def ingest_email_attachments(self, email: Email, stone: dict | None, fetch=None) -> list[dict]:
        if stone is None:
            return []
        stored = []
        for att in email.attachments:
            kind = classify(att.filename)
            if kind is None or att.filename.lower().endswith(".zip"):
                log.info("adjunto sin clasificar ignorado: %s", att.filename)
                continue
            data = att.data
            if data is None:
                if fetch is None or not att.attachment_id:
                    log.warning("no se pudo descargar %s (sin fetch)", att.filename)
                    continue
                data = fetch(email.message_id, att.attachment_id)
            doc, _ = self.store(stone, kind, att.filename, data, "gmail", email.message_id)
            stored.append(doc)
        return stored

    def put_static(self, kind: str, filename: str, data: bytes) -> str:
        if kind == "ine":
            ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ".jpg"
            path = STATIC_PATHS["ine"] + ext
        else:
            path = STATIC_PATHS[kind]
        self.storage.put(path, data, mimetypes.guess_type(path)[0] or "application/octet-stream")
        return path
