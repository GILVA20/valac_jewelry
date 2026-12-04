from __future__ import annotations

import argparse
import json
import logging
from collections.abc import Callable, Iterable
from datetime import date, datetime
from pathlib import Path

from valac_imports.documents.intake import DocumentService
from valac_imports.domain.models import Attachment, Email
from valac_imports.integrations.repository import InMemoryRepo, STONE_DEFAULTS
from valac_imports.integrations.storage import Storage

log = logging.getLogger(__name__)


class _NoWriteStorage(Storage):
    def put(self, path: str, data: bytes, content_type: str) -> str:
        raise RuntimeError("dry_run_write_forbidden")

    def get(self, path: str) -> bytes:
        raise RuntimeError("dry_run_storage_read_forbidden")

    def exists(self, path: str) -> bool:
        raise RuntimeError("dry_run_storage_read_forbidden")

    def signed_url(self, path: str) -> str | None:
        return None


def load_dump(root: Path, since: date, max_results: int) -> list[Email]:
    if not root.is_dir():
        raise ValueError("dump_directory_missing")
    emails = []
    for path in sorted(root.rglob("*.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        when = datetime.fromisoformat(raw["date"])
        if when.date() < since:
            continue
        # dump_emails saves extracted text, NOT original PDF bytes. Never manufacture invoices.
        attachments = tuple(
            Attachment(filename=a["filename"], mime_type=a.get("mime_type", "application/pdf"),
                       size=int(a.get("size", 0)), attachment_id=a.get("attachment_id"))
            for a in raw.get("attachments", [])
        )
        emails.append(Email(
            message_id=raw["message_id"], thread_id=raw.get("thread_id", ""),
            sender=raw["from"], subject=raw["subject"], date=when,
            body=raw.get("plaintextBody", ""), to=raw.get("to", ""),
            label_ids=tuple(raw.get("label_ids", [])), attachments=attachments,
        ))
        if len(emails) >= max_results:
            break
    return sorted(emails, key=lambda e: e.date)


def run(documents: DocumentService, emails: Iterable[Email], *,
        fetch_attachment: Callable[[str, str], bytes] | None = None,
        dry_run: bool = False, allow_network: bool = True) -> dict:
    counts: dict[str, int] = {}
    results = []
    seen: set[str] = set()
    for email in emails:
        if email.message_id in seen:
            continue
        seen.add(email.message_id)
        result = documents.recover_email(email, fetch_attachment=fetch_attachment,
                                         dry_run=dry_run, allow_network=allow_network)
        results.append(result)
        for item in result["items"]:
            counts[item["status"]] = counts.get(item["status"], 0) + 1
    return {"dry_run": dry_run, "counts": counts, "messages": results}


def main(argv: list[str] | None = None) -> int:
    from valac_imports.config import load_settings

    ap = argparse.ArgumentParser(description="Recover documents only; never replay states or create drafts.")
    ap.add_argument("--source", choices=("dump", "gmail"), required=True)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--since", type=date.fromisoformat, default=date(2026, 11, 1))
    ap.add_argument("--max", type=int, default=500)
    ap.add_argument("--dump-dir", type=Path)
    ap.add_argument("--stones-json", type=Path,
                    help="Offline JSON array of existing stones for dump dry-run; IDs must be preserved.")
    args = ap.parse_args(argv)
    if args.max < 1:
        ap.error("--max must be positive")
    settings = load_settings()
    try:
        fetch = None
        if args.source == "dump":
            emails = load_dump(args.dump_dir or settings.local_storage_dir / "real_emails",
                               args.since, args.max)
        else:
            from valac_imports.scripts.backfill import gmail_emails

            emails, fetch = gmail_emails(settings, args.since, args.max)
        if args.dry_run and args.source == "dump":
            repo = InMemoryRepo()
            if args.stones_json:
                for stone in json.loads(args.stones_json.read_text(encoding="utf-8")):
                    repo.stones[stone["id"]] = {**STONE_DEFAULTS, **stone}
            else:
                log.warning("offline dry-run has no stone snapshot; associations cannot be verified")
            storage: Storage = _NoWriteStorage()
        else:
            from valac_imports.integrations.repository import SupabaseRepo
            from valac_imports.integrations.storage import SupabaseStorage
            from valac_imports.integrations.supabase_client import service_client

            client = service_client(settings)
            repo = SupabaseRepo(client)
            storage = _NoWriteStorage() if args.dry_run else SupabaseStorage(client, settings.storage_bucket)
        summary = run(DocumentService(repo, storage), emails, fetch_attachment=fetch,
                      dry_run=args.dry_run, allow_network=args.source == "gmail")
    except Exception:
        log.error("document recovery setup/repository failed; check configuration and input format")
        return 2
    print(json.dumps(summary, ensure_ascii=False))
    return 1 if any(summary["counts"].get(s) for s in ("error", "ambiguous", "unavailable")) else 0


if __name__ == "__main__":
    raise SystemExit(main())
