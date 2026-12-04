"""Reconstruye las piedras a partir de correos históricos.

    python -m valac_imports.scripts.backfill --dry-run --since 2026-11-01
    python -m valac_imports.scripts.backfill --dry-run --source dump      # correos guardados por dump_emails
    python -m valac_imports.scripts.backfill --dry-run --source fixtures

--dry-run: todo en memoria; no escribe en Supabase, Storage ni manda alertas.
Sin --dry-run escribe en Supabase (requiere SUPABASE_SERVICE_ROLE_KEY) y no
manda alertas de eventos históricos.
"""
from __future__ import annotations

import argparse
import sys
from datetime import date

from valac_imports.config import MissingConfigError, load_settings
from valac_imports.integrations.repository import InMemoryRepo, Repository
from valac_imports.jobs.engine import CollectingAlerts, Engine, days_in_state


def _progress(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def gmail_emails(settings, since: date, max_results: int):
    from valac_imports.integrations.gmail_client import GmailClient

    client = GmailClient.from_settings(settings)
    query = f"from:(nivoda.com OR fedex.com) after:{since:%Y/%m/%d}"
    sent_q = f"in:sent to:fedex.com after:{since:%Y/%m/%d} has:attachment"
    _progress("Buscando correos en Gmail…")
    ids = list(dict.fromkeys(client.list_message_ids(query, max_results)
                             + client.list_message_ids(sent_q, max_results)))
    emails = []
    for i, mid in enumerate(ids, 1):
        emails.append(client.get_email(mid))
        if i % 10 == 0 or i == len(ids):
            _progress(f"  descargados {i}/{len(ids)}")
    return sorted(emails, key=lambda e: e.date), client.get_attachment


def run(repo: Repository, emails, engine: Engine, fetch=None, verbose: bool = True, force: bool = False) -> dict:
    counts: dict[str, int] = {}
    errors = []
    marks = {"ok": "✓", "ignored": "·", "error": "✗", "skipped": "="}
    for i, email in enumerate(emails, 1):
        res = engine.process_email(email, fetch, force=force)
        counts[res.result] = counts.get(res.result, 0) + 1
        if res.result == "error":
            errors.append(f"{email.date:%Y-%m-%d} {email.subject}: {res.error}")
        if verbose:
            _progress(f"[{i:>3}/{len(emails)}] {marks.get(res.result, '?')} {email.date:%Y-%m-%d} "
                      f"{(res.parser or '-'):<26} {email.subject[:70]}")
        elif i % 10 == 0 or i == len(emails):
            _progress(f"  procesados {i}/{len(emails)}")
    return {"counts": counts, "errors": errors}


def render(repo: Repository) -> str:
    rows = [("PEDIDO", "PIEDRA", "CERT", "GUÍA", "ESTADO", "DÍAS", "PAGADO/TOTAL", "ACCIÓN")]
    for s in sorted(repo.list_stones(), key=lambda s: (not s["action_required"], s["nivoda_order"])):
        rows.append((
            s["nivoda_order"], f"{s.get('shape')} {s.get('carat')}ct {s.get('color') or ''}/{s.get('clarity') or ''}",
            f"{s.get('lab')} {s.get('cert_number')}", s.get("tracking_number") or "-", s["status"],
            str(days_in_state(s)), f"{s.get('paid_total')}/{s.get('invoice_total')}",
            (s.get("action_reason") or "") if s["action_required"] else "",
        ))
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    return "\n".join("  ".join(c.ljust(w) for c, w in zip(r, widths)).rstrip() for r in rows)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--since", type=date.fromisoformat, default=date(2026, 11, 1))
    ap.add_argument("--source", choices=("gmail", "dump", "fixtures"), default="gmail",
                    help="dump = correos ya guardados por dump_emails (sin llamar a Gmail)")
    ap.add_argument("--max", type=int, default=500)
    ap.add_argument("-q", "--quiet", action="store_true", help="sin línea por correo")
    ap.add_argument("--reprocess", action="store_true",
                    help="vuelve a leer correos ya procesados (completa datos nuevos; no duplica eventos)")
    args = ap.parse_args(argv)
    settings = load_settings()

    fetch = None
    try:
        if args.source in ("fixtures", "dump"):
            from valac_imports.scripts.fixtures import load_dir

            root = settings.local_storage_dir / "real_emails" if args.source == "dump" else None
            if root is not None and not root.is_dir():
                print("ERROR: no hay correos guardados; corre antes "
                      "python -m valac_imports.scripts.dump_emails", file=sys.stderr)
                return 2
            emails = [e for e in (load_dir(root) if root else load_dir()) if e.date.date() >= args.since]
        else:
            emails, fetch = gmail_emails(settings, args.since, args.max)
        if args.dry_run:
            repo: Repository = InMemoryRepo()
        else:
            from valac_imports.integrations.supabase_client import service_repo

            repo = service_repo(settings)
    except MissingConfigError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        if args.source == "gmail":
            print("Sin Gmail puedes probar con: --dry-run --source fixtures", file=sys.stderr)
        return 2

    alerts = CollectingAlerts()
    engine = Engine(repo, alerts, customs_port=settings.customs_port)
    summary = run(repo, emails, engine, fetch, verbose=not args.quiet, force=args.reprocess)
    mode = "DRY-RUN (nada se escribió)" if args.dry_run else "escrito en Supabase"
    print(f"{len(emails)} correo(s) desde {args.since} · {summary['counts']} · {mode}\n")
    print(render(repo))
    if summary["errors"]:
        print("\nCorreos a revisar:")
        for e in summary["errors"]:
            print(f"  - {e}")
    if alerts.sent:
        print(f"\n{len(alerts.sent)} alerta(s) que se habrían emitido (suprimidas en backfill).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
