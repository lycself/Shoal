"""Fair sharing of GOTM slots between users (multi-user design §7).

The unit of compute is a *slot*: one GOTM run, i.e. one single-threaded process on one logical CPU. A 3D shelf
study is split into its water columns, each a unit of its own, so it cannot take every core around the queue.

* manual mode — each user may run at most ``run_cap`` units at once; slots beyond everybody's caps stay idle.
* dynamic mode — the global slots are shared among the users who currently have work, by weight, after any
  pinned shares; a user alone on the server gets every slot.

Running GOTM processes are never pre-empted (GOTM writes its restart only at the end): when the shares change,
the next free slot goes to the user furthest below their share. :func:`allocate` is a pure function so it can be
tested on its own.
"""
from __future__ import annotations

import collections
import statistics
import threading
import time
import traceback
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import Callable

from .context import User, as_user, server_mode

INF = 10 ** 9


@dataclass
class Demand:
    user_id: str
    demand: int                 # running + queued units
    weight: float = 1.0
    cap: int | None = None      # per-user ceiling (manual: the limit; dynamic: optional)
    pin: int = 0                # dynamic: guaranteed share, within the demand
    oldest: float = 0.0         # submission time of the oldest queued unit (ties go to who waited longest)


def allocate(slots: int, users: list[Demand], mode: str) -> dict[str, int]:
    """Target number of running units per user."""
    limit = {u.user_id: max(0, min(u.demand, u.cap if u.cap is not None else INF)) for u in users}
    if mode == "manual":
        return dict(limit)  # may add up to more than the slots: dispatch stops at the global limit
    alloc = {u.user_id: 0 for u in users}
    left = max(0, slots)
    for u in sorted(users, key=lambda u: u.oldest):
        a = min(max(0, u.pin or 0), limit[u.user_id], left)
        alloc[u.user_id] = a
        left -= a
    while left > 0:
        cand = [u for u in users if alloc[u.user_id] < limit[u.user_id]]
        if not cand:
            break
        u = max(cand, key=lambda u: (max(u.weight, 1e-6) / (alloc[u.user_id] + 1), -u.oldest))
        alloc[u.user_id] += 1
        left -= 1
    return alloc


def pick(slots: int, users: list[Demand], mode: str, running: dict[str, int], queued: dict[str, int]) -> str | None:
    """Whose queued unit starts in the next free slot (None: wait)."""
    if sum(running.values()) >= slots:
        return None
    alloc = allocate(slots, users, mode)
    by_id = {u.user_id: u for u in users}
    waiting = [uid for uid, n in queued.items() if n > 0 and uid in by_id]
    if mode == "manual":
        cand = [uid for uid in waiting if running.get(uid, 0) < alloc[uid]]
        if not cand:
            return None
        return min(cand, key=lambda uid: (running.get(uid, 0) / max(1, by_id[uid].cap or 1), by_id[uid].oldest))
    cand = [uid for uid in waiting if alloc[uid] - running.get(uid, 0) > 0]
    if not cand:
        return None
    return max(cand, key=lambda uid: (alloc[uid] - running.get(uid, 0), -by_id[uid].oldest))


# ------------------------------------------------------------------ dispatcher
@dataclass
class Unit:
    owner: User | None
    fn: Callable[[], object]
    job_id: str | None = None
    label: str = ""
    priority: int = 0  # within one user's queue: 0 = a single run, 1 = a shelf column (bulk work goes last)
    submitted: float = field(default_factory=time.time)
    future: Future = field(default_factory=Future)
    started: float | None = None

    @property
    def user_id(self) -> str:
        return self.owner.id if self.owner else "local"


