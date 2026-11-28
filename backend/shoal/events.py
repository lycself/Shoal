"""In-process event bus: background jobs publish, WebSocket clients subscribe.

Every event belongs to a user. By default the owner is the user bound to the emitting context (requests and
jobs both run as their user), and a subscription only receives its own user's events. In server mode an event
without an owner is dropped (fail closed); a message meant for everyone goes through :func:`broadcast`.
"""
from __future__ import annotations

import asyncio
import copy
import threading
import time
from typing import Any

from .context import User, current_user_or_none, server_mode

_loop: asyncio.AbstractEventLoop | None = None
_queues: dict[asyncio.Queue, str | None] = {}
_lock = threading.Lock()
_ALL = object()


def bind_loop(loop: asyncio.AbstractEventLoop) -> None:
    global _loop
    _loop = loop


def subscribe(user_id: str | None = None) -> asyncio.Queue:
    q: asyncio.Queue = asyncio.Queue(maxsize=1000)
    with _lock:
        _queues[q] = user_id
    return q


def unsubscribe(q: asyncio.Queue) -> None:
    with _lock:
        _queues.pop(q, None)


def _deliver(msg: dict, owner) -> None:
    loop = _loop
    if loop is None:
        return
    with _lock:
        qs = [q for q, uid in _queues.items() if owner is _ALL or uid == owner or not server_mode()]
    for q in qs:
        def put(q=q):
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            q.put_nowait(msg)
        try:
            loop.call_soon_threadsafe(put)
        except RuntimeError:
            pass


def emit(name: str, payload: Any = None, owner: User | str | None = None) -> None:
    """Thread-safe; payload is deep-copied at emit time. ``owner`` defaults to the current user."""
    if owner is None:
        owner = current_user_or_none()
    owner_id = owner.id if isinstance(owner, User) else owner
    if owner_id is None and server_mode():
        return  # nobody to send it to; never leak it to everyone
    _deliver({"event": name, "payload": copy.deepcopy(payload), "t": time.time()}, owner_id)


def broadcast(name: str, payload: Any = None) -> None:
    """A message for every connected user (e.g. the server is about to restart)."""
    _deliver({"event": name, "payload": copy.deepcopy(payload), "t": time.time()}, _ALL)
