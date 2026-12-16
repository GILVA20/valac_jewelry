"""Dobles de prueba de alta fidelidad para el Estudio (sin red).

FakeSupabase emula el cliente supabase-py/PostgREST que usa SupabaseRepo y SupabaseCatalog. El esquema del
schema `estudio` se lee de migrations/012_estudio_schema.sql, así que el doble falla igual que la base real si
el código usa una columna que la migración no tiene, viola un unique/PK/NOT NULL/CHECK o manda un valor a una
columna identity. Los payloads pasan por json.dumps como en httpx: un `date` sin serializar truena igual.

FakeHTTP emula Supabase Storage (REST), la Graph API de Meta (mensajes y descarga de media) y la descarga de
fotos del catálogo, con un registro de llamadas para aserciones.
"""
from __future__ import annotations

import copy
import itertools
import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from postgrest.exceptions import APIError

MIGRATION = Path(__file__).resolve().parents[2] / "migrations" / "012_estudio_schema.sql"


@dataclass
class Column:
    name: str
    not_null: bool = False
    identity: bool = False
    default: Any = None
    has_default: bool = False
    allowed: tuple[str, ...] | None = None


@dataclass
class TableDef:
    name: str
    columns: dict[str, Column] = field(default_factory=dict)
    primary_key: tuple[str, ...] = ()
    uniques: list[tuple[str, ...]] = field(default_factory=list)


def _parse_default(raw: str) -> Any:
    raw = raw.strip()
    if raw == "now()":
        return lambda: datetime.now(UTC).isoformat()
    if raw.startswith("'{}'"):
        return {}
    if raw.startswith("'[]'"):
        return []
    if raw.startswith("'"):
        return raw.split("'")[1]
    if re.fullmatch(r"-?\d+", raw):
        return int(raw)
    return raw


def parse_migration(path: Path = MIGRATION) -> dict[str, TableDef]:
    sql = path.read_text(encoding="utf-8")
    tables: dict[str, TableDef] = {}
    for schema, name, body in re.findall(r"create table if not exists (\w+)\.(\w+) \((.*?)\n\);", sql, re.S):
        table = TableDef(name=name)
        for raw_line in body.splitlines():
            line = raw_line.split("--")[0].strip().rstrip(",")
            if not line:
                continue
            lower = line.lower()
            if lower.startswith("primary key"):
                table.primary_key = tuple(c.strip() for c in re.search(r"\((.*)\)", line).group(1).split(","))
                continue
            col_name, rest = line.split(None, 1)
            rest_l = rest.lower()
            col = Column(name=col_name)
            col.identity = "generated always as identity" in rest_l
            col.not_null = "not null" in rest_l or "primary key" in rest_l
            default = re.search(r"\bdefault\s+(.+?)(?:\s+check\s*\(|$)", rest, re.I)
            if default:
                col.has_default, col.default = True, _parse_default(default.group(1))
            check = re.search(r"check\s*\(\s*\w+\s+in\s+\(([^)]*)\)\s*\)", rest, re.I)
            if check:
                col.allowed = tuple(re.findall(r"'([^']*)'", check.group(1)))
            if "primary key" in rest_l:
                table.primary_key = (col_name,)
            if re.search(r"\bunique\b", rest_l):
                table.uniques.append((col_name,))
            table.columns[col_name] = col
        if table.primary_key:
            table.uniques.append(table.primary_key)
        tables[f"{schema}.{name}"] = table
    for later in sorted(path.parent.glob("0*_estudio_*.sql")):
        if later.name <= path.name:
            continue
        for schema, name, column, rest in re.findall(
                r"alter table (\w+)\.(\w+) add column if not exists (\w+) ([^;]+);", later.read_text(encoding="utf-8")):
            col = Column(name=column, not_null="not null" in rest.lower())
            default = re.search(r"\bdefault\s+(.+?)$", rest.strip(), re.I)
            if default:
                col.has_default, col.default = True, _parse_default(default.group(1))
            tables[f"{schema}.{name}"].columns[column] = col
    return tables


def parse_migration_without(*files: str) -> dict[str, TableDef]:
    """Esquema como si no se hubieran corrido esas migraciones posteriores (p. ej. producción atrasada)."""
    defs = parse_migration()
    if "013_estudio_progreso.sql" in files:
        defs["estudio.jobs"].columns.pop("progress", None)
    return defs


def _api_error(code: str, message: str) -> APIError:
    return APIError({"code": code, "message": message, "hint": None, "details": None})


def _same(a: Any, b: Any) -> bool:
    if a is None or b is None:
        return a is b
    if type(a) is type(b):
        return a == b
    return str(a) == str(b)


