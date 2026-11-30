"""Shoal HTTP + WebSocket API (FastAPI).

Run with:  uvicorn shoal.server:app --port 8765   (pnpm dev starts it for you)
The server binds to 127.0.0.1 only: it reads and writes files in the workspace.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse

from . import events, projects, results, yamlio
from .config import FROZEN, REPO, kernel_info, load_settings, save_settings
from .context import NoUserError, as_user, known_users, server_mode
from .version import __version__
from .ecosystem import builder, foodweb
from .ecosystem.hosts import HOSTS, host_summary
from .auth import accounts
from .auth.ratelimit import RateLimited
from .auth.web import AuthMiddleware, rate_limited_response, router as auth_router
from .admin.router import router as admin_router
from .api_v1 import install_router, router as api_v1_router
from .mcp import router as mcp_router
from .oauth import grant_run_guard, router as oauth_router
from .runner import get_runner, run_guards
from .scheduler import Busy, heavy
from . import storage
from .threed import resources, shelf

# the interactive API docs would show every endpoint to anyone on the network: desktop only
app = FastAPI(title="Shoal", version=__version__,
              **({"docs_url": None, "redoc_url": None, "openapi_url": None} if server_mode() else {}))
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)
# outermost: binds the signed-in user (server mode) before anything else runs
app.add_middleware(AuthMiddleware)
app.include_router(auth_router)
app.include_router(admin_router)
app.include_router(oauth_router)
app.include_router(api_v1_router)
app.include_router(install_router)
app.include_router(mcp_router)


@app.on_event("startup")
async def _startup() -> None:
    import os

    if not server_mode() and os.environ.get("SHOAL_PUBLIC_URL"):
        # a public address but no login: almost certainly SHOAL_MODE=server is missing or mistyped
        raise RuntimeError("设置了 SHOAL_PUBLIC_URL 却在桌面模式（无需登录）下启动：请检查 SHOAL_MODE=server 是否写对。")
    events.bind_loop(asyncio.get_running_loop())
    if server_mode():
        from .oauth import ensure_cli_client

        ensure_cli_client()
    get_runner().recover()
    _recover_interrupted()
    _seed_demo()
    if server_mode():
        storage.start_maintenance_thread()


def _recover_interrupted() -> None:
    """A restart kills background jobs: reset states that would otherwise stay 'building' / 'running' forever."""
    for u in known_users():
        with as_user(u):
            try:
                _recover_user()
            except Exception as e:  # noqa: BLE001 - one broken user root must not stop the server
                print(f"recover {u.id} failed:", e)


def _recover_user() -> None:
    from .sites.builder import load_site

    for p in projects.list_projects():
        d = projects.project_dir(p["id"])
        if p.get("site_status") == "building":
            proj = projects._read(d / "project.json")
            proj["site_status"] = "ready" if load_site(d / "site") else "missing"
            projects._write(d / "project.json", proj)
        live = {j.id for j in get_runner().active()}
        for r in projects.list_runs(p["id"]):
            if r.get("job_id") in live:
                continue  # put back in the queue by Runner.recover() (it may already have started)
            if r.get("status") in ("running", "queued"):
                r["status"] = "failed"
                r["error"] = "后端重启，运行被中断，请重新运行"
                projects.write_run(p["id"], r)
        for st in shelf.list_studies(p["id"]):
            if st.get("status") == "running":
                full = shelf.get_study(p["id"], st["id"])
                full["status"] = "failed"
                full["error"] = "后端重启，计算被中断；已下载的数据有缓存，可重新开始"
                shelf.save_study(p["id"], full)


def _seed_user_demo(user: dict) -> None:
    """A new server account starts with the offline demo project, like a fresh desktop install."""
    import threading

    from .auth.accounts import context_user

    owner = context_user(user)

    def work() -> None:
        with as_user(owner):
            try:
                p = projects.create_project("离线演示：北海北部水柱", "offline_demo")
                get_runner().build_site(p["id"])
            except Exception as e:  # noqa: BLE001
                print("seed demo for new user failed:", e)

    threading.Thread(target=work, daemon=True, name="seed-demo").start()


accounts.on_user_created.append(_seed_user_demo)
run_guards.append(storage.run_guard)
run_guards.append(grant_run_guard)
accounts.on_user_disabled.append(lambda uid: get_runner().cancel_user(uid))


def _seed_demo() -> None:
    """First launch: create the offline demo project so the app is usable immediately (desktop; server users
    get theirs when the account is created)."""
    if server_mode() or projects.list_projects():
        return
    try:
        p = projects.create_project("离线演示：北海北部水柱", "offline_demo")
        get_runner().build_site(p["id"])
    except Exception as e:  # pragma: no cover
        print("seed demo failed:", e)


@app.exception_handler(Busy)
async def _busy(_, exc: Busy):
    return JSONResponse(status_code=503, content={"detail": str(exc)}, headers={"Retry-After": "15"})


@app.exception_handler(RateLimited)
async def _rate_limited(_, exc: RateLimited):
    return rate_limited_response(exc)


@app.exception_handler(PermissionError)
async def _forbidden(_, exc: PermissionError):
    if isinstance(exc, NoUserError):
        return JSONResponse(status_code=401, content={"detail": str(exc) or "请先登录"})
    return JSONResponse(status_code=403, content={"detail": str(exc) or "没有权限"})


@app.exception_handler(NoUserError)
async def _no_user(_, exc: NoUserError):
    return JSONResponse(status_code=401, content={"detail": str(exc) or "请先登录"})


@app.exception_handler(KeyError)
async def _key_error(_, exc: KeyError):
    return JSONResponse(status_code=404, content={"detail": str(exc).strip("'\"")})


@app.exception_handler(FileNotFoundError)
async def _fnf(_, exc: FileNotFoundError):
    return JSONResponse(status_code=404, content={"detail": str(exc)})


@app.exception_handler(ValueError)
async def _value_error(_, exc: ValueError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(RuntimeError)
async def _runtime_error(_, exc: RuntimeError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


# ------------------------------------------------------------------ system
@app.get("/api/health")
def health() -> dict:
    return {"ok": True, "app": "shoal", "version": __version__}


# ------------------------------------------------------------------ desktop app: version, updates, quit
def _active_jobs() -> int:
    return len(get_runner().active())


@app.get("/api/app")
def app_info() -> dict:
    from .desktop import state as desktop, updater

    if server_mode():
        return {"version": __version__, "mode": "server", "desktop": False, "frozen": FROZEN, "platform": "server",
                "active_jobs": 0, "update": {"phase": "idle"}}
    return {"version": __version__, "mode": "desktop", "desktop": desktop.desktop, "frozen": FROZEN,
            "platform": updater.platform_key(), "active_jobs": _active_jobs(), "update": updater.state()}


def _desktop_only() -> None:
    if server_mode():
        raise HTTPException(404, "Not Found")


@app.post("/api/app/update/check")
def app_update_check() -> dict:
    _desktop_only()
    from .desktop import updater

    return updater.check()


@app.post("/api/app/update/install")
def app_update_install() -> dict:
    _desktop_only()
    from .desktop import state as desktop, updater

    n = _active_jobs()
    if n:
        raise HTTPException(409, f"还有 {n} 个计算在运行。等它们结束（或先取消）后再更新。")
    if not desktop.desktop:
        raise HTTPException(400, "只有安装版 Shoal 能自动更新。")
    return updater.install(desktop.request_quit)


@app.post("/api/app/update/dismiss")
def app_update_dismiss() -> dict:
    _desktop_only()
    from .desktop import updater

    updater.dismiss_result()
    return updater.state()


@app.post("/api/app/quit")
def app_quit(data: dict = Body(default={})) -> dict:
    _desktop_only()
    from .desktop import state as desktop

    if not desktop.desktop:
        raise HTTPException(400, "从源码运行（pnpm dev）时请在终端里按 Ctrl+C 结束。")
    n = _active_jobs()
    if n and not data.get("force"):
        raise HTTPException(409, f"还有 {n} 个计算在运行，退出会停止它们。")
    desktop.request_quit()
    return {"ok": True}


@app.get("/api/kernel")
def kernel() -> dict:
    return {"kernel": kernel_info(), "system": system()}


@app.get("/api/settings")
def get_settings() -> dict:
    s = load_settings()
    a = s.get("assistant", {})
    a["has_key"] = bool(a.get("api_key"))
    key = a.get("api_key") or ""
    a["api_key_hint"] = f"{key[:3]}…{key[-4:]}" if len(key) > 10 else ""
    a["api_key"] = ""
    if server_mode():  # the server's parallelism is the administrator's; show this user's share instead
        s.pop("max_parallel_runs", None)
        s["mode"] = "server"
    return s


@app.put("/api/settings")
def put_settings(data: dict = Body(...)) -> dict:
    a = data.get("assistant")
    if isinstance(a, dict):
        if a.get("base_url"):
            from .assistant.agent import check_base_url

            check_base_url(str(a["base_url"]))
        if not a.get("api_key"):
            a.pop("api_key", None)
        a.pop("has_key", None)
        a.pop("api_key_hint", None)
    data.pop("mode", None)
    if server_mode():
        data.pop("max_parallel_runs", None)
    save_settings(data)
    return get_settings()


@app.get("/api/hosts")
def hosts() -> dict:
    official = builder.official_e2e_available()
    return {"hosts": [host_summary(h) for h in HOSTS.values()],
            "htl_defaults": {h: builder.htl_parameter_table(h) for h in HOSTS},
            "htl_defaults_by_engine": {e: {h: builder.htl_parameter_table(h, e) for h in HOSTS}
                                       for e in (("official", "reimplementation") if official else ("reimplementation",))},
            "e2e_engines": {"default": builder.default_e2e_engine(), "official_available": official,
                            "corrections_available": official and builder.official_corrections_available()},
            "param_docs": builder.PARAM_DOCS}


@app.get("/api/templates")
def templates() -> dict:
    return {"designs": [{"id": k, **v} for k, v in projects.DESIGNS.items()], "hosts": projects.HOST_NAME,
            "templates": [{"id": k, **v} for k, v in projects.TEMPLATES.items()],
            "site_presets": projects.SITE_PRESETS, "sim_presets": projects.SIM_PRESETS}


# ---------------------------------------------------------------- projects
@app.get("/api/projects")
def list_projects() -> list:
    return projects.list_projects()


@app.post("/api/projects")
def create_project(data: dict = Body(...)) -> dict:
    p = projects.create_project(data.get("name", ""), data.get("template", ""), data.get("site"),
                                data.get("simulation"), data.get("description", ""), data.get("designs"),
                                data.get("hosts"), bool(data.get("offline")))
    if data.get("build_site", True):
        get_runner().build_site(p["id"])
    return projects.get_project(p["id"])


@app.get("/api/projects/{pid}")
def get_project(pid: str) -> dict:
    p = projects.get_project(pid)
    p["jobs"] = [j.to_dict() for j in get_runner().active_for_project(pid)]
    return p


@app.patch("/api/projects/{pid}")
def patch_project(pid: str, data: dict = Body(...)) -> dict:
    site = data.get("site")
    if server_mode() and isinstance(site, dict) and site.get("kind") == "imported":
        from . import imports

        imports.resolve(str(site.get("path", "")))  # only the user's own uploads
    return projects.update_project(pid, data)


@app.post("/api/imports")
async def upload_import(request: Request, name: str = "") -> dict:
    """Upload a zipped GOTM set-up (request body = the zip) into the user's imports/ folder."""
    from . import imports
    from .auth.ratelimit import hit
    from .context import current_user

    uid = current_user().id
    hit("upload", uid, 10)
    try:
        size = int(request.headers.get("content-length") or 0)
    except ValueError:
        size = 0
    storage.check_room(min(size, imports.MAX_UPLOAD), "上传")
    result = await imports.receive_zip(request, name)
    storage.after_run(uid)
    return result


