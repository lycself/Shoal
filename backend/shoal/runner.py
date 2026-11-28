"""Background job runner.

Jobs:
* ``site``   — download / build a project's site forcing (I/O pool, not a GOTM slot)
* ``run``    — one GOTM simulation (prepare run dir, start gotm, follow progress)
* ``shelf``  — 3D column ensemble; each water column is a unit of its own in the scheduler

GOTM runs and shelf columns go through :mod:`shoal.scheduler`, which shares the slots between users (manual
caps or dynamic fair shares). Every job is recorded in the ``jobs`` table: after a restart, queued runs are put
back in the queue and runs that were running are marked interrupted. Progress of a GOTM run is read from the
NetCDF output (``sync_interval: 1`` makes GOTM flush every output step).
"""
from __future__ import annotations

import datetime as dt
import os
import signal
import subprocess
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

from . import db, events, projects
from .config import gotm_executable, gotm_popen_kwargs, lower_priority
from .context import LOCAL_USER, User, as_user, current_user_or_none, server_mode
from .runs import prepare_run
from .scheduler import get_scheduler
from .sites import builder as sites

# checks run before runs are queued, e.g. the storage quota or a CLI token's hourly limit:
# fn(n_runs, simulation settings, project id, config ids)
run_guards: list[Callable[[int, dict, str, list], None]] = []


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


class Job:
    def __init__(self, kind: str, project: str, label: str, **meta):
        self.id = uuid.uuid4().hex[:10]
        self.kind = kind
        self.project = project
        self.label = label
        self.meta = meta
        self.status = "queued"
        self.progress = 0.0
        self.message = ""
        self.error: str | None = None
        self.created = _now()
        self.started: str | None = None
        self.finished: str | None = None
        self.proc: subprocess.Popen | None = None
        self.cancel_requested = False
        self.cpu_seconds = 0.0
        # the user who started the job: workers run as this user (their own thread has no request context)
        self.owner = current_user_or_none()

    @property
    def user_id(self) -> str | None:
        return self.owner.id if self.owner else None

    def to_dict(self) -> dict:
        return {
            "id": self.id, "kind": self.kind, "project": self.project, "label": self.label,
            "status": self.status, "progress": round(self.progress, 4), "message": self.message,
            "error": self.error, "created": self.created, "started": self.started, "finished": self.finished,
            **{k: v for k, v in self.meta.items() if isinstance(v, (str, int, float, bool, type(None)))},
        }


