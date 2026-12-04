"""Worker: APScheduler con los 5 jobs (arquitectura §9).

    python -m valac_imports.worker            # bloqueante
    python -m valac_imports.worker --once     # corre cada job una vez y sale

Cada job es idempotente; max_instances=1 + coalesce evitan ejecuciones
traslapadas. advance_states corre dentro de cada poll (engine).
"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime, timezone

from valac_imports.config import MissingConfigError, load_settings
from valac_imports.domain import states as S

log = logging.getLogger("valac_imports.worker")


def job_poll_gmail(rt) -> None:
    if rt.gmail is None:
        log.info("poll_gmail omitido: sin credenciales de Gmail")
        return
    from valac_imports.jobs.poll_gmail import poll_gmail

    poll_gmail(rt.engine, rt.gmail)


def job_poll_fedex(rt) -> None:
    if rt.fedex is None:
        log.info("poll_fedex omitido: sin credenciales de FedEx")
        return
    from valac_imports.jobs.poll_fedex import poll_fedex

    poll_fedex(rt.engine, rt.fedex, datetime.now(timezone.utc))


def job_build_pending(rt) -> None:
    """build_package para piedras en DOCS_PENDING (documentos que llegaron después)."""
    for stone in rt.repo.list_stones():
        if stone["status"] != S.DOCS_PENDING:
            continue
        for ev in rt.builder.retry(stone["id"]):
            rt.engine.transition(rt.repo.get_stone(stone["id"]), ev)


def job_daily_digest(rt) -> None:
    from valac_imports.jobs.daily import daily_digest

    daily_digest(rt.repo, rt.alerts, datetime.now(timezone.utc), rt.settings.simplified_limit_usd)


JOBS = (job_poll_gmail, job_poll_fedex, job_build_pending, job_daily_digest)


def _safe(fn, rt):
    def run():
        try:
            fn(rt)
        except Exception:  # noqa: BLE001 - un job fallido no tumba el scheduler; queda en logs
            log.exception("job %s falló", fn.__name__)
    run.__name__ = fn.__name__
    return run


def build_scheduler(rt):
    from apscheduler.schedulers.blocking import BlockingScheduler

    tz = rt.settings.timezone
    sched = BlockingScheduler(timezone=tz, job_defaults={"max_instances": 1, "coalesce": True,
                                                         "misfire_grace_time": 300})
    sched.add_job(_safe(job_poll_gmail, rt), "cron", minute="*/10", hour="6-23", id="poll_gmail")
    sched.add_job(_safe(job_poll_fedex, rt), "interval", minutes=10, id="poll_fedex")  # is_due decide por piedra
    sched.add_job(_safe(job_build_pending, rt), "interval", hours=1, id="build_package")
    sched.add_job(_safe(job_daily_digest, rt), "cron", hour=8, minute=30, id="daily_digest")
    return sched


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--once", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        from valac_imports.services import build_runtime

        rt = build_runtime(load_settings())
    except MissingConfigError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if args.once:
        for job in JOBS:
            _safe(job, rt)()
        return 0
    sched = build_scheduler(rt)
    log.info("worker iniciado: %s", [j.id for j in sched.get_jobs()])
    sched.start()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
