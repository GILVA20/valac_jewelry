from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Callable
from urllib.parse import unquote, urlsplit

from valac_imports.domain.models import Email
from valac_imports.documents.pdf_text import pdf_text
from valac_imports.integrations.document_links import (
    MAX_PDF_BYTES, DocumentDownloadError, download_pdf, email_pdf_links,
    validate_pdf, validate_url,
)
from valac_imports.integrations.storage import sha256

if TYPE_CHECKING:
    from valac_imports.documents.intake import DocumentService

log = logging.getLogger(__name__)
_PATTERNS = {
    "nivoda_order": re.compile(r"(?<![A-Z0-9])NIV-\d{4}-\d+(?:-\d+)?(?![A-Z0-9-])", re.I),
    "nivoda_invoice": re.compile(r"(?<![A-Z0-9])NL-\d+(?![A-Z0-9])", re.I),
    "commercial_invoice": re.compile(r"(?<![A-Z0-9])NL-MX\d+(?![A-Z0-9])", re.I),
    "proforma": re.compile(r"(?<![A-Z0-9])PF-\d+(?![A-Z0-9])", re.I),
}
_MANUAL = re.compile(r"(?:^|[^a-z0-9])(?:ine|csf|firma|signature|passport)(?:$|[^a-z0-9])", re.I)
_KINDS = {"nivoda_invoice", "commercial_invoice", "proforma", "certificate", "payment_receipt"}


def _contains(text: str, value: str) -> bool:
    return bool(re.search(r"(?<![A-Z0-9])" + re.escape(value) + r"(?![A-Z0-9])", text, re.I))


def _evidence(text: str, stones: list[dict]) -> tuple[set[str] | None, bool]:
    groups: list[set[str]] = []
    unmapped: list[str] = []
    for field, pattern in _PATTERNS.items():
        refs = {m.group().upper() for m in pattern.finditer(text)}
        if not refs:
            continue
        matches: set[str] = set()
        for ref in refs:
            found = {
                s["id"] for s in stones
                if str(s.get(field) or "").upper() == ref
                or (field == "nivoda_order" and ref.count("-") == 2
                    and s["nivoda_order"].upper().startswith(ref + "-"))
            }
            if not found:
                if field == "nivoda_order":
                    return set(), True
                unmapped.append(field)
            matches.update(found)
        if matches:
            groups.append(matches)
    certs = {str(s["cert_number"]).upper() for s in stones if s.get("cert_number")}
    mentioned = {c for c in certs if _contains(text, c)}
    explicit = set(re.findall(r"(?<![A-Z0-9])LG\d+(?![A-Z0-9])", text.upper()))
    explicit.update(re.findall(r"\b(?:GIA|IGI|HRD)[ _:#-]+(\d{8,12})\b", text.upper()))
    if explicit - certs:
        return set(), True
    if mentioned:
        groups.append({s["id"] for s in stones if str(s.get("cert_number") or "").upper() in mentioned})
    trackings = {s["id"] for s in stones if s.get("tracking_number")
                 and _contains(text, str(s["tracking_number"]))}
    if trackings:
        groups.append(trackings)
    if not groups:
        return (set(), True) if unmapped else (None, False)
    intersection = set.intersection(*groups)
    if any(s.get(field) for s in stones if s["id"] in intersection
           for field in unmapped):
        return set(), True
    return intersection, not bool(intersection)


def resolve_document(stones: list[dict], kind: str, filename: str, text: str,
                     context: str) -> tuple[list[dict], str | None]:
    references = filename + "\n" + text
    own, conflict = _evidence(filename + "\n" + text, stones)
    matching_stones = stones
    if conflict and kind != "certificate":
        contextual, context_conflict = _evidence(context, stones)
        if not context_conflict and contextual and len(contextual) == 1:
            target = next(s for s in stones if s["id"] in contextual)
            extra = {}
            for field in ("commercial_invoice", "nivoda_invoice", "proforma"):
                refs = {m.group().upper() for m in _PATTERNS[field].finditer(references)}
                if len(refs) == 1 and not target.get(field):
                    extra[field] = next(iter(refs))
            # A new invoice number may be anchored to ONE independently verified stone.
            # These temporary lookup fields are never persisted as workflow metadata.
            matching_stones = [{**s, **extra} if s["id"] == target["id"] else s for s in stones]
            own, conflict = _evidence(references, matching_stones)
    named, _ = _evidence(filename, matching_stones)
    content, _ = _evidence(text, matching_stones)
    if conflict:
        return [], "conflicting_or_unknown_document_references"
    if named and content:
        own = named & content
    if own is not None and not own:
        return [], "conflicting_document_references"
    if kind == "certificate":
        cert_matches = [s for s in stones if s.get("cert_number")
                        and _contains(filename + "\n" + text, str(s["cert_number"]))]
        numbers = {s["cert_number"] for s in cert_matches}
        if not cert_matches or len(numbers) != len(cert_matches):
            return [], "certificate_number_missing_or_ambiguous"
        labs = set(re.findall(r"\b(GIA|IGI|HRD)\b", (filename + " " + text).replace("_", " "), re.I))
        if labs and any(str(s.get("lab") or "").upper() not in {v.upper() for v in labs}
                        for s in cert_matches):
            return [], "certificate_lab_conflict"
        ids = {s["id"] for s in cert_matches}
        if own is not None and not ids.issubset(own):
            return [], "certificate_reference_conflict"
        return cert_matches, None
    if own:
        targets = [s for s in stones if s["id"] in own]
        if len(targets) > 1 and not all(
            any(s.get(field) and _contains(references, str(s[field]))
                for field in (*_PATTERNS, "tracking_number", "cert_number"))
            for s in targets
        ):
            return [], "shared_order_without_item_level_evidence"
        return targets, None
    contextual, conflict = _evidence(context, stones)
    if conflict or not contextual or len(contextual) != 1:
        return [], "ambiguous_or_missing_document_association"
    return [s for s in stones if s["id"] in contextual], None