class Runner:
    def __init__(self):
        self.jobs: dict[str, Job] = {}
        self.lock = threading.Lock()
        self.scheduler = get_scheduler()
        self.io_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="io")

    # ------------------------------------------------------------ helpers
    @staticmethod
    def _as_owner(fn, job: "Job", *args) -> None:
        with as_user(job.owner):
            fn(job, *args)

    def _emit(self, job: Job) -> None:
        events.emit("job", job.to_dict(), owner=job.owner)

    def _persist(self, job: Job, spec: dict | None = None) -> None:
        try:
            db.run("INSERT INTO jobs(id, user_id, kind, project, label, status, progress, message, error, created, started, "
                   "finished, spec, meta, cpu_seconds) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                   "ON CONFLICT(id) DO UPDATE SET status = excluded.status, progress = excluded.progress, "
                   "message = excluded.message, error = excluded.error, started = excluded.started, "
                   "finished = excluded.finished, cpu_seconds = excluded.cpu_seconds"
                   + (", spec = excluded.spec" if spec is not None else ""),
                   (job.id, job.user_id, job.kind, job.project, job.label, job.status, job.progress, job.message,
                    job.error, job.created, job.started, job.finished, db.dumps(spec) if spec is not None else None,
                    db.dumps({k: v for k, v in job.meta.items() if isinstance(v, (str, int, float, bool, type(None)))}),
                    job.cpu_seconds))
        except Exception as e:  # noqa: BLE001 - bookkeeping must never break a run
            print("job persist failed:", e)

    @staticmethod
    def _mine(job: Job) -> bool:
        u = current_user_or_none()
        return u is not None and job.user_id == u.id

    def list(self) -> list[dict]:
        """The current user's jobs, newest first, with queue position / estimated wait for queued runs."""
        with self.lock:
            jobs = [j for j in self.jobs.values() if self._mine(j)]
        jobs.sort(key=lambda j: j.created, reverse=True)
        u = current_user_or_none()
        q = self.scheduler.queue_info(u.id) if u else {}
        return [{**j.to_dict(), **q.get(j.id, {})} for j in jobs[:200]]

    def queue_info(self) -> dict[str, dict]:
        u = current_user_or_none()
        return self.scheduler.queue_info(u.id) if u else {}

    def user_status(self, user_id: str) -> dict:
        return self.scheduler.user_status(user_id)

    def active(self) -> list[Job]:
        """Simulations, site builds and shelf studies that are queued or running."""
        with self.lock:
            return [j for j in self.jobs.values() if j.status in ("queued", "running")]

    def cancel_all(self) -> None:
        for job in self.active():
            self.cancel(job.id, check_owner=False)

    def cancel_user(self, user_id: str, queued_only: bool = True) -> None:
        """A disabled account: drop its queued work (running GOTM finishes)."""
        for job in self.active():
            if job.user_id == user_id and (job.status == "queued" or not queued_only or job.kind == "shelf"):
                self.cancel(job.id, check_owner=False)

    def cancel_for(self, pid: str, rid: str | None = None) -> None:
        """Before a run (or a whole project) goes to the trash: stop its queued / running jobs."""
        for job in self.active_for_project(pid):
            if rid is None or job.meta.get("run_id") == rid:
                self.cancel(job.id)

    def active_for_project(self, pid: str) -> list[Job]:
        with self.lock:
            return [j for j in self.jobs.values() if j.project == pid and j.status in ("queued", "running") and self._mine(j)]

    def cancel(self, job_id: str, check_owner: bool = True) -> None:
        job = self.jobs.get(job_id)
        if not job or (check_owner and not self._mine(job)):
            raise KeyError(f"任务不存在：{job_id}")
        job.cancel_requested = True
        self.scheduler.cancel_queued(job.id)
        if job.proc and job.proc.poll() is None:
            _terminate(job.proc)
        if job.status == "queued":
            job.status = "cancelled"
            job.finished = _now()
            self._emit(job)
            self._persist(job)
            if job.kind == "run":
                with as_user(job.owner):
                    self._update_run_record(job, status="cancelled")

    # ------------------------------------------------------------ site job
    def build_site(self, pid: str) -> dict:
        for j in self.active_for_project(pid):
            if j.kind == "site":
                return j.to_dict()
        proj = projects.get_project(pid)
        job = Job("site", pid, f"构建站点：{proj['site'].get('name', '')}")
        with self.lock:
            self.jobs[job.id] = job
        projects.update_project(pid, {"site_status": "building"})
        self._persist(job)
        self.io_pool.submit(self._as_owner, self._site_worker, job)
        self._emit(job)
        return job.to_dict()

    def _site_worker(self, job: Job) -> None:
        job.status = "running"
        job.started = _now()
        self._emit(job)
        d = projects.project_dir(job.project)
        proj = projects.get_project(job.project)
        spec = proj["site"]
        last = [0.0]

        def progress(msg: str, frac: float):
            job.message = msg
            job.progress = max(0.0, min(1.0, frac))
            if time.time() - last[0] > 0.3:
                last[0] = time.time()
                self._emit(job)

        try:
            site_dir = d / "site"
            if spec["kind"] == "generated":
                sites.build_generated_site(site_dir, dict(spec), progress)
            elif spec["kind"] == "gotm_case":
                sites.build_case_site(site_dir, spec["case"])
            elif spec["kind"] == "imported":
                if server_mode():  # only uploads into the user's own imports/ folder
                    from . import imports

                    src = imports.resolve(spec["path"])
                else:
                    src = Path(spec["path"])
                sites.import_site(site_dir, src)
            info = sites.load_site(site_dir) or {}
            if spec["kind"] == "generated" and info.get("depth") and not spec.get("depth"):
                spec["depth"] = info["depth"]
            p = projects._read(d / "project.json")
            p["site_status"] = "ready"
            p["site"] = spec
            # keep roughly 1 m vertical resolution (as in Vijayakumaran et al.: 83 levels for 83 m)
            # when the template's level count is grossly mismatched with the new site's depth
            depth = spec.get("depth") or info.get("depth")
            sim = p.get("simulation", {})
            if depth and sim.get("nlev") and abs(sim["nlev"] - depth) / depth > 0.5:
                sim["nlev"] = int(max(10, min(150, round(depth))))
                p["simulation"] = sim
            projects._write(d / "project.json", p)
            job.status = "done"
            job.progress = 1.0
            job.message = "站点就绪"
        except Exception as e:
            job.status = "failed"
            job.error = str(e)
            traceback.print_exc()
            p = projects._read(d / "project.json")
            p["site_status"] = "error"
            p["site_error"] = str(e)
            projects._write(d / "project.json", p)
        job.finished = _now()
        self._persist(job)
        self._emit(job)
        events.emit("project", {"id": job.project})

    # ------------------------------------------------------------- run job
    def start_runs(self, pid: str, items: list[dict], experiment_id: str | None = None,
                   sim_override: dict | None = None) -> list[dict]:
        """items: [{config_id, label}] — one GOTM run each."""
        proj = projects.get_project(pid)
        if proj.get("site_status") != "ready":
            raise RuntimeError("站点数据尚未构建，请先在“站点”页构建站点")
        if gotm_executable() is None:
            raise RuntimeError("找不到 GOTM 内核，请先运行 pnpm kernel")
        sim = dict(proj["simulation"])
        if sim_override:
            sim.update(sim_override)
        for guard in run_guards:
            guard(len(items), sim, pid, [it["config_id"] for it in items])
        out = []
        batch = uuid.uuid4().hex[:6]
        for it in items:
            cfg = projects.get_config(pid, it["config_id"])
            rid = f"{dt.datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:4]}"
            run = {
                "id": rid, "label": it.get("label") or cfg["name"], "config_id": cfg["id"], "config_name": cfg["name"],
                "experiment_id": experiment_id, "batch": batch, "spec": cfg["spec"], "simulation": sim,
                "status": "queued", "created": _now(), "progress": 0.0,
            }
            projects.write_run(pid, run)
            job = Job("run", pid, run["label"], run_id=rid, experiment_id=experiment_id)
            run["job_id"] = job.id
            projects.write_run(pid, run)
            self._enqueue_run(job, sim)
            out.append(run)
        events.emit("runs", {"project": pid})
        return out

    def _enqueue_run(self, job: Job, sim: dict) -> None:
        with self.lock:
            self.jobs[job.id] = job
        self._persist(job, {"sim": sim})
        self.scheduler.submit(job.owner, lambda: self._run_worker(job, sim), job.id, job.label, priority=0)
        self._emit(job)

    def _update_run_record(self, job: Job, **fields) -> None:
        try:
            run = projects.get_run(job.project, job.meta["run_id"])
            run.update(fields)
            projects.write_run(job.project, run)
        except Exception:
            pass
        events.emit("run", {"project": job.project, "run_id": job.meta["run_id"], **fields}, owner=job.owner)

    def _run_worker(self, job: Job, sim: dict) -> None:
        if job.cancel_requested:
            return
        job.status = "running"
        job.started = _now()
        job.message = "准备配置"
        self._persist(job)
        self._emit(job)
        pid, rid = job.project, job.meta["run_id"]
        rdir = projects.run_dir(pid, rid)
        t0 = time.time()
        try:
            run = projects.get_run(pid, rid)
            d = projects.project_dir(pid)
            site = sites.load_site(d / "site")
            info = prepare_run(rdir, d / "site", site, sim, run["spec"])
            if job.cancel_requested:  # cancelled while the configuration was being prepared
                raise _Cancelled()
            self._update_run_record(job, status="running", started=job.started, timing=info["timing"], n_output=info["n_output"])
            total_days = (dt.date.fromisoformat(info["timing"]["stop"][:10]) - dt.date.fromisoformat(info["timing"]["start"][:10])).days
            exe = str(gotm_executable())
            with open(rdir / "gotm.log", "w") as log:
                job.proc = subprocess.Popen([exe, "gotm.yaml"], cwd=rdir, stdout=log, stderr=subprocess.STDOUT,
                                            **gotm_popen_kwargs())
                lower_priority(job.proc.pid)
                job.message = "GOTM 运行中"
                last_emit = 0.0
                while job.proc.poll() is None:
                    time.sleep(1.0)
                    if job.cancel_requested:  # a cancel that raced the process start
                        _terminate(job.proc)
                    days = _nc_days(rdir / "result.nc")
                    if days is not None and total_days > 0:
                        job.progress = min(0.999, days / total_days)
                        job.message = f"已模拟 {days} / {total_days} 天"
                    if time.time() - last_emit > 1.0:
                        last_emit = time.time()
                        self._emit(job)
                        events.emit("run", {"project": pid, "run_id": rid, "status": "running", "progress": job.progress}, owner=job.owner)
                rc = job.proc.returncode
            if job.cancel_requested:
                job.status = "cancelled"
            elif rc != 0:
                job.status = "failed"
                job.error = _log_error(rdir / "gotm.log") or f"GOTM 退出码 {rc}"
            else:
                job.status = "done"
                job.progress = 1.0
                job.message = "完成"
        except _Cancelled:
            job.status = "cancelled"
        except Exception as e:
            job.status = "failed"
            job.error = str(e)
            traceback.print_exc()
        job.finished = _now()
        elapsed = round(time.time() - t0, 1)
        job.cpu_seconds = elapsed
        self._update_run_record(job, status=job.status, finished=job.finished, elapsed=elapsed, error=job.error,
                                progress=job.progress)
        self._persist(job)
        self._emit(job)
        try:
            from . import storage

            storage.after_run(job.user_id)
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------- restart
    def recover(self) -> None:
        """After a restart: running jobs were killed with the old process; queued runs go back in the queue."""
        try:
            rows = db.rows("SELECT * FROM jobs WHERE status IN ('queued', 'running')")
        except Exception as e:  # noqa: BLE001
            print("job recovery skipped:", e)
            return
        for r in rows:
            owner = _owner_for(r["user_id"])
            if r["status"] == "running" or r["kind"] != "run" or owner is None:
                db.run("UPDATE jobs SET status = 'interrupted', finished = ?, error = ? WHERE id = ?",
                       (_now(), "服务重启，任务被中断", r["id"]))
                continue
            spec = db.loads(r["spec"], {}) or {}
            meta = db.loads(r["meta"], {}) or {}
            with as_user(owner):
                try:
                    run = projects.get_run(r["project"], meta["run_id"])
                except (KeyError, FileNotFoundError):
                    db.run("UPDATE jobs SET status = 'cancelled', finished = ? WHERE id = ?", (_now(), r["id"]))
                    continue
                if run.get("status") != "queued":
                    db.run("UPDATE jobs SET status = 'cancelled', finished = ? WHERE id = ?", (_now(), r["id"]))
                    continue
                job = Job("run", r["project"], r["label"], **meta)
                job.id, job.created, job.owner = r["id"], r["created"], owner
                self._enqueue_run(job, spec.get("sim") or run.get("simulation") or {})