def _cmp(a: Any, b: Any) -> int:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return (a > b) - (a < b)
    a, b = str(a), str(b)
    return (a > b) - (a < b)


class _Query:
    def __init__(self, db: FakeSupabase, key: str) -> None:
        self.db = db
        self.key = key
        self.op = "select"
        self.columns = "*"
        self.payload: Any = None
        self.on_conflict: str | None = None
        self.filters: list[tuple[str, str, Any]] = []
        self.orders: list[tuple[str, bool]] = []
        self.limit_n: int | None = None

    # -- operaciones
    def select(self, columns: str = "*") -> _Query:
        self.op, self.columns = "select", columns
        return self

    def insert(self, payload: Any) -> _Query:
        self.op, self.payload = "insert", payload
        return self

    def upsert(self, payload: Any, on_conflict: str | None = None) -> _Query:
        self.op, self.payload, self.on_conflict = "upsert", payload, on_conflict
        return self

    def update(self, payload: dict[str, Any]) -> _Query:
        self.op, self.payload = "update", payload
        return self

    def delete(self) -> _Query:
        self.op = "delete"
        return self

    # -- filtros y modificadores
    def _f(self, kind: str, column: str, value: Any) -> _Query:
        self.filters.append((kind, column, value))
        return self

    def eq(self, column: str, value: Any) -> _Query:
        return self._f("eq", column, value)

    def neq(self, column: str, value: Any) -> _Query:
        return self._f("neq", column, value)

    def gt(self, column: str, value: Any) -> _Query:
        return self._f("gt", column, value)

    def gte(self, column: str, value: Any) -> _Query:
        return self._f("gte", column, value)

    def lt(self, column: str, value: Any) -> _Query:
        return self._f("lt", column, value)

    def lte(self, column: str, value: Any) -> _Query:
        return self._f("lte", column, value)

    def is_(self, column: str, value: str) -> _Query:
        return self._f("is", column, value)

    def in_(self, column: str, values: list[Any]) -> _Query:
        return self._f("in", column, list(values))

    def order(self, column: str, desc: bool = False) -> _Query:
        self.orders.append((column, desc))
        return self

    def limit(self, n: int) -> _Query:
        self.limit_n = n
        return self

    def execute(self) -> SimpleNamespace:
        self.db.calls.append((self.key, self.op))
        if self.db.fail_next:
            error, self.db.fail_next = self.db.fail_next, None
            raise error
        return SimpleNamespace(data=self.db._execute(self))


