"""Genera GMAIL_REFRESH_TOKEN con el flujo OAuth de app de escritorio.

    python -m valac_imports.scripts.gmail_auth client_secret.json [--readonly]

Pide gmail.readonly + gmail.compose (nunca gmail.send). Imprime solo las 3
líneas para .env; no escribe archivos. Borra client_secret.json al terminar.
"""
from __future__ import annotations

import argparse
import json
import sys

from valac_imports.integrations.gmail_client import SCOPE_COMPOSE, SCOPE_READONLY


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("client_secret", help="JSON del cliente OAuth tipo Desktop")
    ap.add_argument("--readonly", action="store_true", help="solo gmail.readonly")
    args = ap.parse_args(argv)

    from google_auth_oauthlib.flow import InstalledAppFlow

    scopes = [SCOPE_READONLY] if args.readonly else [SCOPE_READONLY, SCOPE_COMPOSE]
    flow = InstalledAppFlow.from_client_secrets_file(args.client_secret, scopes=scopes)
    creds = flow.run_local_server(port=0, access_type="offline", prompt="consent")
    if not creds.refresh_token:
        print("ERROR: Google no devolvió refresh_token. Revoca el acceso en "
              "https://myaccount.google.com/permissions y repite.", file=sys.stderr)
        return 1
    with open(args.client_secret, encoding="utf-8") as fh:
        info = json.load(fh)
    installed = info.get("installed") or info.get("web") or {}
    print("# Pega estas líneas en .env (no las compartas):")
    print(f"GMAIL_CLIENT_ID={installed['client_id']}")
    print(f"GMAIL_CLIENT_SECRET={installed['client_secret']}")
    print(f"GMAIL_REFRESH_TOKEN={creds.refresh_token}")
    print(f"# scopes concedidos: {' '.join(sorted(creds.scopes or scopes))}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