class _Cancelled(Exception):
    pass


def _terminate(proc: subprocess.Popen) -> None:
    try:
        if os.name == "nt":
            proc.terminate()  # gotm.exe has no children; TerminateProcess is enough
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except Exception:  # noqa: BLE001
        try:
            proc.terminate()
        except Exception:  # noqa: BLE001
            pass


def _owner_for(user_id: str | None) -> User | None:
    if not server_mode():
        return LOCAL_USER
    if not user_id:
        return None
    from .auth import accounts

    u = accounts.get_user(user_id)
    if not u or u["status"] != "active":
        return None
    return accounts.context_user(u)


def _nc_days(path: Path) -> int | None:
    if not path.exists():
        return None
    from .nclock import NC_LOCK

    try:
        import netCDF4

        with NC_LOCK:
            with netCDF4.Dataset(path) as ds:
                return len(ds.dimensions["time"])
    except Exception:
        return None


def _log_error(path: Path) -> str | None:
    try:
        lines = path.read_text(errors="replace").splitlines()
    except Exception:
        return None
    hits = [i for i, l in enumerate(lines) if "FATAL" in l or "ERROR" in l or "UNFULFILLED" in l]
    if hits:
        i = hits[0]
        return "\n".join(l.strip() for l in lines[i : i + 6])
    return "\n".join(lines[-5:])


RUNNER: Runner | None = None
_runner_lock = threading.Lock()


def get_runner() -> Runner:
    global RUNNER
    with _runner_lock:
        if RUNNER is None:
            RUNNER = Runner()
        return RUNNER
