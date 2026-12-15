"""Cliente de Supabase seguro para el dyno web: uno por hilo y reintento si la conexión se cae.

El cliente httpx de supabase-py no aguanta dos hilos a la vez (el trabajo de fondo y una página del panel):
el 15 dic en producción eso dio `httpx.RemoteProtocolError: Server disconnected`. También pasa cuando Supabase
cierra una conexión que llevaba rato sin uso. Aquí cada hilo tiene su propio cliente y cada consulta se
reintenta una vez si la conexión se cayó.
"""
from __future__ import annotations

import logging
import threading
from typing import Any, Callable

log = logging.getLogger(__name__)

RETRIES = 2


def _is_connection_drop(exc: Exception) -> bool:
    names = {cls.__name__ for cls in type(exc).__mro__}
    return bool(names & {"RemoteProtocolError", "ConnectError", "ReadError", "WriteError", "PoolTimeout",
                         "ConnectionResetError", "ReadTimeout"})


class _RetryingQuery:
    def __init__(self, builder: Any) -> None:
        self._builder = builder

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._builder, name)
        if name == "execute":
            return lambda: _execute(attr)
        if callable(attr):
            def chained(*args: Any, **kwargs: Any) -> Any:
                result = attr(*args, **kwargs)
                return _RetryingQuery(result) if hasattr(result, "execute") else result
            return chained
        return attr


def _execute(execute: Callable[[], Any]) -> Any:
    for attempt in range(RETRIES + 1):
        try:
            return execute()
        except Exception as exc:
            if attempt == RETRIES or not _is_connection_drop(exc):
                raise
            log.warning("Supabase cortó la conexión (%s); reintento %s", type(exc).__name__, attempt + 1)
    raise AssertionError("inalcanzable")


class ThreadLocalClient:
    """Misma interfaz que el cliente de supabase-py (`schema`, `table`), con un cliente real por hilo."""

    def __init__(self, factory: Callable[[], Any]) -> None:
        self._factory = factory
        self._local = threading.local()

    def _get(self) -> Any:
        client = getattr(self._local, "client", None)
        if client is None:
            client = self._local.client = self._factory()
        return client

    def schema(self, name: str) -> ThreadLocalClient:
        self._get().schema(name)
        return self

    def table(self, name: str) -> _RetryingQuery:
        return _RetryingQuery(self._get().table(name))
