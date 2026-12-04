"""Alertas push (ntfy). Con NOTIFY_DRY_RUN=1 (default) solo loguea.

Dedupe por piedra + motivo: el mismo motivo no se repite en menos de 12 h.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import requests

from valac_imports.config import Settings
from valac_imports.domain.rules import fedex_tracking_url
from valac_imports.integrations.repository import Repository

log = logging.getLogger(__name__)
DEDUPE_WINDOW = timedelta(hours=12)


class Notifier:
    def __init__(self, settings: Settings, repo: Repository, session: requests.Session | None = None):
        self.settings = settings
        self.repo = repo
        self.session = session or requests.Session()
        self.dry_run = settings.notify_dry_run or not settings.ntfy_topic

    def alert(self, stone_id: str | None, reason: str, message: str, *,
              title: str = "VALAC imports", priority: str = "default",
              now: datetime | None = None, dedupe: bool = True) -> bool:
        """True si se emitió (o se habría emitido en dry-run); False si se deduplicó."""
        now = now or datetime.now(timezone.utc)
        if dedupe:
            last = self.repo.last_alert_at(stone_id, reason)
            if last is not None and now - last < DEDUPE_WINDOW:
                return False
        channels = ["push"]
        if self.dry_run:
            log.info("[notify dry-run] %s: %s", title, message)
        else:
            url = f"{self.settings.ntfy_server.rstrip('/')}/{self.settings.ntfy_topic}"
            headers = {"Title": title.encode("utf-8"), "Priority": priority, **self.link_headers(stone_id)}
            resp = self.session.post(url, data=message.encode("utf-8"), timeout=10, headers=headers)
            resp.raise_for_status()
        self.repo.record_alert(stone_id, reason, message, channels, self.dry_run, now)
        return True

    def link_headers(self, stone_id: str | None) -> dict:
        """Tocar la notificación abre el rastreo de FedEx; botón extra al dashboard si hay URL pública."""
        if not stone_id:
            return {}
        stone = self.repo.get_stone(stone_id) or {}
        fedex = fedex_tracking_url(stone.get("tracking_number"))
        actions = []
        if fedex:
            actions.append(f"view, Ver en FedEx, {fedex}")
        if self.settings.public_url:
            actions.append(f"view, Abrir en VALAC, {self.settings.public_url.rstrip('/')}/admin/envios/{stone_id}")
        headers = {}
        if fedex or actions:
            headers["Click"] = fedex or actions[0].split(", ", 2)[2]
        if actions:
            headers["Actions"] = "; ".join(actions)
        return headers
