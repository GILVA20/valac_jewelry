from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Any, Callable

from . import progress
from .repo import JobRec, Repo, utcnow

log = logging.getLogger(__name__)

# Heroku reinicia los dynos cada ~24 h: un job que murió así se queda en running para siempre.
STALE_AFTER = timedelta(minutes=30)


def _stale(job: JobRec) -> bool:
    return job.created_at is not None and utcnow() - job.created_at > STALE_AFTER


class JobRunner:
    """Un solo hilo de trabajo en el dyno web (Heroku corta requests a los 30 s); estado en estudio.jobs."""

    def __init__(self, repo: Repo, notify: Callable[[str], None] | None = None, sync: bool = False) -> None:
        self.repo = repo
        self.notify = notify
        self.sync = sync
        self._executor = None if sync else ThreadPoolExecutor(max_workers=1, thread_name_prefix="estudio-job")
        self._lock = threading.Lock()

    def submit(self, kind: str, fn: Callable[[], str | None], args: dict[str, Any] | None = None,
               dedupe: bool = False) -> str:
        args = args or {}
        with self._lock:
            if dedupe:
                for job in self.repo.active_jobs(kind):
                    if job.args == args and not _stale(job):
                        return job.id
            job_id = self.repo.create_job(kind, args).id
        if self._executor is None:
            self._run(job_id, kind, fn)
        else:
            self._executor.submit(self._run, job_id, kind, fn)
        return job_id

    def _run(self, job_id: str, kind: str, fn: Callable[[], str | None]) -> None:
        self.repo.update_job(job_id, status="running", started_at=utcnow())
        reporter = progress.Reporter(self.repo, job_id)
        progress.activate(reporter)
        try:
            message = fn() or "ok"
        except Exception as exc:
            log.exception("Job %s (%s) falló", job_id, kind)
            summary = f"{type(exc).__name__}: {str(exc)[:300]}"
            reporter.fail_running(str(exc)[:300])
            self.repo.update_job(job_id, status="error", message=summary, finished_at=utcnow())
            if self.notify is not None:
                try:
                    self.notify(f"Falló '{kind}': {summary}")
                except Exception:
                    log.exception("No pude avisar el error del job %s por WhatsApp", job_id)
            return
        finally:
            progress.activate(None)
        reporter.close_running()
        self.repo.update_job(job_id, status="done", message=str(message)[:2000], finished_at=utcnow())

    def get(self, job_id: str) -> JobRec | None:
        return self.repo.get_job(job_id)

    def latest_for(self, kind: str, args: dict[str, Any]) -> JobRec | None:
        """Último trabajo de ese tipo y argumentos (para retomar el progreso al recargar la página)."""
        for job in self.repo.recent_jobs(kind, 20):
            if all(job.args.get(k) == v for k, v in args.items()):
                if job.status in ("queued", "running") and _stale(job):
                    return None
                return job
        return None
