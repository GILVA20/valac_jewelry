"""Guarda correos reales de Nivoda/FedEx en local para ajustar los parsers.

    python -m valac_imports.scripts.dump_emails --since 2026-11-01

Escribe en tmp_imports/real_emails/ (ignorado por git). Contiene datos
personales: no se commitea ni se comparte. De aquí se crean fixtures
anonimizados en tests/imports/fixtures/.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date

from valac_imports.config import MissingConfigError, load_settings
from valac_imports.documents.pdf_text import is_pdf, pdf_text
from valac_imports.integrations.gmail_client import GmailClient
from valac_imports.parsers.base import find_parser

SKIP_SUBJECTS = re.compile(r"Producto no disponible|solicitud de reserva|reserva ha caducado|"
                           r"solicitud de informaci[oó]n|gemas de laboratorio ya est", re.IGNORECASE)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--since", type=date.fromisoformat, default=date(2026, 11, 1))
    ap.add_argument("--max", type=int, default=200)
    args = ap.parse_args(argv)
    settings = load_settings()
    try:
        client = GmailClient.from_settings(settings)
    except MissingConfigError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    out = settings.local_storage_dir / "real_emails"
    out.mkdir(parents=True, exist_ok=True)
    query = f"from:(nivoda.com OR fedex.com) after:{args.since:%Y/%m/%d}"
    ids = client.list_message_ids(query, args.max)
    ids += client.list_message_ids(f"in:sent to:fedex.com after:{args.since:%Y/%m/%d}", args.max)
    saved = 0
    for mid in dict.fromkeys(ids):
        email = client.get_email(mid)
        if SKIP_SUBJECTS.search(email.subject):
            continue
        atts = []
        for a in email.attachments:
            item = {"filename": a.filename, "mime_type": a.mime_type, "size": a.size}
            if a.attachment_id and is_pdf(a.filename, a.mime_type):
                item["pdf_text"] = pdf_text(client.get_attachment(mid, a.attachment_id)).splitlines()
            atts.append(item)
        parser = find_parser(email)
        record = {
            "message_id": email.message_id, "thread_id": email.thread_id, "from": email.sender,
            "to": email.to, "subject": email.subject, "date": email.date.isoformat(),
            "label_ids": list(email.label_ids), "parser": parser.name if parser else None,
            "plaintextBody": email.body, "attachments": atts,
        }
        name = f"{email.date:%Y%m%d}_{re.sub(r'[^A-Za-z0-9]+', '_', email.subject)[:60]}_{mid}.json"
        (out / name).write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        saved += 1
        print(f"{'+' if parser else '?'} {email.date:%Y-%m-%d}  {(parser.name if parser else '-'):<22} {email.subject[:80]}")
    print(f"-- {saved} correo(s) guardados en {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
