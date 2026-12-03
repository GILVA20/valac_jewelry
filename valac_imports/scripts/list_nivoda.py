"""Lista los asuntos de correos de nivoda.com (criterio de hecho de la Fase 0).

    python -m valac_imports.scripts.list_nivoda [--max 50]

Solo imprime asuntos: nada de cuerpos ni direcciones.
"""
from __future__ import annotations

import argparse
import sys

from valac_imports.config import MissingConfigError, load_settings
from valac_imports.integrations.gmail_client import NIVODA_QUERY, GmailClient


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--max", type=int, default=50)
    ap.add_argument("--query", default=NIVODA_QUERY)
    args = ap.parse_args(argv)
    try:
        client = GmailClient.from_settings(load_settings())
    except MissingConfigError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        print("Genera las credenciales con: python -m valac_imports.scripts.gmail_auth client_secret.json",
              file=sys.stderr)
        return 2
    ids = client.list_message_ids(args.query, max_results=args.max)
    for mid in ids:
        print(client.get_subject(mid))
    print(f"-- {len(ids)} correo(s)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
