from __future__ import annotations

import argparse
import dataclasses
import logging
import sys
from datetime import date

from .config import Config


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m valac_estudio.cli", description="VALAC Estudio de contenido")
    sub = parser.add_subparsers(dest="cmd", required=True)
    daily = sub.add_parser("daily", help="Genera y entrega el paquete del día (lo corre Heroku Scheduler)")
    daily.add_argument("--date", help="AAAA-MM-DD (default: hoy en TZ_NAME)")
    daily.add_argument("--dry-run", action="store_true", help="No envía WhatsApp; imprime los mensajes")
    daily.add_argument("--force", action="store_true", help="Rehace el paquete aunque ya exista")
    command = sub.add_parser("command", help="Prueba un comando de WhatsApp sin WhatsApp")
    command.add_argument("text")
    command.add_argument("--dry-run", action="store_true", help="No envía WhatsApp; imprime las respuestas")
    sub.add_parser("check", help="Muestra qué variables faltan para operar en real")
    args = parser.parse_args(argv)

    from dotenv import load_dotenv

    load_dotenv()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for noisy in ("hpack", "httpcore", "httpx"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    cfg = Config.from_env()
    if getattr(args, "dry_run", False) and cfg.whatsapp_mode == "cloud":
        cfg = dataclasses.replace(cfg, whatsapp_mode="dry_run")

    if args.cmd == "check":
        missing = cfg.missing_for_production()
        print("Todo listo." if not missing else "Faltan: " + ", ".join(missing))
        return 1 if missing else 0

    from .services import build_services

    services = build_services(cfg, sync_jobs=True)
    if args.cmd == "daily":
        from .daily import run_daily

        day = date.fromisoformat(args.date) if args.date else cfg.today()
        try:
            print(run_daily(services, day, force=args.force))
        except Exception as exc:
            logging.exception("El paquete diario falló")
            try:
                services.wa.send_text(f"Falló el paquete del {day.isoformat()}: {type(exc).__name__}: {str(exc)[:300]}")
            except Exception:
                logging.exception("Tampoco pude avisar por WhatsApp (¿ventana de 24 h cerrada?)")
            return 1
        return 0

    from .commands import handle

    print(handle(services, args.text))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