class Scheduler:
    """One per process. ``submit`` queues a unit; units start in threads as slots free up."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.queues: dict[str, collections.deque[Unit]] = collections.defaultdict(collections.deque)
        self.running: dict[str, list[Unit]] = collections.defaultdict(list)
        self.durations: collections.deque[float] = collections.deque(maxlen=200)
        self._params_cache: tuple[float, dict] = (0.0, {})

    # --- settings and per-user parameters
    @staticmethod
    def settings() -> dict:
        from . import serversettings

        return serversettings.get_all()

    def _params(self) -> dict[str, dict]:
        """quota / cap / weight / pin per user from the users table (cached for a few seconds)."""
        if not server_mode():
            return {}
        t, cache = self._params_cache
        if time.time() - t < 5:
            return cache
        from . import db

        cache = {r["id"]: r for r in db.rows("SELECT id, run_cap, weight, pinned_slots FROM users")}
        self._params_cache = (time.time(), cache)
        return cache

    def invalidate(self) -> None:
        self._params_cache = (0.0, {})
        self.kick()

    def demands(self, s: dict | None = None) -> list[Demand]:
        s = s or self.settings()
        params = self._params()
        out = []
        users = set(self.queues) | set(self.running)
        for uid in users:
            q, r = self.queues.get(uid) or (), self.running.get(uid) or ()
            if not q and not r:
                continue
            p = params.get(uid, {})
            if s["compute_mode"] == "manual":
                cap = p.get("run_cap") if p.get("run_cap") is not None else (s["default_run_cap"] if server_mode() else None)
            else:
                cap = p.get("run_cap")
            out.append(Demand(uid, len(q) + len(r), float(p.get("weight") or s["default_weight"]), cap,
                              int(p.get("pinned_slots") or 0), min(u.submitted for u in q) if q else time.time()))
        return out

    # --- queue operations
    def submit(self, owner: User | None, fn: Callable[[], object], job_id: str | None = None, label: str = "",
               priority: int = 0) -> Future:
        u = Unit(owner, fn, job_id, label, priority)
        with self.lock:
            self.queues[u.user_id].append(u)
        self.kick()
        return u.future

    def cancel_queued(self, job_id: str) -> int:
        """Drop the queued units of a job; returns how many were dropped."""
        n = 0
        with self.lock:
            for q in self.queues.values():
                for u in [u for u in q if u.job_id == job_id]:
                    q.remove(u)
                    u.future.cancel()
                    # cancel() alone never wakes as_completed(); this does (a cancelled shelf study would hang)
                    u.future.set_running_or_notify_cancel()
                    n += 1
        if n:
            self.kick()
        return n

    def kick(self) -> None:
        """Start as many queued units as the slots and shares allow."""
        while True:
            with self.lock:
                s = self.settings()
                running = {uid: len(r) for uid, r in self.running.items() if r}
                queued = {uid: len(q) for uid, q in self.queues.items() if q}
                if not queued:
                    return
                uid = pick(int(s["global_slots"]), self.demands(s), s["compute_mode"], running, queued)
                if uid is None:
                    return
                q = self.queues[uid]
                unit = min(q, key=lambda u: (u.priority, u.submitted))
                q.remove(unit)
                if not unit.future.set_running_or_notify_cancel():
                    continue
                unit.started = time.time()
                self.running[uid].append(unit)
            threading.Thread(target=self._run, args=(unit,), daemon=True, name=f"slot-{uid}").start()

    def _run(self, unit: Unit) -> None:
        try:
            with as_user(unit.owner):
                result = unit.fn()
            unit.future.set_result(result)
        except BaseException as e:  # noqa: BLE001
            traceback.print_exc()
            unit.future.set_exception(e)
        finally:
            with self.lock:
                try:
                    self.running[unit.user_id].remove(unit)
                except ValueError:
                    pass
                if unit.started:
                    self.durations.append(time.time() - unit.started)
            self.kick()

    # --- information for the UI
    def avg_duration(self) -> float:
        if self.durations:
            return float(statistics.median(self.durations))
        return 300.0

    def user_status(self, user_id: str) -> dict:
        with self.lock:
            s = self.settings()
            demands = self.demands(s)
            alloc = allocate(int(s["global_slots"]), demands, s["compute_mode"]) if demands else {}
            params = self._params().get(user_id, {})
            cap = params.get("run_cap")
            if s["compute_mode"] == "manual" and cap is None and server_mode():
                cap = s["default_run_cap"]
            return {
                "mode": s["compute_mode"], "global_slots": int(s["global_slots"]),
                "global_running": sum(len(r) for r in self.running.values()),
                "global_queued": sum(len(q) for q in self.queues.values()),
                "running": len(self.running.get(user_id) or ()), "queued": len(self.queues.get(user_id) or ()),
                "share": alloc.get(user_id, 0), "cap": cap,
                "weight": float(params.get("weight") or s["default_weight"]), "pinned": int(params.get("pinned_slots") or 0),
                "available_now": self._available_now(user_id, s),
            }

    def _available_now(self, user_id: str, s: dict) -> int:
        """How many units this user could start right now if they submitted them (for the UI)."""
        slots = int(s["global_slots"])
        free = max(0, slots - sum(len(r) for r in self.running.values()))
        mine = len(self.running.get(user_id) or ())
        if s["compute_mode"] == "manual":
            cap = self._params().get(user_id, {}).get("run_cap")
            if cap is None:
                cap = s["default_run_cap"] if server_mode() else slots
            return max(0, min(free, cap - mine))
        return free

    def queue_info(self, user_id: str) -> dict[str, dict]:
        """Position and estimated wait of each of the user's queued units, keyed by job id."""
        with self.lock:
            q = sorted(self.queues.get(user_id) or (), key=lambda u: (u.priority, u.submitted))
            st = self.user_status(user_id)
            share = max(1, st["share"] or 1)
            avg = self.avg_duration()
            busy = st["global_running"] >= st["global_slots"]
            out = {}
            for i, u in enumerate(q):
                wait = (i // share) * avg + (avg / 2 if busy or st["running"] >= share else 0)
                if u.job_id:
                    out[u.job_id] = {"queue_position": i + 1, "eta_start_s": round(wait), "eta_finish_s": round(wait + avg)}
            return out

    def overview(self) -> dict:
        """Admin view: per-user running / queued / share."""
        with self.lock:
            s = self.settings()
            demands = self.demands(s)
            alloc = allocate(int(s["global_slots"]), demands, s["compute_mode"]) if demands else {}
            return {"mode": s["compute_mode"], "global_slots": int(s["global_slots"]),
                    "running": sum(len(r) for r in self.running.values()),
                    "queued": sum(len(q) for q in self.queues.values()),
                    "avg_unit_s": round(self.avg_duration()),
                    "users": {d.user_id: {"running": len(self.running.get(d.user_id) or ()),
                                          "queued": len(self.queues.get(d.user_id) or ()), "share": alloc.get(d.user_id, 0)}
                              for d in demands}}


SCHEDULER: Scheduler | None = None
_lock = threading.Lock()


def get_scheduler() -> Scheduler:
    global SCHEDULER
    with _lock:
        if SCHEDULER is None:
            SCHEDULER = Scheduler()
        return SCHEDULER


# ------------------------------------------------------------------ heavy analyses
class _AnalysisGate:
    def __init__(self) -> None:
        self.n = 0
        self.sem: threading.BoundedSemaphore | None = None
        self.lock = threading.Lock()

    def _get(self) -> threading.BoundedSemaphore:
        from . import serversettings

        n = int(serversettings.get("analysis_concurrency")) if server_mode() else 4
        with self.lock:
            if self.sem is None or n != self.n:
                self.n, self.sem = n, threading.BoundedSemaphore(n)
            return self.sem

ANALYSIS = _AnalysisGate()


class Busy(RuntimeError):
    """Answered with 503 + Retry-After."""


def heavy(fn):
    """Decorator for endpoints that read large result files: at most N of them run at once (server mode)."""
    import functools

    @functools.wraps(fn)
    def wrapper(*a, **kw):
        if not server_mode():  # one user on their own computer: no gate, as before
            return fn(*a, **kw)
        sem = ANALYSIS._get()  # released on the same semaphore even if the setting changes meanwhile
        # waiting holds one of the web server's worker threads: give up soon instead of piling up
        if not sem.acquire(timeout=20):
            raise Busy("服务器繁忙：有很多结果分析在排队，请过一会儿再试")
        try:
            return fn(*a, **kw)
        finally:
            sem.release()

    return wrapper
