"""SQLite store: accounts, sessions, OAuth, jobs, usage and server settings (``<workspace>/shoal.db``).

One backend process (uvicorn --workers 1) and a dozen users: SQLite in WAL mode is plenty. Each thread gets its
own connection; writes that must be atomic use :func:`tx` (BEGIN IMMEDIATE). Schema changes are appended to
MIGRATIONS and applied in order, recorded in ``schema_version``.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import sqlite3
import threading
from pathlib import Path
from typing import Any, Iterator

from .config import db_path

_local = threading.local()
_migrated: set[str] = set()
_migrate_lock = threading.Lock()

MIGRATIONS: list[str] = [
    # 1: accounts, sessions, verification codes, audit
    """
    CREATE TABLE users (
        id TEXT PRIMARY KEY,
        username TEXT NOT NULL,
        email TEXT NOT NULL,
        display_name TEXT NOT NULL DEFAULT '',
        password_hash TEXT NOT NULL DEFAULT '',
        role TEXT NOT NULL DEFAULT 'user',
        status TEXT NOT NULL DEFAULT 'active',
        must_change_password INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        last_login_at TEXT,
        quota_gb REAL,
        run_cap INTEGER,
        weight REAL,
        pinned_slots INTEGER
    );
    CREATE UNIQUE INDEX uq_users_username ON users(lower(username));
    CREATE UNIQUE INDEX uq_users_email ON users(lower(email));
    CREATE TABLE sessions (
        id TEXT PRIMARY KEY,
        token_hash TEXT NOT NULL UNIQUE,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        last_seen_at TEXT,
        ip TEXT,
        user_agent TEXT
    );
    CREATE INDEX ix_sessions_user ON sessions(user_id);
    CREATE TABLE verifications (
        id TEXT PRIMARY KEY,
        email TEXT NOT NULL,
        purpose TEXT NOT NULL,
        code_hash TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL
    );
    CREATE INDEX ix_verifications_email ON verifications(lower(email), purpose);
    CREATE TABLE login_audit (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        at TEXT NOT NULL,
        identifier TEXT,
        user_id TEXT,
        outcome TEXT NOT NULL,
        ip TEXT,
        user_agent TEXT
    );
    CREATE TABLE admin_actions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        at TEXT NOT NULL,
        admin_id TEXT,
        action TEXT NOT NULL,
        target_user_id TEXT,
        detail TEXT
    );
    """,
    # 2: jobs, usage, server settings, proposals
    """
    CREATE TABLE jobs (
        id TEXT PRIMARY KEY,
        user_id TEXT,
        kind TEXT NOT NULL,
        project TEXT,
        label TEXT,
        status TEXT NOT NULL,
        progress REAL NOT NULL DEFAULT 0,
        message TEXT,
        error TEXT,
        created TEXT NOT NULL,
        started TEXT,
        finished TEXT,
        spec TEXT,
        meta TEXT,
        cpu_seconds REAL NOT NULL DEFAULT 0
    );
    CREATE INDEX ix_jobs_user ON jobs(user_id, created);
    CREATE INDEX ix_jobs_status ON jobs(status);
    CREATE TABLE usage (
        user_id TEXT PRIMARY KEY,
        bytes INTEGER NOT NULL DEFAULT 0,
        trash_bytes INTEGER NOT NULL DEFAULT 0,
        n_projects INTEGER NOT NULL DEFAULT 0,
        n_runs INTEGER NOT NULL DEFAULT 0,
        scanned_at TEXT
    );
    CREATE TABLE server_settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    CREATE TABLE proposals (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        project TEXT NOT NULL,
        config_id TEXT NOT NULL,
        config_name TEXT,
        new_name TEXT,
        spec_patch TEXT,
        spec TEXT NOT NULL,
        reason TEXT,
        source TEXT NOT NULL DEFAULT 'assistant',
        status TEXT NOT NULL DEFAULT 'pending',
        saved_config_id TEXT,
        created_at TEXT NOT NULL
    );
    CREATE INDEX ix_proposals_user ON proposals(user_id, status);
    """,
    # 3: OAuth for the CLI and MCP
    """
    CREATE TABLE oauth_clients (
        client_id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        redirect_uris TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    CREATE TABLE oauth_requests (
        id TEXT PRIMARY KEY,
        client_id TEXT NOT NULL,
        redirect_uri TEXT NOT NULL,
        resource TEXT NOT NULL,
        scopes TEXT NOT NULL,
        state TEXT NOT NULL,
        code_challenge TEXT NOT NULL,
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending'
    );
    CREATE TABLE oauth_grants (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        client_id TEXT NOT NULL,
        client_name TEXT NOT NULL,
        scopes TEXT NOT NULL,
        resource TEXT NOT NULL,
        created_at TEXT NOT NULL,
        last_used_at TEXT,
        revoked_at TEXT,
        runs_hour_start TEXT,
        runs_hour_count INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX ix_grants_user ON oauth_grants(user_id);
    CREATE TABLE oauth_tokens (
        id TEXT PRIMARY KEY,
        grant_id TEXT NOT NULL REFERENCES oauth_grants(id) ON DELETE CASCADE,
        kind TEXT NOT NULL,
        token_hash TEXT NOT NULL UNIQUE,
        expires_at TEXT NOT NULL,
        created_at TEXT NOT NULL,
        used_at TEXT,
        extra TEXT
    );
    CREATE INDEX ix_tokens_grant ON oauth_tokens(grant_id);
    CREATE TABLE api_calls (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        at TEXT NOT NULL,
        grant_id TEXT,
        user_id TEXT,
        target TEXT NOT NULL,
        args_summary TEXT,
        status TEXT
    );
    CREATE INDEX ix_api_calls_grant ON api_calls(grant_id, at);
    CREATE INDEX ix_api_calls_user ON api_calls(user_id, at);
    """,
]


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def parse_time(s: str | None) -> dt.datetime | None:
    if not s:
        return None
    t = dt.datetime.fromisoformat(s)
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def after(**delta) -> str:
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(**delta)).isoformat(timespec="seconds")


def expired(s: str | None) -> bool:
    t = parse_time(s)
    return t is None or t <= dt.datetime.now(dt.timezone.utc)


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=30, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")  # first, so the pragmas below wait instead of failing
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def conn() -> sqlite3.Connection:
    """This thread's connection to the current workspace's database (migrated on first use)."""
    path = db_path()
    key = str(path)
    cache = getattr(_local, "conns", None)
    if cache is None:
        cache = _local.conns = {}
    c = cache.get(key)
    if c is None:
        path.parent.mkdir(parents=True, exist_ok=True)
        c = cache[key] = _connect(path)
    if key not in _migrated:
        with _migrate_lock:
            if key not in _migrated:
                migrate(c)
                _migrated.add(key)
    return c


def migrate(c: sqlite3.Connection) -> None:
    # WAL is a property of the database file: set once here (under the migration lock), not on every connect,
    # where several threads opening a new database at once could collide ("database is locked")
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
    row = c.execute("SELECT version FROM schema_version").fetchone()
    version = row[0] if row else 0
    if row is None:
        c.execute("INSERT INTO schema_version VALUES (0)")
    for i, sql in enumerate(MIGRATIONS[version:], start=version + 1):
        c.execute("BEGIN IMMEDIATE")
        try:
            for stmt in [s.strip() for s in sql.split(";") if s.strip()]:
                c.execute(stmt)
            c.execute("UPDATE schema_version SET version = ?", (i,))
            c.execute("COMMIT")
        except Exception:
            c.execute("ROLLBACK")
            raise


@contextlib.contextmanager
def tx() -> Iterator[sqlite3.Connection]:
    """An IMMEDIATE transaction: the read-check-write inside it cannot race another writer."""
    c = conn()
    if c.in_transaction:  # nested: join the outer transaction
        yield c
        return
    c.execute("BEGIN IMMEDIATE")
    try:
        yield c
    except BaseException:
        c.execute("ROLLBACK")
        raise
    else:
        c.execute("COMMIT")


def rows(sql: str, params: tuple | dict = ()) -> list[dict]:
    return [dict(r) for r in conn().execute(sql, params).fetchall()]


def row(sql: str, params: tuple | dict = ()) -> dict | None:
    r = conn().execute(sql, params).fetchone()
    return dict(r) if r else None


def run(sql: str, params: tuple | dict = ()) -> int:
    """Execute a write; returns the number of rows changed."""
    return conn().execute(sql, params).rowcount


def dumps(x: Any) -> str:
    return json.dumps(x, ensure_ascii=False, default=str)


def loads(s: str | None, default: Any = None) -> Any:
    if not s:
        return default
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        return default


def close_all() -> None:
    """Tests: drop this thread's connections (another workspace is about to be used)."""
    for c in getattr(_local, "conns", {}).values():
        try:
            c.close()
        except Exception:
            pass
    _local.conns = {}
    _migrated.clear()
