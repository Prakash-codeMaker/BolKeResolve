"""Small DB-API compatibility layer for a gradual SQLite -> PostgreSQL migration."""
from __future__ import annotations
import os, re, sqlite3
from pathlib import Path
from typing import Any, Iterable, Sequence

class HybridRow(dict):
    """Mapping row with sqlite3.Row-style positional indexing."""
    __slots__ = ("_values",)
    def __init__(self, names: Sequence[str], values: Sequence[Any]):
        super().__init__(zip(names, values))
        self._values = tuple(values)
    def __getitem__(self, key):
        return self._values[key] if isinstance(key, (int, slice)) else super().__getitem__(key)

def hybrid_row_factory(cursor):
    names = tuple(column.name for column in (cursor.description or ()))
    return lambda values: HybridRow(names, values)

def _replace_qmark_placeholders(statement: str) -> str:
    """Replace ? parameters outside quoted literals and SQL comments."""
    out, i, quote = [], 0, None
    line_comment = block_comment = False
    while i < len(statement):
        ch = statement[i]
        nxt = statement[i + 1] if i + 1 < len(statement) else ""
        if line_comment:
            out.append(ch)
            if ch == "\n": line_comment = False
            i += 1; continue
        if block_comment:
            out.append(ch)
            if ch == "*" and nxt == "/":
                out.append(nxt); i += 2; block_comment = False
            else: i += 1
            continue
        if quote:
            out.append(ch)
            if ch == quote:
                if nxt == quote:
                    out.append(nxt); i += 2; continue
                quote = None
            i += 1; continue
        if ch == "-" and nxt == "-":
            out.extend((ch, nxt)); i += 2; line_comment = True; continue
        if ch == "/" and nxt == "*":
            out.extend((ch, nxt)); i += 2; block_comment = True; continue
        if ch in ("'", '"'):
            quote = ch; out.append(ch); i += 1; continue
        out.append("%s" if ch == "?" else ch)
        i += 1
    return "".join(out)

def translate_sql(statement: str) -> str:
    """Translate the small SQLite syntax subset audited in BolKeResolve."""
    sql = str(statement or "").strip()
    if not sql: return sql
    if re.match(r"(?is)^BEGIN\s+IMMEDIATE\s*;?$", sql): return "SELECT 1"
    ignore_insert = bool(re.match(r"(?is)^INSERT\s+OR\s+IGNORE\s+INTO\b", sql))
    if ignore_insert:
        sql = re.sub(r"(?is)^INSERT\s+OR\s+IGNORE\s+INTO\b", "INSERT INTO", sql, count=1)
        sql = sql.rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"
    sql = re.sub(r"(?is)\s+COLLATE\s+NOCASE\b", "", sql)
    return _replace_qmark_placeholders(sql)

def split_sql_script(script: str) -> list[str]:
    """Split SQL statements without treating semicolons in literals/comments as separators."""
    statements: list[str] = []
    current: list[str] = []
    i = 0
    quote = None
    line_comment = False
    block_comment = False
    source = str(script or "")
    while i < len(source):
        ch = source[i]
        nxt = source[i + 1] if i + 1 < len(source) else ""
        if line_comment:
            current.append(ch)
            if ch == "\n":
                line_comment = False
            i += 1
            continue
        if block_comment:
            current.append(ch)
            if ch == "*" and nxt == "/":
                current.append(nxt)
                i += 2
                block_comment = False
            else:
                i += 1
            continue
        if quote:
            current.append(ch)
            if ch == quote:
                if nxt == quote:
                    current.append(nxt)
                    i += 2
                    continue
                quote = None
            i += 1
            continue
        if ch == "-" and nxt == "-":
            current.extend((ch, nxt))
            i += 2
            line_comment = True
            continue
        if ch == "/" and nxt == "*":
            current.extend((ch, nxt))
            i += 2
            block_comment = True
            continue
        if ch in ("'", '"'):
            quote = ch
            current.append(ch)
            i += 1
            continue
        if ch == ";":
            statement = "".join(current).strip()
            if statement:
                statements.append(statement)
            current = []
            i += 1
            continue
        current.append(ch)
        i += 1
    tail = "".join(current).strip()
    if tail:
        statements.append(tail)
    return statements