@app.delete("/api/projects/{pid}")
def delete_project(pid: str) -> dict:
    projects.project_dir(pid)
    get_runner().cancel_for(pid)
    projects.delete_project(pid)
    _rescan()
    return {"ok": True}


def _rescan() -> None:
    from .context import current_user

    storage.after_run(current_user().id)


@app.post("/api/projects/{pid}/site/build")
def build_site(pid: str) -> dict:
    projects.project_dir(pid)  # someone else's project answers 404 before anything else is checked
    storage.check_room(0, "构建站点")
    return get_runner().build_site(pid)


@app.get("/api/trash")
def trash_list() -> list:
    return storage.list_trash()


@app.post("/api/trash/empty")
def trash_empty() -> dict:
    return storage.empty_trash()


@app.post("/api/trash/restore")
def trash_restore(data: dict = Body(...)) -> dict:
    r = storage.restore_trash(str(data.get("name", "")))
    _rescan()
    return r


@app.get("/api/projects/{pid}/site/forcing")
def site_forcing(pid: str) -> dict:
    """Daily-mean meteorology and WOA profiles of the site, for the site page charts."""
    import numpy as np

    d = projects.project_dir(pid) / "site"
    info = json.loads((d / "site.json").read_text()) if (d / "site.json").exists() else None
    if not info:
        raise HTTPException(404, "站点尚未构建")
    out: dict[str, Any] = {"site": info}
    met = d / "meteo_era5.dat"
    if met.exists():
        days: dict[str, list] = {}
        for line in met.read_text().splitlines():
            parts = line.split()
            if len(parts) < 9:
                continue
            days.setdefault(parts[0], []).append([float(x) for x in parts[2:]])
        keys = sorted(days)
        arr = np.array([np.mean(days[k], axis=0) for k in keys])
        out["meteo"] = {"date": keys, "u10": arr[:, 0].round(2).tolist(), "v10": arr[:, 1].round(2).tolist(),
                        "airp": arr[:, 2].round(1).tolist(), "airt": arr[:, 3].round(2).tolist(),
                        "hum": arr[:, 4].round(1).tolist(), "cloud": arr[:, 5].round(2).tolist(),
                        "swr": arr[:, 6].round(1).tolist(),
                        "wind": np.hypot(arr[:, 0], arr[:, 1]).round(2).tolist()}
    woa = d / "woa.json"
    if woa.exists():
        w = json.loads(woa.read_text())
        dep = info.get("depth", 100)
        k = [i for i, z in enumerate(w["depth"]) if z <= dep]
        out["woa"] = {"depth": [w["depth"][i] for i in k],
                      **{v: [[m[i] for i in k] for m in w[v]] for v in ("temperature", "salinity", "nitrate", "phosphate", "silicate", "oxygen") if v in w}}
    return out


