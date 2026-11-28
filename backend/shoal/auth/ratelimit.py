"""In-process fixed-window rate limits (one backend process, so no Redis is needed)."""
from __future__ import annotations

import threading
import time


class RateLimited(Exception):
    def __init__(self, retry_after: int) -> None:
        super().__init__("请求过于频繁，请稍后再试。")
        self.retry_after = max(1, int(retry_after))


_lock = threading.Lock()
_windows: dict[str, tuple[float, int]] = {}


def hit(scope: str, key: str, limit: int, window: float = 60.0) -> None:
    """Count one request for ``key`` in ``scope``; raises RateLimited past ``limit`` per ``window`` seconds."""
    k = f"{scope}:{key}"
    now = time.monotonic()
    with _lock:
        start, n = _windows.get(k, (now, 0))
        if now - start >= window:
            start, n = now, 0
        n += 1
        _windows[k] = (start, n)
        if len(_windows) > 50_000:  # forget stale windows now and then
            for kk in [kk for kk, (s, _) in _windows.items() if now - s > 3600]:
                _windows.pop(kk, None)
    if n > limit:
        raise RateLimited(window - (now - start))


def reset() -> None:
    with _lock:
        _windows.clear()
