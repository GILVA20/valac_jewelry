"""Progreso en vivo de un trabajo: pasos con estado, detalle y tiempos, guardados en estudio.jobs.progress.

El código del pipeline llama `step(...)`/`done(...)` sin saber si corre dentro de un trabajo: si no hay uno
activo en este hilo (pruebas, CLI), las llamadas no hacen nada.
"""
from __future__ import annotations

import logging
import threading
from typing import Any

from .repo import utcnow

log = logging.getLogger(__name__)

_local = threading.local()


class Reporter:
    def __init__(self, repo: Any, job_id: str) -> None:
        self.repo = repo
        self.job_id = job_id
        self.steps: list[dict[str, Any]] = []
        self._column_ok = True

    def _find(self, key: str) -> dict[str, Any] | None:
        return next((s for s in self.steps if s["key"] == key), None)

    def step(self, key: str, label: str, detail: str = "") -> None:
        now = utcnow().isoformat()
        for other in self.steps:
            if other["status"] == "running" and other["key"] != key:
                other.update(status="done", finished_at=now)
        current = self._find(key)
        if current is None:
            self.steps.append({"key": key, "label": label, "status": "running", "detail": detail,
                               "started_at": now, "finished_at": None})
        else:
            current.update(label=label, status="running", detail=detail or current["detail"])
        self._save()

    def finish(self, key: str, status: str, detail: str | None = None) -> None:
        current = self._find(key)
        if current is None:
            return
        current["status"] = status
        current["finished_at"] = utcnow().isoformat()
        if detail is not None:
            current["detail"] = detail
        self._save()

    def fail_running(self, detail: str) -> None:
        running = [s for s in self.steps if s["status"] == "running"]
        for s in running:
            self.finish(s["key"], "error", detail)
        if not running:
            self.steps.append({"key": "error", "label": "Error", "status": "error", "detail": detail,
                               "started_at": utcnow().isoformat(), "finished_at": utcnow().isoformat()})
            self._save()

    def close_running(self) -> None:
        for s in self.steps:
            if s["status"] == "running":
                s.update(status="done", finished_at=utcnow().isoformat())
        self._save()

    def _save(self) -> None:
        current = next((s for s in reversed(self.steps) if s["status"] == "running"), None)
        summary = ""
        if current is not None:
            summary = current["label"] + (f" · {current['detail']}" if current["detail"] else "")
        try:
            if self._column_ok:
                self.repo.update_job(self.job_id, progress=[dict(s) for s in self.steps], message=summary[:500])
            else:
                self.repo.update_job(self.job_id, message=summary[:500])
        except Exception as exc:
            # Sin la migración 013 no existe la columna `progress`: se sigue mostrando el paso actual en `message`.
            if self._column_ok and "progress" in str(exc):
                log.warning("estudio.jobs no tiene la columna progress (falta la migración 013)")
                self._column_ok = False
                self._save()
            else:
                log.warning("No pude guardar el progreso del trabajo %s: %s", self.job_id, exc)


def activate(reporter: Reporter | None) -> None:
    _local.reporter = reporter


def current() -> Reporter | None:
    return getattr(_local, "reporter", None)


def step(key: str, label: str, detail: str = "") -> None:
    reporter = current()
    if reporter is not None:
        reporter.step(key, label, detail)


def done(key: str, detail: str | None = None) -> None:
    reporter = current()
    if reporter is not None:
        reporter.finish(key, "done", detail)


def warn(key: str, detail: str) -> None:
    reporter = current()
    if reporter is not None:
        reporter.finish(key, "warning", detail)


def skip(key: str, label: str, detail: str) -> None:
    reporter = current()
    if reporter is not None:
        reporter.step(key, label, detail)
        reporter.finish(key, "skipped", detail)
