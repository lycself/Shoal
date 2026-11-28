"""Disk usage, quotas and the shared data cache (multi-user design §8).

* Usage of each user root is scanned after runs finish, after deletions and nightly, and cached in the
  ``usage`` table — never walked on every request.
* Server mode enforces a per-user quota: at 90 % the UI warns, at 100 % new runs, shelf studies and site
  builds are refused (work already queued or running finishes). A global free-disk floor stops new runs for
  everybody before the disk fills.
* Before runs are queued their result size is estimated from earlier runs (same configuration first, then the
  same host + top-level module, then built-in averages), so a submission that cannot fit is refused up front.
* Cache writes are atomic and a cache key is downloaded only once even when several users ask at once.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from . import db
from .config import cache_dir, workspace
from .context import LOCAL_USER_ID, User, as_user, current_user, known_users, server_mode

GB = 2 ** 30
# bytes per (output variable × level × output step), median of 160 runs; output variables per host + module
BYTES_PER_VAR_LEVEL_STEP = 2.52
DEFAULT_N_OUTPUT = {("ersem", "none"): 107, ("ersem", "e2e"): 133, ("ersem", "mizer"): 262,
                    ("ecosmo", "none"): 22, ("ecosmo", "e2e"): 48, ("ergom", "none"): 33, ("ergom", "e2e"): 56}


# ------------------------------------------------------------------ sizes
def dir_size(path: Path) -> int:
    total = 0
    stack = [str(path)]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        if e.is_symlink():
                            continue
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        else:
                            total += e.stat(follow_symlinks=False).st_size
                    except OSError:
                        pass
        except OSError:
            pass
    return total


def _root(user_id: str) -> Path:
    return User(user_id).root()


def scan_user(user_id: str) -> dict:
    root = _root(user_id)
    projects = root / "projects"
    n_projects = n_runs = 0
    if projects.is_dir():
        for p in projects.iterdir():
            if (p / "project.json").exists():
                n_projects += 1
                runs = p / "runs"
                if runs.is_dir():
                    n_runs += sum(1 for _ in runs.glob("*/run.json"))
    if server_mode():
        total = dir_size(root) if root.is_dir() else 0
    else:  # desktop: the workspace also holds the cache, tmp and the database — count only the user's data
        total = sum(dir_size(root / d) for d in ("projects", "trash", "imports") if (root / d).is_dir())
    trash = dir_size(root / "trash") if (root / "trash").is_dir() else 0
    row = {"user_id": user_id, "bytes": total, "trash_bytes": trash, "n_projects": n_projects, "n_runs": n_runs,
           "scanned_at": db.now()}
    db.run("INSERT INTO usage(user_id, bytes, trash_bytes, n_projects, n_runs, scanned_at) VALUES (:user_id, :bytes, "
           ":trash_bytes, :n_projects, :n_runs, :scanned_at) ON CONFLICT(user_id) DO UPDATE SET bytes = excluded.bytes, "
           "trash_bytes = excluded.trash_bytes, n_projects = excluded.n_projects, n_runs = excluded.n_runs, "
           "scanned_at = excluded.scanned_at", row)
    return row


def cached_usage(user_id: str, max_age_s: float = 6 * 3600) -> dict:
    r = db.row("SELECT * FROM usage WHERE user_id = ?", (user_id,))
    t = db.parse_time(r["scanned_at"]) if r else None
    if r is None or t is None or (dt.datetime.now(dt.timezone.utc) - t).total_seconds() > max_age_s:
        r = scan_user(user_id)
    return r


_pending: set[str] = set()
_pending_lock = threading.Lock()


def after_run(user_id: str | None) -> None:
    """Rescan a user root soon after a change (debounced, in the background)."""
    uid = user_id or LOCAL_USER_ID
    with _pending_lock:
        if uid in _pending:
            return
        _pending.add(uid)

    def work():
        time.sleep(3)
        with _pending_lock:
            _pending.discard(uid)
        try:
            scan_user(uid)
        except Exception as e:  # noqa: BLE001
            print("usage scan failed:", e)

    threading.Thread(target=work, daemon=True, name="usage-scan").start()


# ------------------------------------------------------------------ quotas
def quota_gb(user_id: str) -> float:
    from . import serversettings

    default = float(serversettings.get("default_quota_gb"))
    if not server_mode():
        return default
    r = db.row("SELECT quota_gb FROM users WHERE id = ?", (user_id,))
    return float(r["quota_gb"]) if r and r["quota_gb"] is not None else default


def disk() -> dict:
    du = shutil.disk_usage(workspace())
    return {"total_gb": round(du.total / GB, 1), "free_gb": round(du.free / GB, 1), "used_gb": round(du.used / GB, 1)}


def usage_summary(user_id: str) -> dict:
    u = cached_usage(user_id)
    q = quota_gb(user_id)
    used = u["bytes"] / GB
    frac = used / q if q > 0 else 0.0
    out = {"used_gb": round(used, 2), "quota_gb": round(q, 1), "fraction": round(frac, 4),
           "trash_gb": round(u["trash_bytes"] / GB, 2), "n_projects": u["n_projects"], "n_runs": u["n_runs"],
           "scanned_at": u["scanned_at"], "level": "full" if frac >= 1 else "warn" if frac >= 0.9 else "ok",
           "enforced": server_mode()}
    return out


def estimate_run_bytes(pid: str, sim: dict, config_ids: list[str] | None = None) -> int:
    """Expected size of one result.nc for this project's simulation settings (the first configuration's)."""
    from . import projects
    from .ecosystem import builder
    from .sites.builder import simulation_years

    try:
        site = projects.get_project(pid).get("site_info") or {}
        years, _ = simulation_years(sim, site)
        days = sum(366 if (y % 4 == 0 and y % 100) or y % 400 == 0 else 365 for y in years)
    except Exception:  # noqa: BLE001
        days = 365 * (int(sim.get("years", 1)) + int(sim.get("spinup_years", 0)))
    unit = sim.get("output_unit", "day")
    steps = days / (int(sim.get("output_days", 1)) if unit == "day" else 30.44)
    nlev = int(sim.get("nlev", 83))
    k, nv = None, None
    spec = None
    if config_ids:
        try:
            spec = builder.normalize_spec(projects.get_config(pid, config_ids[0])["spec"])
        except Exception:  # noqa: BLE001
            spec = None
    host = spec["host"] if spec else "ersem"
    htl = spec["htl"]["kind"] if spec else "e2e"
    # calibrate from this user's finished runs: same configuration, else same host + module
    try:
        best: tuple[int, float, int] | None = None
        for r in projects.list_runs(pid)[:200]:
            if r.get("status") != "done" or not r.get("n_output") or not r.get("timing"):
                continue
            f = projects.run_dir(pid, r["id"]) / "result.nc"
            if not f.exists():
                continue
            t = r["timing"]
            rd = (dt.date.fromisoformat(t["stop"][:10]) - dt.date.fromisoformat(t["start"][:10])).days
            rs = r.get("simulation") or {}
            rsteps = rd / (int(rs.get("output_days", 1)) if rs.get("output_unit", "day") == "day" else 30.44)
            per = f.stat().st_size / max(1.0, r["n_output"] * t.get("nlev", nlev) * rsteps)
            rank = 0 if config_ids and r.get("config_id") == config_ids[0] else \
                1 if (r.get("spec", {}).get("host"), r.get("spec", {}).get("htl", {}).get("kind")) == (host, htl) else 2
            if best is None or rank < best[0]:
                best = (rank, per, r["n_output"])
        if best and best[0] < 2:
            k, nv = best[1], best[2]
    except Exception:  # noqa: BLE001
        pass
    k = k or BYTES_PER_VAR_LEVEL_STEP
    nv = nv or DEFAULT_N_OUTPUT.get((host, htl), 120)
    return int(k * nv * nlev * steps)


def _queued_estimate(user_id: str, per_run: int) -> int:
    """Results the user's queued 1D runs will add (running ones are already partly in the usage scan; shelf
    columns are small and counted by the shelf estimate when the study starts)."""
    from .runner import get_runner

    n = sum(1 for j in get_runner().active() if j.user_id == user_id and j.kind == "run" and j.status == "queued")
    return n * per_run


def check_room(extra_bytes: int, what: str = "这次提交") -> None:
    """Refuse new work that would not fit the user's quota or the server's free-disk floor (server mode)."""
    if not server_mode():
        return
    from . import serversettings

    floor = float(serversettings.get("disk_floor_gb"))
    free = shutil.disk_usage(workspace()).free / GB
    if free - extra_bytes / GB < floor:
        raise RuntimeError(f"服务器磁盘剩余 {free:.0f} GB，低于管理员设定的下限 {floor:.0f} GB，暂时不能提交新的计算。请联系管理员。")
    uid = current_user().id
    s = usage_summary(uid)
    used = s["used_gb"] * GB
    quota = s["quota_gb"] * GB
    if used >= quota:
        raise RuntimeError(f"你的磁盘配额已用完（{s['used_gb']:.1f} / {s['quota_gb']:.0f} GB）。请删除不需要的运行或清空回收站，"
                           "或者减少输出变量、加大输出间隔后再提交。")
    if used + extra_bytes > quota:
        need = extra_bytes / GB
        raise RuntimeError(f"{what}预计需要 {need:.1f} GB，超出你剩余的配额（已用 {s['used_gb']:.1f} / {s['quota_gb']:.0f} GB）。"
                           "可以删除旧运行、清空回收站，或减少输出变量、加大输出间隔。")


def run_guard(n_runs: int, sim: dict, pid: str, config_ids: list[str] | None = None) -> None:
    if not server_mode():
        return
    per = estimate_run_bytes(pid, sim, config_ids)
    uid = current_user().id
    check_room(per * n_runs + _queued_estimate(uid, per), f"这 {n_runs} 个运行（每个约 {per / GB:.2f} GB）")


# ------------------------------------------------------------------ trash
def purge_trash(user: User, days: int) -> int:
    """Delete trash entries older than ``days``; returns the number removed."""
    cutoff = time.time() - days * 86400
    with as_user(user):
        from .config import trash_dir

        d = trash_dir()
        n = 0
        for item in d.iterdir():
            try:
                if item.stat().st_mtime < cutoff:
                    shutil.rmtree(item) if item.is_dir() else item.unlink()
                    n += 1
            except OSError:
                pass
    return n


def empty_trash() -> dict:
    from .config import trash_dir

    d = trash_dir()
    n = 0
    for item in d.iterdir():
        shutil.rmtree(item, ignore_errors=True) if item.is_dir() else item.unlink(missing_ok=True)
        n += 1
    scan_user(current_user().id)
    return {"removed": n}


def list_trash() -> list[dict]:
    from .config import trash_dir

    out = []
    for item in sorted(trash_dir().iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        name = item.name
        kind = "run" if "--run-" in name else "project"
        label = name
        if kind == "project" and (item / "project.json").exists():
            try:
                label = json.loads((item / "project.json").read_text(encoding="utf-8")).get("name", name)
            except Exception:  # noqa: BLE001
                pass
        out.append({"name": name, "kind": kind, "label": label, "size_gb": round(dir_size(item) / GB, 3),
                    "deleted": dt.datetime.fromtimestamp(item.stat().st_mtime).isoformat(timespec="minutes")})
    return out


def restore_trash(name: str) -> dict:
    """Move a trashed project (or run) back; refuses to overwrite."""
    from .config import projects_dir, trash_dir
    from .context import check_id

    src = trash_dir() / check_id(name, "回收站项目")
    if not src.exists():
        raise KeyError("回收站里没有这一项")
    if "--run-" in name:
        pid, rest = name.split("--run-", 1)
        rid = rest.rsplit("-", 1)[0]
        dst = projects_dir() / pid / "runs" / rid
        if not (projects_dir() / pid).exists():
            raise ValueError("所属项目已不存在，无法恢复这个运行")
    else:
        pid = name.rsplit("-", 1)[0]
        dst = projects_dir() / pid
    if dst.exists():
        raise ValueError("同名的项目或运行已存在")
    shutil.move(str(src), str(dst))
    return {"restored": dst.name}


# ------------------------------------------------------------------ maintenance (nightly)
def maintenance() -> None:
    """Purge old trash, rescan usage, trim the cache and old temporary files."""
    from . import serversettings

    days = int(serversettings.get("trash_days"))
    for u in known_users():
        try:
            purge_trash(u, days)
            scan_user(u.id)
        except Exception as e:  # noqa: BLE001
            print(f"maintenance for {u.id} failed:", e)
    try:
        trim_cache(float(serversettings.get("cache_cap_gb")))
    except Exception as e:  # noqa: BLE001
        print("cache trim failed:", e)
    tmp = workspace() / "tmp"
    if tmp.is_dir():
        cutoff = time.time() - 3600
        for f in tmp.rglob("*"):
            try:
                if f.is_file() and f.stat().st_mtime < cutoff:
                    f.unlink()
            except OSError:
                pass
    try:
        db.run("DELETE FROM jobs WHERE finished IS NOT NULL AND finished < ?",
               ((dt.datetime.now() - dt.timedelta(days=90)).isoformat(timespec="seconds"),))
        db.run("DELETE FROM api_calls WHERE at < ?", (db.after(days=-90),))
        db.run("DELETE FROM login_audit WHERE at < ?", (db.after(days=-365),))
    except Exception as e:  # noqa: BLE001
        print("history trim failed:", e)


def start_maintenance_thread() -> None:
    def loop():
        time.sleep(60)
        while True:
            maintenance()
            time.sleep(24 * 3600)

    threading.Thread(target=loop, daemon=True, name="maintenance").start()


# ------------------------------------------------------------------ shared cache
def cache_size() -> int:
    return dir_size(cache_dir())


def trim_cache(cap_gb: float) -> int:
    """Remove least recently used cache files until the cache is under ``cap_gb``; returns files removed."""
    files = []
    for f in cache_dir().rglob("*"):
        if f.is_file():
            st = f.stat()
            files.append((max(st.st_atime, st.st_mtime), st.st_size, f))
    total = sum(s for _, s, _ in files)
    cap = cap_gb * GB
    files.sort()
    n = 0
    for _, size, f in files:
        if total <= cap:
            break
        try:
            f.unlink()
            total -= size
            n += 1
        except OSError:
            pass
    return n


def clear_cache() -> dict:
    n = 0
    for item in cache_dir().iterdir():
        shutil.rmtree(item, ignore_errors=True) if item.is_dir() else item.unlink(missing_ok=True)
        n += 1
    return {"removed": n}


def atomic_write_text(path: Path, text: str, encoding: str = "utf-8") -> None:
    """Readers see the old file or the new one, never a half-written one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(text, encoding=encoding)
    os.replace(tmp, path)


_key_locks: dict[str, threading.Lock] = {}
_key_locks_lock = threading.Lock()


@contextmanager
def cache_key_lock(path: Path) -> Iterator[None]:
    """Single flight per cache file: the second request for the same key waits and then reads the file."""
    k = str(path)
    with _key_locks_lock:
        lock = _key_locks.setdefault(k, threading.Lock())
    with lock:
        yield
