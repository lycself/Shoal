"""Admin API (server mode, role = admin): users, resources, system (multi-user design §9).

The administrator sees usage only — counts, gigabytes, core-hours — never project names, configurations,
results, AI conversations or keys.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import platform

from fastapi import APIRouter, Body, HTTPException

from .. import db, serversettings, storage
from ..auth import accounts, mail
from ..context import current_user_or_none, server_mode
from ..scheduler import get_scheduler
from ..version import __version__

router = APIRouter(prefix="/api/admin")


def _admin():
    u = current_user_or_none()
    if not server_mode():
        raise HTTPException(404, "Not Found")
    if u is None:
        raise HTTPException(401, "请先登录。")
    if not u.is_admin or u.scopes is not None:  # browser sessions only, never a CLI / MCP token
        raise HTTPException(403, "需要管理员权限。")
    return u


def _since(days: int) -> str:
    return (dt.datetime.now() - dt.timedelta(days=days)).isoformat(timespec="seconds")


# ------------------------------------------------------------------ users
@router.get("/users")
def users() -> list:
    _admin()
    s = serversettings.get_all()
    overview = get_scheduler().overview()["users"]
    cpu = {r["user_id"]: r["s"] for r in db.rows(
        "SELECT user_id, SUM(cpu_seconds) AS s FROM jobs WHERE created >= ? GROUP BY user_id", (_since(30),))}
    grants = {r["user_id"]: r["n"] for r in db.rows(
        "SELECT user_id, COUNT(*) AS n FROM oauth_grants WHERE revoked_at IS NULL GROUP BY user_id")}
    calls = {r["user_id"]: r["n"] for r in db.rows(
        "SELECT user_id, COUNT(*) AS n FROM api_calls WHERE at >= ? GROUP BY user_id", (db.after(days=-30),))}
    out = []
    for u in db.rows("SELECT * FROM users ORDER BY created_at"):
        use = db.row("SELECT * FROM usage WHERE user_id = ?", (u["id"],)) or {}
        q = u["quota_gb"] if u["quota_gb"] is not None else s["default_quota_gb"]
        o = overview.get(u["id"], {})
        out.append({**accounts.public(u),
                    "used_gb": round((use.get("bytes") or 0) / storage.GB, 2),
                    "trash_gb": round((use.get("trash_bytes") or 0) / storage.GB, 2),
                    "quota_gb": q, "quota_custom": u["quota_gb"] is not None,
                    "n_projects": use.get("n_projects") or 0, "n_runs": use.get("n_runs") or 0,
                    "running": o.get("running", 0), "queued": o.get("queued", 0), "share": o.get("share", 0),
                    "cpu_hours_30d": round((cpu.get(u["id"]) or 0) / 3600, 1),
                    "run_cap": u["run_cap"], "weight": u["weight"], "pinned_slots": u["pinned_slots"],
                    "grants": grants.get(u["id"], 0), "calls_30d": calls.get(u["id"], 0)})
    return out


@router.patch("/users/{user_id}")
def set_allocation(user_id: str, data: dict = Body(...)) -> dict:
    me = _admin()
    u = accounts.set_allocation(user_id, data, me.id)
    get_scheduler().invalidate()
    if "quota_gb" in data:
        storage.after_run(user_id)
    return u


@router.post("/users/{user_id}/status")
def set_status(user_id: str, data: dict = Body(...)) -> dict:
    me = _admin()
    return accounts.set_status(user_id, str(data.get("status", "")), me.id)


@router.post("/users/{user_id}/reset-password")
def reset_password(user_id: str) -> dict:
    me = _admin()
    return accounts.admin_reset_password(user_id, me.id)


@router.post("/users/{user_id}/email")
def set_email(user_id: str, data: dict = Body(...)) -> dict:
    me = _admin()
    return accounts.admin_set_email(user_id, str(data.get("email", "")), me.id)


@router.post("/users/{user_id}/rescan")
def rescan(user_id: str) -> dict:
    _admin()
    r = storage.scan_user(user_id)
    return {"used_gb": round(r["bytes"] / storage.GB, 2)}


# ------------------------------------------------------------------ resources
def _hardware() -> dict:
    import psutil

    vm = psutil.virtual_memory()
    try:
        phys = psutil.cpu_count(logical=False) or os.cpu_count()
    except Exception:  # noqa: BLE001
        phys = os.cpu_count()
    try:
        load = [round(x, 2) for x in os.getloadavg()]
    except (OSError, AttributeError):
        load = []
    return {"platform": f"{platform.system()} {platform.machine()}", "processor": platform.processor(),
            "cpu_logical": os.cpu_count(), "cpu_physical": phys, "load": load,
            "cpu_percent": psutil.cpu_percent(interval=None),
            "memory_total_gb": round(vm.total / storage.GB, 1), "memory_available_gb": round(vm.available / storage.GB, 1),
            **{f"disk_{k}": v for k, v in storage.disk().items()}}


def _benchmark() -> dict | None:
    from ..config import workspace

    f = workspace() / "benchmark.json"
    if f.exists():
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return None
    return None


@router.get("/resources")
def resources() -> dict:
    _admin()
    s = serversettings.get_all()
    hw = _hardware()
    ov = get_scheduler().overview()
    names = {r["id"]: r["display_name"] or r["username"] for r in db.rows("SELECT id, username, display_name FROM users")}
    ov["users"] = [{"user_id": k, "name": names.get(k, k), **v} for k, v in ov["users"].items()]
    quotas = db.row("SELECT SUM(COALESCE(quota_gb, ?)) AS q FROM users WHERE status = 'active'", (s["default_quota_gb"],))
    total_quota = float(quotas["q"] or 0)
    room = hw["disk_total_gb"] - s["cache_cap_gb"] - s["disk_floor_gb"]
    return {"settings": s, "limits": {"max_slots": serversettings.max_slots()}, "hardware": hw, "scheduler": ov,
            "benchmark": _benchmark(), "quota_total_gb": round(total_quota, 1), "quota_room_gb": round(room, 1),
            "overcommitted": total_quota > room, "cache_gb": round(storage.cache_size() / storage.GB, 2)}


@router.put("/settings")
def put_settings(data: dict = Body(...)) -> dict:
    me = _admin()
    s = serversettings.update(data)
    accounts.admin_action(me.id, "settings", None, data)
    get_scheduler().invalidate()
    return s


# ------------------------------------------------------------------ system
@router.get("/system")
def system() -> dict:
    _admin()
    from ..config import kernel_info

    names = {r["id"]: r["username"] for r in db.rows("SELECT id, username FROM users")}
    audit = db.rows("SELECT * FROM login_audit ORDER BY id DESC LIMIT 500")
    for a in audit:
        a["username"] = names.get(a["user_id"], "")
    actions = db.rows("SELECT * FROM admin_actions ORDER BY id DESC LIMIT 200")
    for a in actions:
        a["admin"] = names.get(a["admin_id"], "命令行") if a["admin_id"] else "命令行"
        a["target"] = names.get(a["target_user_id"], a["target_user_id"] or "")
    try:
        from .. import api_v1

        cli = api_v1.cli_downloads()
    except Exception:  # noqa: BLE001
        cli = None
    k = kernel_info()
    return {"version": __version__, "kernel": {"gotm": k.get("gotm"), "fabm": k.get("fabm"), "gotm_available": k.get("gotm_available"),
                                               "pyfabm_available": k.get("pyfabm_available"), "built": k.get("built")},
            "mail": mail.status(), "disk": storage.disk(), "cache_gb": round(storage.cache_size() / storage.GB, 2),
            "public_url": os.environ.get("SHOAL_PUBLIC_URL", ""), "cli": cli, "login_audit": audit, "admin_actions": actions}


@router.post("/mail-test")
def mail_test() -> dict:
    me = _admin()
    mail.require_delivery()
    u = accounts.get_user(me.id)
    mail._send(u["email"], "Shoal 测试邮件", "这是一封测试邮件：Shoal 服务器的邮件发送配置正常。")
    return {"message": f"测试邮件已发送到 {u['email']}"}


@router.post("/cache/clear")
def cache_clear() -> dict:
    me = _admin()
    r = storage.clear_cache()
    accounts.admin_action(me.id, "clear_cache", None, r)
    return r


@router.post("/maintenance")
def run_maintenance() -> dict:
    _admin()
    storage.maintenance()
    return {"ok": True}