# ------------------------------------------------------------------ configs
@app.get("/api/projects/{pid}/configs")
def list_configs(pid: str) -> list:
    return projects.list_configs(pid)


@app.post("/api/projects/{pid}/configs")
def save_config(pid: str, data: dict = Body(...)) -> dict:
    return projects.save_config(pid, data)


@app.delete("/api/projects/{pid}/configs/{cid}")
def delete_config(pid: str, cid: str) -> dict:
    projects.delete_config(pid, cid)
    return {"ok": True}


@app.post("/api/fabm_yaml")
def fabm_yaml(spec: dict = Body(...)) -> PlainTextResponse:
    return PlainTextResponse(yamlio.dumps(builder.build_fabm_yaml(spec)))


@app.post("/api/foodweb")
def foodweb_graph(spec: dict = Body(...)) -> dict:
    return foodweb.build_graph(spec)


# -------------------------------------------------------------- experiments
@app.get("/api/projects/{pid}/experiments")
def list_experiments(pid: str) -> list:
    return projects.list_experiments(pid)


@app.post("/api/projects/{pid}/experiments")
def save_experiment(pid: str, data: dict = Body(...)) -> dict:
    return projects.save_experiment(pid, data)


@app.delete("/api/projects/{pid}/experiments/{eid}")
def delete_experiment(pid: str, eid: str) -> dict:
    projects.delete_experiment(pid, eid)
    return {"ok": True}


