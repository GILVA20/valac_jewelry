"""¿Dónde va mi guía? Consulta FedEx vía 17TRACK o la Track API (según FEDEX_TRACKER).

    python -m valac_imports.scripts.track 385527340823 [otra_guía ...]

Solo lectura: no escribe en Supabase. Con 17TRACK, la primera consulta de una
guía la registra (gasta 1 del cupo) y los datos aparecen unos minutos después.
"""
from __future__ import annotations

import argparse
import sys

from valac_imports.config import MissingConfigError, load_settings, make_tracker
from valac_imports.domain.fedex_rules import classify_scan
from valac_imports.integrations.fedex_client import FedexError


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("tracking", nargs="+")
    args = ap.parse_args(argv)
    settings = load_settings()
    mode = settings.fedex_tracker if settings.fedex_tracker != "api" else f"api {settings.fedex_env}"
    try:
        client = make_tracker(settings)
        results = client.track(args.tracking)
    except MissingConfigError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except FedexError as exc:
        print(f"ERROR FedEx: {exc}", file=sys.stderr)
        return 1
    for number in args.tracking:
        info = results.get(number)
        print(f"\n== {number} ({mode})")
        if info is None or info.error:
            print(f"   sin datos: {info.error if info else 'no encontrada'}")
            continue
        if not info.scans:
            print(f"   0 escaneos: {info.latest_description or 'sin datos todavía'}")
        if info.estimated_delivery:
            print(f"   entrega estimada: {info.estimated_delivery:%Y-%m-%d %H:%M}")
        for s in info.scans:
            mapped = classify_scan(s.event_type, s.description, s.exception, s.city, settings.customs_port)
            print(f"   {s.at:%Y-%m-%d %H:%M}  {s.event_type:<3} {s.description[:55]:<55} {s.location:<28} → {mapped}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