class FakeSupabase:
    """Un 'cliente' sobre una base compartida. Como supabase-py, `schema(x)` cambia el schema del cliente para
    todas las consultas siguientes; `view(schema)` crea otro cliente (ClientOptions(schema=...)) sobre la misma
    base, que es como el Estudio separa `estudio` y `public`.
    """

    def __init__(self, definitions: dict[str, TableDef] | None = None, schema: str = "public",
                 _shared: dict[str, Any] | None = None) -> None:
        self._shared = _shared or {
            "defs": definitions if definitions is not None else parse_migration(),
            "rows": {}, "calls": [], "fail": [None], "identity": itertools.count(1),
        }
        self.current_schema = schema

    @property
    def defs(self) -> dict[str, TableDef]:
        return self._shared["defs"]

    @property
    def rows(self) -> dict[str, list[dict[str, Any]]]:
        return self._shared["rows"]

    @property
    def calls(self) -> list[tuple[str, str]]:
        return self._shared["calls"]

    @property
    def fail_next(self) -> Exception | None:
        return self._shared["fail"][0]

    @fail_next.setter
    def fail_next(self, error: Exception | None) -> None:
        self._shared["fail"][0] = error

    @property
    def _identity(self) -> Any:
        return self._shared["identity"]

    def view(self, schema: str) -> FakeSupabase:
        return FakeSupabase(schema=schema, _shared=self._shared)

    def schema(self, name: str) -> FakeSupabase:
        self.current_schema = name  # efecto colateral real de supabase-py
        return self

    def table(self, name: str) -> _Query:
        return _Query(self, f"{self.current_schema}.{name}")

    def seed(self, table: str, rows: list[dict[str, Any]], schema: str = "public") -> None:
        self.rows.setdefault(f"{schema}.{table}", []).extend(copy.deepcopy(rows))

    def all(self, table: str, schema: str = "estudio") -> list[dict[str, Any]]:
        return copy.deepcopy(self.rows.get(f"{schema}.{table}", []))

    # ------------------------------------------------------------ motor
    def _execute(self, q: _Query) -> list[dict[str, Any]]:
        table = self.defs.get(q.key)
        if table is None and not q.key.startswith("public."):
            raise _api_error("42P01", f'relation "{q.key}" does not exist')
        payload = json.loads(json.dumps(q.payload)) if q.payload is not None else None  # como httpx
        rows = self.rows.setdefault(q.key, [])
        for _, column, _ in q.filters:
            self._check_column(table, column)
        matched = [r for r in rows if all(self._match(r, f) for f in q.filters)]
        if q.op == "select":
            return self._project(self._sort(matched, q), q.columns, table)
        if q.op == "insert":
            return [self._insert(table, rows, r) for r in (payload if isinstance(payload, list) else [payload])]
        if q.op == "upsert":
            return [self._upsert(table, rows, r, q.on_conflict) for r in (payload if isinstance(payload, list) else [payload])]
        if q.op == "update":
            for column in payload:
                self._check_column(table, column)
            for row in matched:
                candidate = {**row, **payload}
                self._validate(table, candidate, rows, ignore=row)
                row.update(payload)
            return copy.deepcopy(matched)
        if q.op == "delete":
            gone = {id(r) for r in matched}
            self.rows[q.key] = [r for r in rows if id(r) not in gone]
            return copy.deepcopy(matched)
        raise AssertionError(q.op)

    def _check_column(self, table: TableDef | None, column: str) -> None:
        if table is not None and column not in table.columns:
            raise _api_error("PGRST204", f"Could not find the '{column}' column of '{table.name}'")

    def _match(self, row: dict[str, Any], f: tuple[str, str, Any]) -> bool:
        kind, column, value = f
        current = row.get(column)
        if kind == "eq":
            return _same(current, value)
        if kind == "neq":
            return current is not None and not _same(current, value)
        if kind == "is":
            return current is None if str(value).lower() == "null" else _same(current, value)
        if kind == "in":
            return any(_same(current, v) for v in value)
        if current is None:
            return False
        result = _cmp(current, value)
        return {"gt": result > 0, "gte": result >= 0, "lt": result < 0, "lte": result <= 0}[kind]

    @staticmethod
    def _sort(rows: list[dict[str, Any]], q: _Query) -> list[dict[str, Any]]:
        result = list(rows)
        for column, desc in reversed(q.orders):
            # PostgREST: NULLS LAST en ascendente, NULLS FIRST en descendente.
            present = [r for r in result if r.get(column) is not None]
            missing = [r for r in result if r.get(column) is None]
            present.sort(key=lambda r: (isinstance(r[column], str), r[column]), reverse=desc)
            result = (missing + present) if desc else (present + missing)
        return result[: q.limit_n] if q.limit_n is not None else result

    def _project(self, rows: list[dict[str, Any]], columns: str, table: TableDef | None) -> list[dict[str, Any]]:
        if columns.strip() == "*":
            return copy.deepcopy(rows)
        names = [c.strip() for c in columns.split(",")]
        for name in names:
            self._check_column(table, name)
        return [{n: copy.deepcopy(r.get(n)) for n in names} for r in rows]

    def _insert(self, table: TableDef | None, rows: list[dict[str, Any]], row: dict[str, Any]) -> dict[str, Any]:
        row = dict(row)
        if table is not None:
            for column in row:
                self._check_column(table, column)
            for col in table.columns.values():
                if col.identity:
                    if col.name in row:
                        raise _api_error("428C9", f'cannot insert a non-DEFAULT value into column "{col.name}"')
                    row[col.name] = next(self._identity)
                elif col.name not in row and col.has_default:
                    row[col.name] = col.default() if callable(col.default) else copy.deepcopy(col.default)
                row.setdefault(col.name, None)
            self._validate(table, row, rows)
        rows.append(row)
        return copy.deepcopy(row)

    def _upsert(self, table: TableDef | None, rows: list[dict[str, Any]], row: dict[str, Any],
                on_conflict: str | None) -> dict[str, Any]:
        keys = tuple(c.strip() for c in on_conflict.split(",")) if on_conflict else (table.primary_key if table else ())
        if table is not None and keys not in table.uniques:
            raise _api_error("42P10", f"there is no unique or exclusion constraint matching ON CONFLICT {keys}")
        existing = next((r for r in rows if keys and all(_same(r.get(k), row.get(k)) for k in keys)), None)
        if existing is None:
            return self._insert(table, rows, row)
        if table is not None:
            for column in row:
                self._check_column(table, column)
                if table.columns[column].identity:
                    raise _api_error("428C9", f'column "{column}" can only be updated to DEFAULT')
            self._validate(table, {**existing, **row}, rows, ignore=existing)
        existing.update(row)
        return copy.deepcopy(existing)

    @staticmethod
    def _validate(table: TableDef, row: dict[str, Any], rows: list[dict[str, Any]],
                  ignore: dict[str, Any] | None = None) -> None:
        for col in table.columns.values():
            value = row.get(col.name)
            if col.not_null and value is None:
                raise _api_error("23502", f'null value in column "{col.name}" violates not-null constraint')
            if col.allowed is not None and value is not None and value not in col.allowed:
                raise _api_error("23514", f'new row for relation "{table.name}" violates check constraint on {col.name}')
        for keys in table.uniques:
            for other in rows:
                if other is ignore or other is row:
                    continue
                if all(_same(other.get(k), row.get(k)) for k in keys):
                    raise _api_error("23505", f"duplicate key value violates unique constraint {table.name}{keys}")