@app.post("/api/projects/{pid}/experiments/{eid}/run")
def run_experiment(pid: str, eid: str, data: dict = Body(default={})) -> list:
    exp = next((e for e in projects.list_experiments(pid) if e["id"] == eid), None)
    if exp is None:
        raise KeyError(f"实验不存在：{eid}")
    items = exp["items"]
    if data.get("only"):
        items = [i for i in items if i["config_id"] in data["only"]]
    return get_runner().start_runs(pid, items, eid, data.get("simulation"))


# --------------------------------------------------------------------- runs
@app.post("/api/projects/{pid}/runs")
def start_runs(pid: str, data: dict = Body(...)) -> list:
    return get_runner().start_runs(pid, data["items"], data.get("experiment_id"), data.get("simulation"))


@app.get("/api/projects/{pid}/runs")
def list_runs(pid: str) -> list:
    return projects.list_runs(pid)


@app.get("/api/projects/{pid}/runs/{rid}")
def get_run(pid: str, rid: str) -> dict:
    return projects.get_run(pid, rid)


@app.patch("/api/projects/{pid}/runs/{rid}")
def patch_run(pid: str, rid: str, data: dict = Body(...)) -> dict:
    run = projects.get_run(pid, rid)
    for k in ("label", "starred", "notes"):
        if k in data:
            run[k] = data[k]
    projects.write_run(pid, run)
    return run


