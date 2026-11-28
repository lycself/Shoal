"""Run mode and the "current user" of a request or background job.

Shoal runs in one of two modes (environment variable SHOAL_MODE):

* ``desktop`` (default) — one implicit local user whose data root is the workspace itself, exactly as before
  the multi-user work: no login, no accounts.
* ``server`` — several independent users; each request is bound to the signed-in user (see shoal.auth) and
  every per-user path resolves under ``<workspace>/users/<uid>/``.

All per-user paths go through :func:`user_root`. In server mode it fails closed: without a bound user it raises
:class:`NoUserError` instead of falling back to the workspace root, so a code path that forgot to bind a user
can never read or write another user's files.
"""
from __future__ import annotations

import contextlib
import os
import re
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

LOCAL_USER_ID = "local"


def mode() -> str:
    m = os.environ.get("SHOAL_MODE", "desktop").strip().lower()
    return "server" if m == "server" else "desktop"


def server_mode() -> bool:
    return mode() == "server"


class NoUserError(PermissionError):
    """Raised when per-user data is touched in server mode without a signed-in user."""

    def __init__(self, msg: str = "请先登录") -> None:
        super().__init__(msg)


@dataclass(frozen=True)
class User:
    id: str
    role: str = "user"  # "user" | "admin"
    username: str = ""
    display_name: str = ""
    email: str = ""
    # OAuth scopes when the request came with a bearer token (CLI / MCP); None = full browser session
    scopes: frozenset[str] | None = field(default=None, compare=False)
    grant_id: str | None = field(default=None, compare=False)

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    def root(self) -> Path:
        from .config import workspace

        if self.id == LOCAL_USER_ID and not server_mode():
            return workspace()
        return workspace() / "users" / check_id(self.id, "用户")

    def has_scope(self, scope: str) -> bool:
        """Browser sessions may do everything; tokens only what they were granted (write implies run implies read)."""
        if self.scopes is None:
            return True
        order = ["read", "run", "write"]
        want = order.index(scope)
        return any(s in self.scopes and order.index(s) >= want for s in order)


LOCAL_USER = User(LOCAL_USER_ID, role="admin", username="local", display_name="本机用户")

_current: ContextVar[User | None] = ContextVar("shoal_current_user", default=None)


def current_user_or_none() -> User | None:
    u = _current.get()
    if u is None and not server_mode():
        return LOCAL_USER
    return u


def current_user() -> User:
    u = current_user_or_none()
    if u is None:
        raise NoUserError()
    return u


def set_user(user: User | None):
    """Bind a user to the current context; returns a token for :func:`reset_user`."""
    return _current.set(user)


def reset_user(token) -> None:
    _current.reset(token)


@contextlib.contextmanager
def as_user(user: User | None) -> Iterator[None]:
    """Run a block (typically a background job) as ``user``; ``None`` keeps desktop mode's local user."""
    token = _current.set(user)
    try:
        yield
    finally:
        _current.reset(token)


def known_users() -> list[User]:
    """Every user that has a data root — for start-up maintenance (recovering interrupted jobs, purging trash)."""
    if not server_mode():
        return [LOCAL_USER]
    from .config import workspace

    d = workspace() / "users"
    if not d.is_dir():
        return []
    return [User(p.name) for p in sorted(d.iterdir()) if p.is_dir() and _ID.match(p.name)]


def user_root() -> Path:
    root = current_user().root()
    root.mkdir(parents=True, exist_ok=True)
    return root


# ------------------------------------------------------------------ identifiers
_ID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


def check_id(value: str, what: str = "对象") -> str:
    """Project, run, config … ids and file names: no path separators, no '..'.

    A bad id raises KeyError, which the API turns into 404 — the same answer as for an id that does not exist.
    """
    if not isinstance(value, str) or not _ID.match(value) or value in (".", ".."):
        raise KeyError(f"{what}不存在：{value}")
    return value


def inside(path: Path, root: Path) -> Path:
    """Resolve ``path`` and make sure it stays under ``root`` (symlinks included)."""
    p = path.resolve()
    r = root.resolve()
    if p != r and r not in p.parents:
        raise KeyError("路径不存在")
    return p