def recover_email(service: DocumentService, email: Email, *,
                  fetch_attachment: Callable[[str, str], bytes] | None = None,
                  fetch_link: Callable[[str], bytes] = download_pdf,
                  dry_run: bool = False, allow_network: bool = True) -> dict:
    from valac_imports.documents.intake import classify, safe_name

    stones = service.repo.list_stones()
    context = email.subject + "\n" + email.body
    items: list[dict] = []

    def report(reference: str, status: str, reason: str | None = None,
               kind: str | None = None, targets: list[dict] | None = None,
               document_ids: list[str] | None = None) -> None:
        ids = [s["id"] for s in targets or []]
        items.append({"reference": reference, "status": status, "reason": reason,
                      "kind": kind, "stone_ids": ids, "document_ids": document_ids or []})
        if status in {"error", "ambiguous", "unavailable"}:
            log.warning("document recovery message=%s reference=%s result=%s reason=%s",
                        email.message_id, reference, status, reason)
            if not dry_run:
                try:
                    for sid in ids or [None]:
                        service.repo.add_event(
                            sid, "DOCUMENT_RECOVERY_FAILED", None, None, "system",
                            f"document_recovery:{email.message_id}:{reference}:{reason}",
                            {"reason": reason, "reference": reference}, email.date,
                        )
                except Exception:
                    log.error("document recovery audit unavailable message=%s", email.message_id)

    def ingest(reference: str, filename: str, data: bytes, mime: str) -> None:
        validate_pdf(data, mime)
        text = pdf_text(data)
        kind = classify(filename)
        if kind is None:
            if re.search(r"\b(?:GIA|IGI|HRD)\b", text) and re.search(r"report|certific", text, re.I):
                kind = "certificate"
            elif re.search(r"commercial\s+invoice|factura\s+comercial", text, re.I):
                kind = "commercial_invoice"
            elif re.search(r"\bproforma\b", text, re.I):
                kind = "proforma"
            elif _PATTERNS["nivoda_invoice"].search(text):
                kind = "nivoda_invoice"
            elif re.search(r"\binvoice\b|\bfactura\b", text, re.I):
                kind = "nivoda_invoice"
            elif _PATTERNS["nivoda_invoice"].search(email.subject):
                kind = "nivoda_invoice"
            else:
                kind = classify(email.subject)
        if kind not in _KINDS:
            report(reference, "ignored", "unclassified_pdf")
            return
        targets, reason = resolve_document(stones, kind, filename, text, context)
        if reason:
            report(reference, "ambiguous", reason, kind)
            return
        document_ids = []
        created = False
        for stone in targets:
            existing = next((d for d in service.repo.list_documents(stone["id"])
                             if d["kind"] == kind and d["sha256"] == sha256(data)), None)
            if existing is not None:
                document_ids.append(existing["id"])
                continue
            if dry_run:
                created = True
                continue
            doc, new = service.store(stone, kind, filename, data, "gmail", email.message_id)
            document_ids.append(doc["id"])
            created |= new
        report(reference, ("would_store" if dry_run else "stored") if created else "duplicate",
               kind=kind, targets=targets, document_ids=document_ids)

    for index, att in enumerate(email.attachments):
        reference = f"attachment:{index}"
        if _MANUAL.search(att.filename):
            report(reference, "ignored", "manual_document_only")
            continue
        if att.filename.lower().endswith(".zip"):
            continue
        if not att.filename.lower().endswith(".pdf") and att.mime_type != "application/pdf":
            continue
        try:
            if att.size > MAX_PDF_BYTES:
                raise DocumentDownloadError("pdf_too_large")
            data = att.data
            if data is None:
                if not allow_network or fetch_attachment is None or not att.attachment_id:
                    report(reference, "unavailable", "original_attachment_bytes_missing")
                    continue
                data = fetch_attachment(email.message_id, att.attachment_id)
            ingest(reference, safe_name(att.filename), data, att.mime_type)
        except DocumentDownloadError as exc:
            report(reference, "error", str(exc))
        except Exception:
            # Provider exceptions may contain signed URLs or OAuth details.
            report(reference, "error", "attachment_fetch_or_storage_failed")

    for url in email_pdf_links(email.body):
        reference = "link:" + sha256(url.encode())[:16]
        try:
            url = validate_url(url)
            if not allow_network or dry_run:
                report(reference, "unavailable", "link_not_fetched_offline_or_dry_run")
                continue
            data = fetch_link(url)
            filename = unquote(urlsplit(url).path.rsplit("/", 1)[-1]) or "document.pdf"
            if not filename.lower().endswith(".pdf"):
                filename += ".pdf"
            ingest(reference, safe_name(filename), data, "application/pdf")
        except DocumentDownloadError as exc:
            report(reference, "error", str(exc))
        except Exception:
            report(reference, "error", "link_fetch_or_storage_failed")
    return {"message_id": email.message_id, "dry_run": dry_run, "items": items}