@app.delete("/api/projects/{pid}/runs/{rid}")
def delete_run(pid: str, rid: str) -> dict:
    projects.run_dir(pid, rid)
    get_runner().cancel_for(pid, rid)
    projects.delete_run(pid, rid)
    _rescan()
    return {"ok": True}


@app.get("/api/projects/{pid}/runs/{rid}/file/{name}")
def run_file(pid: str, rid: str, name: str):
    if name not in ("gotm.yaml", "fabm.yaml", "gotm.log", "result.nc"):
        raise HTTPException(400, "不支持的文件")
    f = projects.run_dir(pid, rid) / name
    if not f.exists():
        raise HTTPException(404, "文件不存在")
    if name == "result.nc":
        return FileResponse(f, filename=f"{rid}.nc")
    text = f.read_text(errors="replace")
    if name == "gotm.log" and len(text) > 400_000:
        text = text[:100_000] + "\n…\n" + text[-200_000:]
    return PlainTextResponse(text)


def _rd(pid: str, rid: str) -> Path:
    return projects.run_dir(pid, rid)


def _labelled(pid: str, run_ids: list[str]) -> list[tuple[str, Path]]:
    out = []
    for rid in run_ids:
        run = projects.get_run(pid, rid)
        out.append((run.get("label", rid), _rd(pid, rid)))
    return out


@app.get("/api/projects/{pid}/runs/{rid}/variables")
def run_variables(pid: str, rid: str) -> dict:
    return results.list_variables(_rd(pid, rid))


@app.get("/api/projects/{pid}/runs/{rid}/hovmoller")
@heavy
def run_hovmoller(pid: str, rid: str, var: str, start: str | None = None, end: str | None = None) -> dict:
    return results.hovmoller(_rd(pid, rid), var, start, end)


@app.get("/api/projects/{pid}/runs/{rid}/summary")
@heavy
def run_summary(pid: str, rid: str) -> dict:
    return results.summary(_rd(pid, rid), projects.get_run(pid, rid))


@app.get("/api/projects/{pid}/runs/{rid}/spectrum")
@heavy
def run_spectrum(pid: str, rid: str, start: str | None = None, end: str | None = None) -> dict:
    return results.size_spectrum(_rd(pid, rid), projects.get_run(pid, rid), start, end)


@app.get("/api/projects/{pid}/runs/{rid}/foodweb")
@heavy
def run_foodweb(pid: str, rid: str) -> dict:
    run = projects.get_run(pid, rid)
    g = foodweb.build_graph(run["spec"])
    try:
        g["state"] = results.foodweb_state(_rd(pid, rid), run)
    except FileNotFoundError:
        g["state"] = {}
    return g


@app.post("/api/projects/{pid}/results/timeseries")
@heavy
def res_timeseries(pid: str, data: dict = Body(...)) -> dict:
    return results.timeseries(_labelled(pid, data["run_ids"]), data["var"], data.get("mode", "integral"),
                              data.get("start"), data.get("end"))


@app.post("/api/projects/{pid}/results/annual")
@heavy
def res_annual(pid: str, data: dict = Body(...)) -> dict:
    return results.annual_cycle(_labelled(pid, data["run_ids"]), data["var"], data.get("mode", "integral"),
                                data.get("start"), data.get("end"))


@app.post("/api/projects/{pid}/results/profiles")
@heavy
def res_profiles(pid: str, data: dict = Body(...)) -> dict:
    return results.profiles(_labelled(pid, data["run_ids"]), data["var"], data.get("months"), data.get("start"), data.get("end"))


@app.post("/api/projects/{pid}/results/compare")
@heavy
def res_compare(pid: str, data: dict = Body(...)) -> dict:
    runs = []
    for rid in data["run_ids"]:
        run = projects.get_run(pid, rid)
        runs.append((run.get("label", rid), _rd(pid, rid), run))
    return results.compare(runs)


@app.post("/api/projects/{pid}/results/difference")
@heavy
def res_difference(pid: str, data: dict = Body(...)) -> dict:
    return results.difference(_rd(pid, data["a"]), _rd(pid, data["b"]), data["var"], data.get("start"), data.get("end"))