def _order_schema_statements(statements: Iterable[str]) -> list[str]:
    """Order CREATE TABLE statements by FK dependencies, then run indexes."""
    tables, remaining = {}, []
    for statement in statements:
        match = re.match(r'''(?is)^CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?["']?([A-Za-z_][A-Za-z0-9_]*)["']?\s*\(''', statement)
        if match: tables[match.group(1).lower()] = statement
        else: remaining.append(statement)
    dependencies = {}
    for name, statement in tables.items():
        refs = {ref.lower() for ref in re.findall(r'''(?is)\bREFERENCES\s+["']?([A-Za-z_][A-Za-z0-9_]*)''', statement)}
        dependencies[name] = refs.intersection(tables) - {name}
    ordered, ready = [], {name for name, refs in dependencies.items() if not refs}
    while ready:
        name = sorted(ready)[0]
        ready.remove(name)
        ordered.append(tables[name])
        dependencies.pop(name, None)
        for other, refs in dependencies.items():
            refs.discard(name)
            if not refs: ready.add(other)
    if dependencies:
        raise ValueError("Unresolved PostgreSQL foreign-key dependency cycle: " + ", ".join(sorted(dependencies)))
    return ordered + remaining

def _postgres_ddl(statement: str) -> str:
    sql = re.sub(r"(?is)\s+COLLATE\s+NOCASE\b", "", statement.strip())
    sql = re.sub(r"(?i)\bBLOB\b", "BYTEA", sql)
    return re.sub(r"(?is)\bINTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT\b", "BIGSERIAL PRIMARY KEY", sql)

def _adapt_parameters(parameters):
    """SQLite stores booleans in INTEGER columns; preserve that behaviour in PG."""
    if parameters is None:
        return None
    if isinstance(parameters, dict):
        return {key: int(value) if isinstance(value, bool) else value for key, value in parameters.items()}
    return tuple(int(value) if isinstance(value, bool) else value for value in parameters)


class PostgresCompatConnection:
    """A deliberately small sqlite-like facade backed by psycopg 3."""
    is_postgres = True
    def __init__(self, connection): self._connection = connection
    def execute(self, statement: str, parameters: Sequence[Any] | None = None):
        sql = str(statement or "").strip()
        pragma = re.fullmatch(r'''(?is)PRAGMA\s+table_info\s*\(\s*["']?([A-Za-z_][A-Za-z0-9_]*)["']?\s*\)\s*;?''', sql)
        if pragma:
            return self._connection.execute(
                "SELECT column_name AS name FROM information_schema.columns "
                "WHERE table_schema=current_schema() AND table_name=%s ORDER BY ordinal_position",
                (pragma.group(1),))
        translated = translate_sql(sql)
        return self._connection.execute(translated) if parameters is None else self._connection.execute(translated, _adapt_parameters(parameters))
    def executemany(self, statement: str, parameters):
        return self._connection.executemany(
            translate_sql(statement),
            (_adapt_parameters(row) for row in parameters),
        )
    def executescript(self, script: str):
        cursor = None
        for statement in _order_schema_statements(split_sql_script(script)):
            cursor = self._connection.execute(_postgres_ddl(statement))
        return cursor
    def commit(self): return self._connection.commit()
    def rollback(self): return self._connection.rollback()
    def close(self): return self._connection.close()
    def cursor(self, *args, **kwargs): return self._connection.cursor(*args, **kwargs)
    def __getattr__(self, name): return getattr(self._connection, name)

def connect_database(path: str | Path, *, timeout: int = 10):
    """Open SQLite by default; PostgreSQL requires an explicit backend flag."""
    backend = os.getenv("BOLKE_DATABASE_BACKEND", "sqlite").strip().lower()
    if backend in {"sqlite", "local"}:
        connection = sqlite3.connect(path, timeout=timeout, check_same_thread=False)
        connection.row_factory = sqlite3.Row
        return connection
    if backend not in {"postgres", "postgresql"}:
        raise RuntimeError("BOLKE_DATABASE_BACKEND must be sqlite or postgres.")
    database_url = os.getenv("DATABASE_URL", "").strip()
    if not database_url: raise RuntimeError("DATABASE_URL is required when PostgreSQL is enabled.")
    try:
        import psycopg
        from psycopg.conninfo import conninfo_to_dict
    except ImportError as exc:
        raise RuntimeError("Install psycopg[binary] to use PostgreSQL storage.") from exc
    options = conninfo_to_dict(database_url)
    host = str(options.get("host", "")).split(",")[0].strip().lower()
    is_loopback = host in {"localhost", "127.0.0.1", "::1"}
    sslmode = str(options.get("sslmode", "")).strip().lower()
    if sslmode in {"disable", "allow", "prefer"} and not is_loopback:
        raise RuntimeError("Remote PostgreSQL connections must verify TLS (sslmode=require or verify-full).")
    if not sslmode:
        options["sslmode"] = "prefer" if is_loopback else "require"
    connection = psycopg.connect(**options, row_factory=hybrid_row_factory,
                                 connect_timeout=timeout, prepare_threshold=0)
    return PostgresCompatConnection(connection)


def is_integrity_error(error: BaseException) -> bool:
    """Recognise unique/foreign-key violations from either supported DB driver."""
    if isinstance(error, sqlite3.IntegrityError):
        return True
    try:
        import psycopg
    except ImportError:
        return False
    return isinstance(error, psycopg.IntegrityError)
