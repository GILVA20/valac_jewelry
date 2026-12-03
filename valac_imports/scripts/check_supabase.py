"""Verifica la conexión a Supabase para valac-imports (sin imprimir secretos).

    python -m valac_imports.scripts.check_supabase
"""
from __future__ import annotations

import sys

from valac_imports.config import MissingConfigError, load_settings

TABLES = ("stones", "stone_events", "documents", "payments", "payment_allocations",
          "processed_messages", "alerts", "sync_state")


def main() -> int:
    settings = load_settings()
    try:
        from valac_imports.integrations.supabase_client import service_client

        client = service_client(settings)
    except MissingConfigError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    ok = True
    for t in TABLES:
        try:
            client.schema("imports").table(t).select("*", count="exact").limit(0).execute()
            print(f"OK   imports.{t}")
        except Exception as exc:  # noqa: BLE001 - diagnóstico
            ok = False
            print(f"FAIL imports.{t}: {type(exc).__name__}: {str(exc)[:160]}")
    try:
        buckets = {b.name: b for b in client.storage.list_buckets()}
        b = buckets.get(settings.storage_bucket)
        if b is None:
            ok = False
            print(f"FAIL bucket {settings.storage_bucket}: no existe")
        elif b.public:
            ok = False
            print(f"FAIL bucket {settings.storage_bucket}: es PÚBLICO, debe ser privado")
        else:
            print(f"OK   bucket {settings.storage_bucket} (privado)")
    except Exception as exc:  # noqa: BLE001
        ok = False
        print(f"FAIL storage: {type(exc).__name__}")
    if not ok:
        print("Si ves PGRST106 / 'schema must be one of': agrega `imports` en Exposed schemas.")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
