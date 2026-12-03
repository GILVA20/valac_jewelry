"""Carga correos guardados como JSON (fixtures anonimizados o sintéticos)."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from valac_imports.config import REPO_ROOT
from valac_imports.domain.models import Attachment, Email

DEFAULT_FIXTURES_DIR = REPO_ROOT / "tests" / "imports" / "fixtures"


def _attachment_bytes(a: dict) -> bytes | None:
    """`pdf_text` → PDF real con texto extraíble; `text` → bytes crudos."""
    if "pdf_text" in a:
        from valac_imports.documents.pdf_text import text_pdf

        return text_pdf(a["pdf_text"])
    if "text" in a:
        return a["text"].encode("utf-8")
    return None


def load_email(path: Path) -> Email:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    atts = tuple(
        Attachment(filename=a["filename"], mime_type=a.get("mime_type", "application/pdf"),
                   attachment_id=a.get("attachment_id"), data=_attachment_bytes(a))
        for a in raw.get("attachments", [])
    )
    return Email(
        message_id=raw["message_id"], thread_id=raw.get("thread_id", raw["message_id"]),
        sender=raw["from"], to=raw.get("to", ""), subject=raw["subject"],
        date=datetime.fromisoformat(raw["date"]), body=raw["plaintextBody"],
        label_ids=tuple(raw.get("label_ids", [])), attachments=atts,
        rfc_message_id=raw.get("rfc_message_id"),
    )


def load_dir(root: Path = DEFAULT_FIXTURES_DIR) -> list[Email]:
    return sorted((load_email(p) for p in Path(root).rglob("*.json")), key=lambda e: e.date)