# ---------------------------------------------------------------- SMTP


class FakeSMTP:
    """Registra conexiones y correos; `fail` simula al servidor rechazando el login."""

    sent: list[dict[str, Any]] = []
    connections: list[dict[str, Any]] = []
    fail: Exception | None = None

    def __init__(self, host: str, port: int, timeout: Any = None) -> None:
        self.conn = {"host": host, "port": port, "starttls": False, "login": None}
        FakeSMTP.connections.append(self.conn)

    def __enter__(self) -> FakeSMTP:
        return self

    def __exit__(self, *exc: Any) -> None:
        return None

    def starttls(self) -> None:
        self.conn["starttls"] = True

    def login(self, user: str, password: str) -> None:
        if FakeSMTP.fail is not None:
            raise FakeSMTP.fail
        self.conn["login"] = user

    def sendmail(self, sender: str, recipients: list[str], raw: str) -> None:
        import email
        from email.header import decode_header, make_header

        msg = email.message_from_string(raw)
        parts = {p.get_content_type(): p.get_payload(decode=True).decode("utf-8") for p in msg.walk()
                 if p.get_content_maintype() == "text"}
        FakeSMTP.sent.append({"from": sender, "to": recipients, "subject": str(make_header(decode_header(msg["Subject"]))),
                              "html": parts.get("text/html", ""), "text": parts.get("text/plain", "")})

    @classmethod
    def reset(cls) -> None:
        cls.sent, cls.connections, cls.fail = [], [], None


# ---------------------------------------------------------------- HTTP


class FakeResponse:
    def __init__(self, status_code: int = 200, json_body: Any = None, content: bytes = b"", headers: dict | None = None):
        self.status_code = status_code
        self._json = json_body
        self.content = content
        self.headers = headers or {}
        self.text = json.dumps(json_body) if json_body is not None else content.decode("latin-1")

    def json(self) -> Any:
        if self._json is None:
            raise ValueError("no json")
        return self._json


class FakeHTTP:
    """Storage de Supabase + Graph API de Meta + fotos del catálogo, todo en memoria."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.storage: dict[str, tuple[bytes, str]] = {}
        self.graph_messages: list[dict[str, Any]] = []
        self.graph_error: tuple[int, dict[str, Any]] | None = None
        self.media: dict[str, tuple[bytes, str]] = {}
        self.photos: dict[str, tuple[int, bytes]] = {}
        self._wamid = itertools.count(1)

    def post(self, url: str, data: Any = None, json: Any = None, headers: dict | None = None, timeout: Any = None):
        self.calls.append({"method": "POST", "url": url, "headers": headers or {}, "json": json, "data": data})
        if "/storage/v1/object/" in url:
            path = url.split("/storage/v1/object/", 1)[1]
            self.storage[path] = (data, (headers or {}).get("Content-Type", ""))
            return FakeResponse(200, {"Key": path})
        if url.startswith("https://graph.facebook.com/"):
            if self.graph_error is not None:
                status, body = self.graph_error
                return FakeResponse(status, body)
            self.graph_messages.append(json)
            return FakeResponse(200, {"messages": [{"id": f"wamid.{next(self._wamid)}"}]})
        return FakeResponse(404, {"error": "unknown"})

    def get(self, url: str, headers: dict | None = None, timeout: Any = None):
        self.calls.append({"method": "GET", "url": url, "headers": headers or {}})
        if url.startswith("https://graph.facebook.com/"):
            media_id = url.rsplit("/", 1)[1]
            if media_id not in self.media:
                return FakeResponse(404, {"error": {"code": 100}})
            return FakeResponse(200, {"url": f"https://lookaside.fbsbx.com/{media_id}", "mime_type": self.media[media_id][1]})
        if url.startswith("https://lookaside.fbsbx.com/"):
            data, mime = self.media[url.rsplit("/", 1)[1]]
            return FakeResponse(200, content=data, headers={"Content-Type": mime})
        status, content = self.photos.get(url, (404, b""))
        return FakeResponse(status, content=content)