# ------------------------------------------------------------- research checks
@app.get("/api/projects/{pid}/runs/{rid}/validation")
@heavy
def run_validation(pid: str, rid: str) -> dict:
    from . import analysis

    return analysis.validation(_rd(pid, rid), projects.get_run(pid, rid), projects.project_dir(pid) / "site")


@app.get("/api/projects/{pid}/runs/{rid}/spinup")
@heavy
def run_spinup(pid: str, rid: str) -> dict:
    from . import analysis

    return analysis.spinup(_rd(pid, rid), projects.get_run(pid, rid))


@app.post("/api/projects/{pid}/scan")
def create_scan(pid: str, data: dict = Body(...)) -> dict:
    exp = projects.create_scan(pid, data)
    if data.get("start"):
        get_runner().start_runs(pid, exp["items"], exp["id"])
    return exp


@app.post("/api/projects/{pid}/scan2d")
def create_scan2d(pid: str, data: dict = Body(...)) -> dict:
    exp = projects.create_scan2d(pid, data)
    if data.get("start"):
        get_runner().start_runs(pid, exp["items"], exp["id"])
    return exp


@app.post("/api/projects/{pid}/designs")
def add_designs(pid: str, data: dict = Body(...)) -> list:
    """Add experiments from built-in templates to a project; optionally start their runs."""
    exps = projects.add_designs(pid, data.get("designs") or [], data.get("hosts"))
    if data.get("start"):
        for e in exps:
            get_runner().start_runs(pid, e["items"], e["id"])
    return exps


@app.get("/api/projects/{pid}/shelf/{sid}/regions")
@heavy
def shelf_regions(pid: str, sid: str) -> dict:
    from . import analysis

    r = shelf.study_results(pid, sid)
    return analysis.shelf_regions(r["results"], float(r["study"]["res"]))


@app.get("/api/shelf_regions")
def shelf_region_boxes() -> list:
    from . import analysis

    return [{"name": n, "box": [a0, a1, o0, o1]} for n, a0, a1, o0, o1 in analysis.REGIONS]


# --------------------------------------------------------------------- jobs
@app.get("/api/jobs")
def list_jobs() -> list:
    return get_runner().list()


@app.post("/api/jobs/{jid}/cancel")
def cancel_job(jid: str) -> dict:
    try:
        get_runner().cancel(jid)
    except KeyError:
        if server_mode():
            raise  # another user's (or no) job: 404
    return {"ok": True}


# ----------------------------------------------------------------- 3D shelf
@app.get("/api/system")
def system() -> dict:
    info = resources.system_info()
    from .context import current_user

    if server_mode() and not current_user().is_admin:  # machine details are the administrator's
        info = {k: info[k] for k in ("max_parallel_runs", "gotm_available", "pygetm_available") if k in info}
    return info


@app.post("/api/projects/{pid}/shelf/plan")
def shelf_plan(pid: str, data: dict = Body(...)) -> dict:
    grid = shelf.plan_grid(data.get("box", shelf.AMM7_SHELF), float(data.get("res", 1.0)),
                           float(data.get("min_depth", 10)), float(data.get("max_depth", 200)))
    study = {"points": grid["points"], "config_ids": data.get("config_ids", []), "years": int(data.get("years", 3)),
             "nlev": int(data.get("nlev", 30)), "dt": float(data.get("dt", 1800)),
             "tide_scale": float(data.get("tide_scale", 1.0))}
    # measured now: one real column-year per configuration on this machine (threed/speed.py)
    try:
        est = shelf.estimate_study(pid, study, measure=True)
    except RuntimeError as e:
        raise HTTPException(400, str(e)) from e
    return {"grid": grid, "estimate": est}


@app.get("/api/projects/{pid}/shelf")
def shelf_list(pid: str) -> list:
    return shelf.list_studies(pid)


@app.post("/api/projects/{pid}/shelf")
def shelf_create(pid: str, data: dict = Body(...)) -> dict:
    return shelf.create_study(pid, data)


@app.get("/api/projects/{pid}/shelf/{sid}")
def shelf_get(pid: str, sid: str) -> dict:
    return shelf.get_study(pid, sid)


@app.delete("/api/projects/{pid}/shelf/{sid}")
def shelf_delete(pid: str, sid: str) -> dict:
    shelf.delete_study(pid, sid)
    return {"ok": True}


