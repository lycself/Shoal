"""Stable API for the shoal CLI (multi-user design §12.4).

Everything under /api/v1 needs a bearer token in server mode (shoal.oauth) and keeps its shape across server
upgrades; the web app's own /api/* stays free to change. Results are downloaded whole (with HTTP Range, so an
interrupted download resumes) or subset on the server to a few variables and a time window. MCP clients get a
signed link instead (valid 10 minutes), because they cannot send our token with a plain curl.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from pathlib import Path

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse

from . import oauth, ops, projects, storage
from .config import user_tmp_dir, workspace
from .context import as_user, current_user, server_mode
from .scheduler import heavy
from .version import __version__

API_VERSION = 1
MIN_CLI_VERSION = "1.0.0"

router = APIRouter(prefix="/api/v1")


def need(scope: str) -> None:
    if not current_user().has_scope(scope):
        label = {"read": "读取", "run": "提交运行", "write": "修改删除"}[scope]
        raise PermissionError(f"当前授权没有“{label}”权限。需要的话请重新运行 shoal login --scopes read,run{',write' if scope == 'write' else ''}")


def _call(target: str, args: dict | None = None) -> None:
    oauth.record_call(target, args)


# ------------------------------------------------------------------ downloads directory (CLI packages)
def downloads_dir() -> Path:
    return Path(os.environ.get("SHOAL_DOWNLOADS", workspace().parent / "downloads")).expanduser()


def cli_downloads() -> dict:
    d = downloads_dir() / "cli"
    latest = None
    f = d / "latest.json"
    if f.exists():
        try:
            latest = json.loads(f.read_text(encoding="utf-8")).get("version")
        except json.JSONDecodeError:
            latest = None
    versions = sorted([p.name for p in d.iterdir() if p.is_dir() and p.name != "latest"], reverse=True) if d.is_dir() else []
    return {"latest": latest, "versions": versions}


# ------------------------------------------------------------------ info and account
@router.get("/info")
def info() -> dict:
    return {"api": API_VERSION, "server_version": __version__, "mode": "server" if server_mode() else "desktop",
            "min_cli_version": MIN_CLI_VERSION, "latest_cli_version": cli_downloads()["latest"]}


@router.get("/me")
def me() -> dict:
    _call("GET /me")
    return ops.whoami()


# ------------------------------------------------------------------ projects and configurations
@router.get("/projects")
def list_projects() -> list:
    need("read")
    _call("GET /projects")
    return ops.list_projects()


@router.get("/projects/{pid}")
def get_project(pid: str) -> dict:
    need("read")
    _call("GET /projects/{pid}", {"pid": pid})
    return ops.get_project(pid)


@router.get("/projects/{pid}/configs")
def list_configs(pid: str) -> list:
    need("read")
    return [{"id": c["id"], "name": c["name"], "host": c["spec"]["host"], "htl": c["spec"]["htl"]["kind"],
             "description": c.get("description"), "key": c.get("key")} for c in projects.list_configs(pid)]


@router.get("/projects/{pid}/configs/{cid}")
def get_config(pid: str, cid: str) -> dict:
    need("read")
    return projects.get_config(pid, cid)


@router.post("/projects/{pid}/configs")
def create_config(pid: str, data: dict = Body(...)) -> dict:
    need("run")
    _call("POST /projects/{pid}/configs", {"pid": pid, "base": data.get("base"), "name": data.get("name")})
    return ops.create_config(pid, data.get("name", ""), base_config_id=data.get("base") or data.get("base_config_id", ""),
                             spec_patch=data.get("patch") or data.get("spec_patch") or {}, spec=data.get("spec"),
                             description=data.get("description", ""))


@router.patch("/projects/{pid}/configs/{cid}")
def update_config(pid: str, cid: str, data: dict = Body(...)) -> dict:
    need("write")
    _call("PATCH /projects/{pid}/configs/{cid}", {"pid": pid, "cid": cid})
    return ops.update_config(pid, cid, data.get("patch") or data.get("spec_patch") or {}, data.get("name"))


@router.delete("/projects/{pid}/configs/{cid}")
def delete_config(pid: str, cid: str) -> dict:
    need("write")
    _call("DELETE /projects/{pid}/configs/{cid}", {"pid": pid, "cid": cid})
    projects.get_config(pid, cid)
    projects.delete_config(pid, cid)
    return {"deleted": cid}


# ------------------------------------------------------------------ runs
@router.post("/projects/{pid}/runs")
def submit_runs(pid: str, data: dict = Body(...)) -> list:
    need("run")
    ids = data.get("config_ids") or []
    if not ids:
        raise ValueError("请给出至少一个配置（config_ids）")
    _call("POST /projects/{pid}/runs", {"pid": pid, "config_ids": ids})
    return ops.run_configs(pid, ids)


@router.get("/projects/{pid}/runs")
def list_runs(pid: str) -> list:
    need("read")
    from .runner import get_runner

    queue = get_runner().queue_info()
    out = []
    for r in projects.list_runs(pid):
        b = ops._run_brief(r)
        b.update(queue.get(r.get("job_id"), {}))
        out.append(b)
    return out


@router.get("/projects/{pid}/runs/{rid}")
def get_run(pid: str, rid: str) -> dict:
    need("read")
    st = ops.run_status(pid, [rid])
    if not st:
        raise KeyError(f"运行不存在：{rid}")
    return st[0]


@router.post("/projects/{pid}/runs/{rid}/cancel")
def cancel_run(pid: str, rid: str) -> dict:
    need("run")
    _call("POST /projects/{pid}/runs/{rid}/cancel", {"pid": pid, "rid": rid})
    return ops.cancel_runs(pid, [rid])


@router.delete("/projects/{pid}/runs/{rid}")
def delete_run(pid: str, rid: str) -> dict:
    need("write")
    _call("DELETE /projects/{pid}/runs/{rid}", {"pid": pid, "rid": rid})
    projects.get_run(pid, rid)
    return ops.delete_runs(pid, [rid])


@router.get("/projects/{pid}/runs/{rid}/log")
def run_log(pid: str, rid: str, lines: int = 40) -> dict:
    need("read")
    return ops.run_log(pid, rid, lines)


@router.post("/projects/{pid}/scan")
def scan(pid: str, data: dict = Body(...)) -> dict:
    need("run")
    _call("POST /projects/{pid}/scan", {"pid": pid, "param": data.get("param"), "values": data.get("values"), "start": data.get("start")})
    return ops.create_scan(pid, data.get("config_id", ""), data.get("param", ""), data.get("values") or [],
                           bool(data.get("start")), data.get("name", ""))


@router.get("/jobs")
def jobs() -> list:
    need("read")
    from .runner import get_runner

    return get_runner().list()


# ------------------------------------------------------------------ downloads
def _parse_time(spec: str) -> tuple[str, str] | None:
    s = (spec or "").strip()
    if not s:
        return None
    m = re.fullmatch(r"(\d{4})(?:-(\d\d)(?:-(\d\d))?)?:(\d{4})(?:-(\d\d)(?:-(\d\d))?)?", s)
    if not m:
        raise ValueError("时段的写法：2015:2017 或 2015-03-01:2015-09-30")
    import calendar

    y0, m0, d0, y1, m1, d1 = m.groups()
    start = f"{y0}-{m0 or '01'}-{d0 or '01'}"
    if d1:
        end = f"{y1}-{m1}-{d1}"
    elif m1:
        if not 1 <= int(m1) <= 12:
            raise ValueError("月份应在 01 到 12 之间")
        end = f"{y1}-{m1}-{calendar.monthrange(int(y1), int(m1))[1]:02d}"
    else:
        end = f"{y1}-12-31"
    import datetime as _dt

    try:
        if _dt.date.fromisoformat(start) > _dt.date.fromisoformat(end):
            raise ValueError("时段的开始晚于结束")
    except ValueError as e:
        raise ValueError(f"时段无效：{s}（{e}）") from None
    return start, end


def _subset_file(pid: str, rid: str, vars_: list[str], time_spec: str) -> tuple[Path, str]:
    src = projects.run_dir(pid, rid) / "result.nc"
    if not src.exists():
        raise KeyError("这个运行还没有结果文件")
    status = projects.get_run(pid, rid).get("status")
    if status in ("queued", "running"):
        # the file is still being written: a download (or a resumed one) would not be a consistent file
        raise HTTPException(409, "这个运行还没有结束，结束后再下载")
    if not vars_ and not time_spec:
        return src, f"{rid}.nc"
    window = _parse_time(time_spec)
    key = hashlib.sha256(f"{pid}/{rid}/{','.join(sorted(vars_))}/{time_spec}/{src.stat().st_mtime}".encode()).hexdigest()[:16]
    out = user_tmp_dir() / f"{rid}-{key}.nc"
    with storage.cache_key_lock(out):  # two identical requests: the second one waits and reuses the file
        if not out.exists():
            out = _make_subset(src, out, vars_, window)
    suffix = ("-" + "_".join(vars_[:4]) if vars_ else "") + (f"-{time_spec.replace(':', '-')}" if time_spec else "")
    return out, f"{rid}{suffix}.nc"


@heavy
def _make_subset(src: Path, out: Path, vars_: list[str], window) -> Path:
    import xarray as xr

    from .nclock import NC_LOCK

    with NC_LOCK:
        ds = xr.open_dataset(src, decode_times=True)
        try:
            missing = [v for v in vars_ if v not in ds.variables]
            if missing:
                raise ValueError(f"结果里没有这些变量：{', '.join(missing)}（用 shoal runs show 或 list_output_variables 查看可用变量）")
            if vars_:
                keep = set(vars_)
                for v in vars_:  # coordinates the variables use (z, zi, lat, lon …)
                    keep.update(c for c in ds[v].coords)
                ds = ds[[v for v in ds.data_vars if v in keep]]
            if window and "time" in ds.dims:
                ds = ds.sel(time=slice(*window))
            tmp = out.with_name(f".{out.stem}.{secrets.token_hex(4)}.tmp.nc")
            ds.load().to_netcdf(tmp)
        finally:
            ds.close()
    tmp.replace(out)
    return out


@router.get("/projects/{pid}/runs/{rid}/download")
def download(pid: str, rid: str, vars: str = "", time: str = ""):  # noqa: A002
    need("read")
    vs = [v for v in vars.split(",") if v.strip()]
    _call("GET /projects/{pid}/runs/{rid}/download", {"pid": pid, "rid": rid, "vars": vs, "time": time})
    f, name = _subset_file(pid, rid, vs, time)
    return FileResponse(f, filename=name, media_type="application/x-netcdf")


# signed links for MCP clients: the token is the link
def _secret() -> bytes:
    f = workspace() / "secret.key"
    if not f.exists():
        try:  # O_EXCL: two first requests at once must not each write their own key
            fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as out:
                out.write(secrets.token_bytes(32))
        except FileExistsError:
            pass
    for _ in range(50):
        key = f.read_bytes()
        if len(key) == 32:
            return key
        time.sleep(0.01)  # the other request is still writing it
    return f.read_bytes()


def _sign(payload: dict) -> str:
    body = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).rstrip(b"=").decode()
    sig = base64.urlsafe_b64encode(hmac.new(_secret(), body.encode(), hashlib.sha256).digest()[:24]).rstrip(b"=").decode()
    return f"{body}.{sig}"


def _verify(token: str, kind: str) -> dict:
    """The payload of a signed link of this kind ("dl" download, "ul" upload), or an HTTP error."""
    try:
        body, sig = token.split(".", 1)
        want = base64.urlsafe_b64encode(hmac.new(_secret(), body.encode(), hashlib.sha256).digest()[:24]).rstrip(b"=").decode()
        if not hmac.compare_digest(sig, want):
            raise ValueError
        p = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except (ValueError, json.JSONDecodeError):
        raise HTTPException(404, "链接无效") from None
    if p.get("k", "dl") != kind:  # a download link is not an upload link, and the other way round
        raise HTTPException(404, "链接无效")
    if p["e"] < time.time():
        raise HTTPException(410, "链接已过期，请重新生成")
    return p


def signed_download(pid: str, rid: str, vars_: list[str], time_spec: str, ttl: int = 600) -> dict:
    payload = {"u": current_user().id, "p": pid, "r": rid, "v": vars_, "t": time_spec, "e": int(time.time()) + ttl}
    _parse_time(time_spec)  # reject a bad window now, not when the link is opened
    return {"url": f"{oauth.base_url()}/api/v1/dl/{_sign(payload)}", "expires_in_s": ttl,
            "how": f"curl -fL -o {rid}.nc '<url>'（链接 {ttl // 60} 分钟内有效）"}


@router.get("/dl/{token}")
def signed(token: str):
    p = _verify(token, "dl")
    from .runner import _owner_for

    owner = _owner_for(p["u"])
    if owner is None:
        raise HTTPException(404, "链接无效")
    with as_user(owner):
        f, name = _subset_file(p["p"], p["r"], p.get("v") or [], p.get("t") or "")
    return FileResponse(f, filename=name, media_type="application/x-netcdf")


# signed upload links: an MCP client uploads a zipped GOTM set-up with curl (it cannot send our token)
_USED_UPLOADS: dict[str, float] = {}
_USED_LOCK = threading.Lock()


def signed_upload(name: str = "", ttl: int = 600) -> dict:
    from . import imports

    payload = {"k": "ul", "u": current_user().id, "n": secrets.token_hex(8), "f": (name or "")[:120], "e": int(time.time()) + ttl}
    return {"url": f"{oauth.base_url()}/api/v1/ul/{_sign(payload)}", "expires_in_s": ttl, "max_mb": imports.MAX_UPLOAD // 2**20,
            "how": "把包含 gotm.yaml 的目录打成 zip，然后 curl -fsS -X POST -H 'Content-Type: application/zip' "
                   "--data-binary @setup.zip '<url>'；返回的 path 填进站点 {\"kind\": \"imported\", \"path\": …}"
                   f"（链接 {ttl // 60} 分钟内有效，只能用一次）"}


@router.post("/ul/{token}")
async def signed_upload_receive(token: str, request: Request) -> dict:
    p = _verify(token, "ul")
    now = time.time()
    with _USED_LOCK:
        for k, exp in list(_USED_UPLOADS.items()):
            if exp < now:
                del _USED_UPLOADS[k]
        if p["n"] in _USED_UPLOADS:
            raise HTTPException(410, "这个上传链接已经用过了，请重新生成")
        _USED_UPLOADS[p["n"]] = p["e"]
    from . import imports
    from .auth.ratelimit import hit
    from .runner import _owner_for

    owner = _owner_for(p["u"])
    if owner is None:
        raise HTTPException(404, "链接无效")
    with as_user(owner):
        hit("upload", owner.id, 10)
        try:
            size = int(request.headers.get("content-length") or 0)
        except ValueError:
            size = 0
        storage.check_room(min(size, imports.MAX_UPLOAD), "上传")
        result = await imports.receive_zip(request, p.get("f") or "")
        storage.after_run(owner.id)
    return {**result, "site": {"kind": "imported", "path": result["path"], "name": result["name"]}}


# ------------------------------------------------------------------ install scripts (served by the server itself)
install_router = APIRouter()


@install_router.get("/install.sh")
def install_sh(request: Request) -> PlainTextResponse:
    base = oauth.base_url(request)
    return PlainTextResponse(INSTALL_SH.replace("@BASE@", base), media_type="text/x-shellscript")


@install_router.get("/install.ps1")
def install_ps1(request: Request) -> PlainTextResponse:
    base = oauth.base_url(request)
    return PlainTextResponse(INSTALL_PS1.replace("@BASE@", base), media_type="text/plain")


INSTALL_SH = r'''#!/bin/sh
# Shoal 命令行安装脚本（由 @BASE@ 提供）。用法：curl -fsSL @BASE@/install.sh | sh
set -eu
BASE="@BASE@"
case "$(uname -s)-$(uname -m)" in
  Darwin-arm64) PLAT=macos-arm64 ;;
  Darwin-x86_64) PLAT=macos-x64 ;;
  Linux-x86_64) PLAT=linux-x64 ;;
  *) echo "暂不支持这个系统：$(uname -s) $(uname -m)。有 Python 的话可以用 pipx 安装，见 $BASE 里的使用说明。"; exit 1 ;;
esac
NAME="shoal-cli-$PLAT.tar.gz"
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
echo "下载 $NAME …"
curl -fsSL "$BASE/downloads/cli/latest/$NAME" -o "$TMP/$NAME"
curl -fsSL "$BASE/downloads/cli/latest/$NAME.sha256" -o "$TMP/$NAME.sha256"
WANT=$(cut -d' ' -f1 "$TMP/$NAME.sha256")
if command -v shasum >/dev/null 2>&1; then GOT=$(shasum -a 256 "$TMP/$NAME" | cut -d' ' -f1); else GOT=$(sha256sum "$TMP/$NAME" | cut -d' ' -f1); fi
[ "$WANT" = "$GOT" ] || { echo "校验失败：文件可能不完整，请重试"; exit 1; }
DEST="$HOME/.local/share/shoal-cli"
BIN="$HOME/.local/bin"
rm -rf "$DEST.new"
mkdir -p "$DEST.new" "$BIN"
tar -xzf "$TMP/$NAME" -C "$DEST.new" --strip-components=1
rm -rf "$DEST"
mv "$DEST.new" "$DEST"
ln -sf "$DEST/shoal" "$BIN/shoal"
"$BIN/shoal" config set-server "$BASE" >/dev/null
case ":$PATH:" in
  *":$BIN:"*) ;;
  *) for RC in "$HOME/.zshrc" "$HOME/.bashrc"; do
       if [ -f "$RC" ] || [ "$RC" = "$HOME/.zshrc" -a "$(basename "${SHELL:-}")" = zsh ] || [ "$RC" = "$HOME/.bashrc" -a "$(basename "${SHELL:-}")" = bash ]; then
         grep -q '.local/bin' "$RC" 2>/dev/null || printf '\nexport PATH="$HOME/.local/bin:$PATH"\n' >> "$RC"
       fi
     done
     echo "已把 ~/.local/bin 加入 PATH（重新打开终端后生效）" ;;
esac
VER=$("$BIN/shoal" --version 2>/dev/null || echo "")
echo "✓ 已安装 $VER 到 $BIN/shoal"
echo "  请重新打开终端，然后运行：shoal login"
'''

INSTALL_PS1 = r'''# Shoal 命令行安装脚本（由 @BASE@ 提供）。用法：irm @BASE@/install.ps1 | iex
$ErrorActionPreference = "Stop"
$Base = "@BASE@"
$Name = "shoal-cli-windows-x64.zip"
$Tmp = Join-Path $env:TEMP ("shoal-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $Tmp | Out-Null
try {
  Write-Host "下载 $Name …"
  Invoke-WebRequest -UseBasicParsing "$Base/downloads/cli/latest/$Name" -OutFile "$Tmp\$Name"
  Invoke-WebRequest -UseBasicParsing "$Base/downloads/cli/latest/$Name.sha256" -OutFile "$Tmp\$Name.sha256"
  $Want = (Get-Content "$Tmp\$Name.sha256").Split(" ")[0].ToLower()
  $Got = (Get-FileHash "$Tmp\$Name" -Algorithm SHA256).Hash.ToLower()
  if ($Want -ne $Got) { throw "校验失败：文件可能不完整，请重试" }
  $Dest = Join-Path $env:LOCALAPPDATA "Programs\shoal-cli"
  if (Test-Path $Dest) { Remove-Item -Recurse -Force $Dest }
  Expand-Archive "$Tmp\$Name" -DestinationPath "$Tmp\x"
  $Inner = Get-ChildItem "$Tmp\x" | Select-Object -First 1
  Move-Item $Inner.FullName $Dest
  $UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
  if (-not ($UserPath -split ";" | Where-Object { $_ -eq $Dest })) {
    [Environment]::SetEnvironmentVariable("Path", "$UserPath;$Dest", "User")
    Write-Host "已把 $Dest 加入用户 PATH（重新打开终端后生效）"
  }
  & "$Dest\shoal.exe" config set-server $Base | Out-Null
  Write-Host "✓ 已安装 shoal 到 $Dest"
  Write-Host "  请重新打开终端，然后运行：shoal login"
} finally {
  Remove-Item -Recurse -Force $Tmp -ErrorAction SilentlyContinue
}
'''
