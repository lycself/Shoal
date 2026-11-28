"""Server-wide settings the administrator changes in the admin pages (compute and storage allocation).

Server mode keeps them in the ``server_settings`` table, so a change takes effect immediately and survives a
restart. Desktop mode has one user and keeps its old ``max_parallel_runs`` in settings.json; everything else
falls back to the defaults below.
"""
from __future__ import annotations

import os
import threading

from . import db
from .context import server_mode

_lock = threading.Lock()


def logical_cpus() -> int:
    return os.cpu_count() or 2


def max_slots() -> int:
    """Upper bound for the global number of parallel runs: logical CPUs minus two for the web server and OS."""
    return max(1, logical_cpus() - 2)


DEFAULTS: dict = {
    "compute_mode": "dynamic",          # "manual" | "dynamic"
    "global_slots": 11,                 # parallel GOTM runs on the whole server
    "default_run_cap": 4,               # manual mode: per-user limit for new users
    "default_weight": 1.0,              # dynamic mode: weight for new users
    "analysis_concurrency": 2,          # heavy result analyses / subset downloads at the same time
    "default_quota_gb": 60.0,
    "disk_floor_gb": 50.0,              # below this much free disk, no new runs start
    "trash_days": 30,
    "cache_cap_gb": 20.0,
    "grant_runs_per_hour": 200,         # CLI / MCP: runs one authorization may submit per hour
}

LIMITS: dict = {
    "compute_mode": ("manual", "dynamic"),
    "global_slots": (1, None),          # upper bound = max_slots()
    "default_run_cap": (1, 64),
    "default_weight": (0.1, 100.0),
    "analysis_concurrency": (1, 8),
    "default_quota_gb": (1.0, 100000.0),
    "disk_floor_gb": (0.0, 100000.0),
    "trash_days": (1, 3650),
    "cache_cap_gb": (0.5, 100000.0),
    "grant_runs_per_hour": (1, 100000),
}


def _desktop_slots() -> int:
    from .config import load_settings

    try:
        return max(1, int(load_settings().get("max_parallel_runs", max_slots())))
    except Exception:  # noqa: BLE001
        return max(1, logical_cpus() - 2)


def get_all() -> dict:
    out = dict(DEFAULTS)
    out["global_slots"] = min(out["global_slots"], max_slots())
    if not server_mode():
        out["compute_mode"] = "manual"
        out["global_slots"] = _desktop_slots()
        return out
    for r in db.rows("SELECT key, value FROM server_settings"):
        if r["key"] in DEFAULTS:
            out[r["key"]] = db.loads(r["value"], DEFAULTS[r["key"]])
    out["global_slots"] = max(1, min(int(out["global_slots"]), max_slots()))
    return out


def get(key: str):
    return get_all()[key]


def update(patch: dict) -> dict:
    """Validate and store a partial update (server mode); returns the full settings."""
    if not server_mode():
        raise ValueError("桌面版没有服务器设置")
    clean = {}
    for k, v in patch.items():
        if k not in DEFAULTS:
            raise ValueError(f"未知设置：{k}")
        lim = LIMITS[k]
        if k == "compute_mode":
            if v not in lim:
                raise ValueError("算力模式只能是 manual 或 dynamic")
            clean[k] = v
            continue
        typ = type(DEFAULTS[k])
        try:
            v = typ(v)
        except (TypeError, ValueError):
            raise ValueError(f"{k} 的取值无效") from None
        lo, hi = lim
        if k == "global_slots":
            hi = max_slots()
        if v < lo or (hi is not None and v > hi):
            raise ValueError(f"{k} 应在 {lo} 到 {hi} 之间")
        clean[k] = v
    with _lock, db.tx() as c:
        for k, v in clean.items():
            c.execute("INSERT INTO server_settings(key, value) VALUES (?, ?) "
                      "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (k, db.dumps(v)))
    return get_all()
