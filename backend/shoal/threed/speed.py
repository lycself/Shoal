"""Measured model speed for shelf estimates.

Every "评估网格与算力" runs one real water column per selected configuration on this machine, with the study's
levels and time step and the project's own site forcing, for one model year. The runs go through the shared
scheduler like any other GOTM run (so they wait their turn and count against the user's share).

A single run does not show how much slower each run gets when many run at once (memory bandwidth, shared
caches, hyper-threads). That depends on the hardware only, so it comes from the machine's throughput test
(scripts/bench_parallel.py -> <workspace>/benchmark.json), measured once by the administrator.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from .. import projects
from ..config import gotm_executable, gotm_popen_kwargs, lower_priority, workspace
from ..context import current_user_or_none
from ..ecosystem import builder
from ..runs import prepare_run
from ..sites import builder as sites

# the last measurement per (project, configuration content, levels, time step, tides, GOTM binary): a study saved
# right after "评估" reuses it instead of measuring again
_CACHE: dict[str, dict] = {}
_LOCK = threading.Lock()


def _exe() -> str:
    exe = gotm_executable()
    if exe is None:
        raise RuntimeError("找不到 GOTM 内核，无法实测速度：请先编译内核。")
    return str(exe)


def cache_key(pid: str, spec: dict, nlev: int, dt: float, tide_scale: float) -> str:
    st = Path(_exe()).stat()
    raw = json.dumps([pid, builder.normalize_spec(spec), int(nlev), float(dt), float(tide_scale), st.st_size, st.st_mtime_ns],
                     sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def cached(key: str) -> dict | None:
    with _LOCK:
        return _CACHE.get(key)


def benchmark() -> dict | None:
    f = workspace() / "benchmark.json"
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def slowdown(n: int, bench: dict | None = None) -> float | None:
    """How many times slower each run is when n run at once, relative to one alone (None: never measured)."""
    bench = bench if bench is not None else benchmark()
    pts = sorted((int(r["n"]), float(r["seconds_per_run"])) for r in (bench or {}).get("results", [])
                 if not r.get("failed") and r.get("seconds_per_run"))
    if not pts or pts[0][0] != 1 or pts[0][1] <= 0:
        return None
    base = pts[0][1]
    if n <= 1:
        return 1.0
    for (n0, s0), (n1, s1) in zip(pts, pts[1:]):
        if n0 <= n <= n1:
            s = s0 + (s1 - s0) * (n - n0) / (n1 - n0)
            return max(1.0, s / base)
    return max(1.0, pts[-1][1] / base)  # beyond the largest n tested: keep the last ratio


def measure(pid: str, configs: list[dict], nlev: int, dt: float, tide_scale: float) -> dict[str, dict]:
    """Run one column-year per configuration now; returns {config id: {"sec_per_year", "wall", "together"}}."""
    from ..scheduler import get_scheduler

    exe = _exe()
    d = projects.project_dir(pid)
    try:
        site = sites.load_site(d / "site")
    except Exception as e:  # noqa: BLE001
        raise RuntimeError("这个项目还没有站点，无法实测速度：请先在“站点与强迫”里准备站点。") from e
    fy = site.get("forcing_years") or [2014, 2014]
    sim = {"mode": "repeat", "repeat_year": int(fy[-1]), "years": 1, "spinup_years": 0, "dt": float(dt), "nlev": int(nlev),
           "relax_ts_days": 30.0, "relax_nut_days": 365.0, "relax_nutrients": True, "output_unit": "month",
           "tide_scale": float(tide_scale)}
    scratch = Path(tempfile.mkdtemp(prefix="shoal-speed-"))
    owner = current_user_or_none()
    spans: dict[str, tuple[float, float]] = {}
    try:
        jobs = []
        for c in configs:
            rdir = scratch / c["id"]
            prepare_run(rdir, d / "site", site, sim, c["spec"])

            def one(rdir=rdir, cid=c["id"]):
                with open(rdir / "gotm.log", "w") as log:
                    t0 = time.time()
                    proc = subprocess.Popen([exe, "gotm.yaml"], cwd=rdir, stdout=log, stderr=subprocess.STDOUT, **gotm_popen_kwargs())
                    lower_priority(proc.pid)
                    rc = proc.wait()
                    t1 = time.time()
                if rc != 0:
                    tail = "\n".join((rdir / "gotm.log").read_text(errors="replace").splitlines()[-8:])
                    raise RuntimeError(f"实测运行失败（GOTM 返回 {rc}）：\n{tail}")
                spans[cid] = (t0, t1)

            jobs.append((c, get_scheduler().submit(owner, one, None, f"速度实测：{c['name']}", priority=0)))
        errors = []
        for c, fut in jobs:
            try:
                fut.result()
            except Exception as e:  # noqa: BLE001
                errors.append(f"{c['name']}：{e}")
        if errors:
            raise RuntimeError("；".join(errors))
    finally:
        shutil.rmtree(scratch, ignore_errors=True)

    bench = benchmark()
    out = {}
    for c in configs:
        t0, t1 = spans[c["id"]]
        mid = (t0 + t1) / 2
        # the probes ran side by side: undo the slow-down they caused each other to get the speed of one alone
        together = sum(1 for a, b in spans.values() if a <= mid <= b)
        f = slowdown(together, bench) or 1.0
        res = {"sec_per_year": round((t1 - t0) / f, 2), "wall": round(t1 - t0, 2), "together": together,
               "at": time.time()}
        out[c["id"]] = res
        with _LOCK:
            _CACHE[cache_key(pid, c["spec"], nlev, dt, tide_scale)] = res
    return out