@app.post("/api/projects/{pid}/shelf/{sid}/start")
def shelf_start(pid: str, sid: str, data: dict = Body(default={})) -> dict:
    st = shelf.get_study(pid, sid)  # 404 for someone else's study before the quota check
    if server_mode():
        est = shelf.estimate_study(pid, st)
        storage.check_room(int(float(est.get("disk_gb", 0)) * storage.GB), "这个陆架研究")
    return shelf.ShelfJob(get_runner(), pid, sid, data.get("only")).start()


@app.get("/api/projects/{pid}/shelf/{sid}/results")
def shelf_results(pid: str, sid: str) -> dict:
    return shelf.study_results(pid, sid)


@app.get("/api/point")
def point_info(lat: float, lon: float) -> dict:
    """Water depth at a point (ETOPO) and whether it is land — used by the site picker."""
    from .data import sources

    try:
        return {"lat": lat, "lon": lon, "depth": round(sources.point_depth(lat, lon), 1), "land": False}
    except RuntimeError as e:
        return {"lat": lat, "lon": lon, "depth": None, "land": "陆地" in str(e), "error": str(e)}


@app.get("/api/landmask")
def landmask(lat0: float, lat1: float, lon0: float, lon1: float, res: float = 0.1) -> dict:
    return shelf.landmask([lat0, lat1, lon0, lon1], res)


# ---------------------------------------------------------------- assistant
@app.post("/api/assistant/chat")
def assistant_chat(data: dict = Body(...)) -> dict:
    from .assistant import agent

    return agent.start_chat(data)


@app.post("/api/assistant/apply")
def assistant_apply(data: dict = Body(...)) -> dict:
    from .assistant import agent

    return agent.apply_proposal(data)


@app.get("/api/me/usage")
def my_usage() -> dict:
    """This user's share of the compute and (server mode) storage."""
    from .context import current_user

    uid = current_user().id
    out = {"compute": get_runner().user_status(uid)}
    if server_mode():  # desktop has no quota; scanning a large workspace for nothing would be wasted work
        out["storage"] = storage.usage_summary(uid)
    return out


@app.get("/api/proposals")
def list_proposals(status: str = "pending") -> list:
    from . import ops

    return ops.list_proposals(status or None)


@app.post("/api/assistant/test")
def assistant_test(data: dict = Body(default={})) -> dict:
    from .assistant import agent

    return agent.test_connection(data)


# ------------------------------------------------------------------- events
@app.websocket("/api/events")
async def ws_events(ws: WebSocket) -> None:
    from .context import current_user_or_none

    await ws.accept()
    me = current_user_or_none()
    q = events.subscribe(me.id if me else None)
    token = ws.scope.get("state", {}).get("shoal_session_token")
    try:
        await ws.send_text(json.dumps({"event": "hello", "payload": {"jobs": get_runner().list()}}))
        while True:
            try:
                msg = await asyncio.wait_for(q.get(), timeout=60)
            except asyncio.TimeoutError:
                # signed out, password changed or account disabled since the connection opened: stop streaming
                if server_mode() and (not token or await asyncio.to_thread(accounts.session_user, token) is None):
                    await ws.close(code=4401)
                    return
                continue
            batch = [msg]
            while not q.empty() and len(batch) < 50:
                batch.append(q.get_nowait())
            await ws.send_text(json.dumps({"event": "batch", "payload": batch}, ensure_ascii=False))
    except (WebSocketDisconnect, RuntimeError):
        pass
    except asyncio.CancelledError:
        # server shutting down / auto-reload: close quietly instead of logging a traceback
        try:
            await ws.close(code=1001)
        except Exception:  # noqa: BLE001
            pass
    finally:
        events.unsubscribe(q)


# CLI packages (Caddy serves them on the real server; this covers development and plain uvicorn)
def _mount_downloads() -> None:
    from fastapi.staticfiles import StaticFiles

    from .api_v1 import downloads_dir

    d = downloads_dir()
    if d.is_dir():
        app.mount("/downloads", StaticFiles(directory=d), name="downloads")


_mount_downloads()

# Serve a production build of the frontend if present (pnpm build)
_dist = REPO / "frontend" / "dist"
if _dist.exists():
    from fastapi.staticfiles import StaticFiles

    app.mount("/", StaticFiles(directory=_dist, html=True), name="frontend")
