"""shoal — Shoal 命令行 (docs/multi-user-design.md §12.5).

Exit codes: 0 ok · 1 error · 2 usage · 3 some runs failed (wait) · 4 login needed.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
import time
import unicodedata
from pathlib import Path

import httpx

from . import __version__, config
from .client import Client, NeedLogin, ShoalError

JSON_OUT = False


# ------------------------------------------------------------------ output helpers
def _w(s: str) -> int:
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def _pad(s: str, n: int) -> str:
    return s + " " * max(0, n - _w(s))


def table(rows: list[list], header: list[str]) -> None:
    cells = [[str(c if c is not None else "—") for c in r] for r in rows]
    widths = [max([_w(h)] + [_w(r[i]) for r in cells]) for i, h in enumerate(header)]
    print("  ".join(_pad(h, widths[i]) for i, h in enumerate(header)).rstrip())
    for r in cells:
        print("  ".join(_pad(c, widths[i]) for i, c in enumerate(r)).rstrip())


def out(data, human=None) -> None:
    if JSON_OUT:
        print(json.dumps(data, ensure_ascii=False, indent=2, default=str))
    elif human:
        human(data)


def wait_text(s) -> str:
    if s is None:
        return ""
    s = float(s)
    if s < 90:
        return "约 1 分钟"
    if s < 3600:
        return f"约 {round(s / 60)} 分钟"
    return f"约 {s / 3600:.1f} 小时"


STATUS = {"queued": "排队", "running": "运行中", "done": "完成", "failed": "失败", "cancelled": "已取消", "interrupted": "中断"}


# ------------------------------------------------------------------ client and name resolution
def client(a) -> Client:
    name, prof = config.profile(a.profile)
    if a.server:
        prof = {**prof, "server": a.server}
    return Client(prof, save=lambda p: config.store_profile(name, p), reload=lambda: config.profile(name)[1])


def resolve(items: list[dict], ref: str, what: str, keys=("id",), names=("name",)) -> dict:
    """Exact id / key, then exact name, then a unique id prefix, then a unique name prefix."""
    ref_l = ref.lower()
    for k in keys:
        hit = [i for i in items if str(i.get(k) or "") == ref]
        if len(hit) == 1:
            return hit[0]
    for n in names:
        exact = [i for i in items if str(i.get(n) or "").lower() == ref_l]
        if len(exact) == 1:
            return exact[0]
    hit = [i for i in items if str(i.get("id", "")).startswith(ref)]
    if len(hit) == 1:
        return hit[0]
    pre = [i for i in items if any(str(i.get(n) or "").lower().startswith(ref_l) for n in names)]
    if len(pre) == 1:
        return pre[0]
    if not hit and not pre:
        raise ShoalError(f"找不到{what}：{ref}")
    cands = (hit or pre)[:8]
    raise ShoalError(f"“{ref}”对应多个{what}，请写得更完整：" + "、".join(f"{c.get('id')}（{c.get(names[0])}）" for c in cands))


def project(c: Client, ref: str) -> dict:
    return resolve(c.get("/projects"), ref, "项目")


def config_ref(c: Client, pid: str, ref: str) -> dict:
    return resolve(c.get(f"/projects/{pid}/configs"), ref, "配置", keys=("id", "key"))


def run_refs(c: Client, pid: str, refs: list[str]) -> list[dict]:
    runs = c.get(f"/projects/{pid}/runs")
    return [resolve(runs, r, "运行", names=("label",)) for r in refs]


# ------------------------------------------------------------------ commands: account
def cmd_login(a) -> int:
    name, prof = config.profile(a.profile)
    server = (a.url or a.server or prof.get("server") or "").rstrip("/")
    if not server:
        raise ShoalError("请给出服务器地址：shoal login https://你的服务器", exit_code=2)
    if "://" not in server:
        server = "https://" + server
    http = httpx.Client(timeout=30, follow_redirects=True)
    try:
        info = http.get(server + "/api/v1/info").json()
    except (httpx.HTTPError, ValueError):
        raise ShoalError(f"连不上 {server}：检查地址是否正确、是否需要先连学校 VPN") from None
    if info.get("mode") == "desktop":
        config.store_profile(name, {"server": server, "mode": "desktop"})
        print(f"✓ 已连接本机 Shoal 桌面版（{server}），不需要登录")
        return 0
    scopes = [s.strip() for s in (a.scopes or "read,run").split(",") if s.strip()]
    if a.token:
        tok = getpass.getpass("粘贴手动令牌（输入不显示）：").strip() if sys.stdin.isatty() else sys.stdin.readline().strip()
        prof = {"server": server, "mode": "server", "access_token": tok, "token_kind": "manual"}
    else:
        from .login import oauth_login

        t = oauth_login(server, scopes, http, browser=(lambda url: print(f"请在浏览器打开：{url}")) if a.no_browser else None)
        prof = {"server": server, "mode": "server", "access_token": t["access_token"], "refresh_token": t.get("refresh_token"),
                "expires_at": t["expires_at"], "token_kind": "oauth", "scope": t.get("scope", "")}
    c = Client(prof, save=lambda p: config.store_profile(name, p))
    me = c.get("/me")
    config.store_profile(name, c.prof)
    u = me.get("user", {})
    granted = "、".join({"read": "读取", "run": "提交运行", "write": "修改删除"}.get(s, s) for s in me.get("scopes", []))
    print(f"✓ 已登录：{u.get('display_name')}（{u.get('username')}），权限：{granted}")
    return 0


def cmd_logout(a) -> int:
    name, prof = config.profile(a.profile)
    if prof.get("refresh_token") or prof.get("access_token"):
        try:
            httpx.post(prof["server"].rstrip("/") + "/oauth/revoke", data={"token": prof.get("refresh_token") or prof.get("access_token")}, timeout=15)
        except httpx.HTTPError:
            pass
    config.store_profile(name, {"server": prof.get("server", ""), "mode": prof.get("mode", "server")})
    print("✓ 已退出登录（本机的令牌已吊销）")
    return 0


def cmd_whoami(a) -> int:
    me = client(a).get("/me")

    def show(m):
        u = m.get("user", {})
        print(f"{u.get('display_name')}（{u.get('username')}）· {'服务器' if m.get('mode') == 'server' else '本机桌面版'} · 权限 {', '.join(m.get('scopes', []))}")
    out(me, show)
    return 0


def cmd_usage(a) -> int:
    me = client(a).get("/me")

    def show(m):
        c, s = m.get("compute") or {}, m.get("storage")
        if c:
            mode = "动态分配" if c.get("mode") == "dynamic" else "手动分配"
            mine = f"你当前份额 {c.get('share') or '—'} 个" if c.get("mode") == "dynamic" else f"你最多同时 {c.get('cap') or '—'} 个"
            print(f"并行    {mode}：{mine}（全站 {c.get('global_slots')} 个，已用 {c.get('global_running')} 个）")
            print(f"运行    你有 {c.get('running', 0)} 个在跑，{c.get('queued', 0)} 个排队")
        if s:
            warn = "  ⚠ 配额已用完" if s["level"] == "full" else "  ⚠ 快用完了" if s["level"] == "warn" else ""
            print(f"磁盘    {s['used_gb']:.1f} / {s['quota_gb']:g} GB（{round(s['fraction'] * 100)}%）{warn}")
            if s.get("trash_gb", 0) > 0.05:
                print(f"        其中回收站 {s['trash_gb']:.1f} GB（网页“设置 → 回收站”可以清空）")
    out(me, show)
    return 0


def cmd_config(a) -> int:
    name, prof = config.profile(a.profile)
    if a.config_cmd == "set-server":
        url = a.value.rstrip("/")
        if prof.get("server") and prof["server"].rstrip("/") != url:
            prof = {}
        config.store_profile(name, {**prof, "server": url, "mode": prof.get("mode", "server")})
        print(f"默认服务器：{url}")
    else:
        safe = {k: ("（已保存）" if "token" in k and v else v) for k, v in prof.items()}
        print(json.dumps({"profile": name, "file": str(config.config_file()), **safe}, ensure_ascii=False, indent=2))
    return 0


# ------------------------------------------------------------------ commands: projects and configs
def cmd_projects(a) -> int:
    c = client(a)
    if a.projects_cmd == "show":
        p = project(c, a.project)
        d = c.get(f"/projects/{p['id']}")

        def show(d):
            pr = d["project"]
            print(f"{pr['name']}（{pr['id']}）")
            si = pr.get("site_info") or pr.get("site") or {}
            print(f"站点  {si.get('name', '—')} · 状态 {pr.get('site_status')}")
            sim = pr.get("simulation") or {}
            print(f"模拟  {sim.get('nlev')} 层 · 预热 {sim.get('spinup_years', 0)} 年 · 分析 {sim.get('years', '—')} 年")
            print("\n配置：")
            table([[x["id"], x["name"], x["host"], x["htl"]] for x in d["configs"]], ["ID", "名称", "宿主", "高营养级"])
            if d.get("runs"):
                print("\n最近的运行：")
                table([[x["id"], x["label"], STATUS.get(x["status"], x["status"])] for x in d["runs"][:10]], ["运行", "标签", "状态"])
        out(d, show)
    else:
        ps = c.get("/projects")
        out(ps, lambda ps: table([[p["id"], p["name"], {"ready": "已就绪", "building": "构建中", "missing": "未构建", "error": "出错"}.get(p.get("site_status"), p.get("site_status")), p.get("n_runs")] for p in ps], ["ID", "名称", "站点", "运行"]))
    return 0


def cmd_configs(a) -> int:
    c = client(a)
    p = project(c, a.project)
    if a.configs_cmd == "show":
        cfg = config_ref(c, p["id"], a.config)
        print(json.dumps(c.get(f"/projects/{p['id']}/configs/{cfg['id']}"), ensure_ascii=False, indent=2))
    elif a.configs_cmd == "create":
        body = json.loads(Path(a.from_file).read_text(encoding="utf-8"))
        base = config_ref(c, p["id"], body["base"])
        r = c.post(f"/projects/{p['id']}/configs", {"base": base["id"], "name": body.get("name") or f"{base['name']}（修改）",
                                                     "patch": body.get("patch") or {}, "description": body.get("description", "")})
        out(r, lambda r: print(f"✓ 已创建配置 {r['config_id']}「{r['name']}」"))
    else:
        cs = c.get(f"/projects/{p['id']}/configs")
        out(cs, lambda cs: table([[x["id"], x["name"], x["host"], x["htl"]] for x in cs], ["ID", "名称", "宿主", "高营养级"]))
    return 0


def cmd_scan(a) -> int:
    c = client(a)
    p = project(c, a.project)
    cfg = config_ref(c, p["id"], a.config)
    values = [float(v) for v in a.values.split(",") if v.strip()]
    r = c.post(f"/projects/{p['id']}/scan", {"config_id": cfg["id"], "param": a.param, "values": values, "start": a.start, "name": a.name or ""})

    def show(r):
        print(f"✓ 已创建实验「{r['name']}」，{len(r['configs'])} 个配置" + (f"，提交 {len(r.get('runs', []))} 个运行" if r.get("runs") else ""))
        for x in r.get("runs", []):
            print(f"  {x['run_id']}  {x['label']}")
    out(r, show)
    return 0


# ------------------------------------------------------------------ commands: runs
def cmd_runs(a) -> int:
    c = client(a)
    p = project(c, a.project)
    pid = p["id"]
    sub = a.runs_cmd
    if sub == "submit":
        ids = [config_ref(c, pid, x)["id"] for x in a.config]
        runs = c.post(f"/projects/{pid}/runs", {"config_ids": ids})
        st = {r["id"]: r for r in c.get(f"/projects/{pid}/runs")}

        def show(runs):
            print(f"已提交 {len(runs)} 个运行：")
            for r in runs:
                s = st.get(r["run_id"], {})
                extra = f"排队第 {s['queue_position']} 位，预计 {wait_text(s.get('eta_finish_s'))}后完成" if s.get("queue_position") else STATUS.get(s.get("status", ""), "")
                print(f"  {r['run_id']}  {_pad(r['label'], 26)} {extra}")
        out(runs, show)
        return 0
    if sub == "status":
        runs = run_refs(c, pid, a.run) if a.run else c.get(f"/projects/{pid}/runs")[:30]
        if a.run:
            runs = [c.get(f"/projects/{pid}/runs/{r['id']}") for r in runs]

        def show(runs):
            rows = []
            for r in runs:
                if r["status"] == "running":
                    info = f"{round((r.get('progress') or 0) * 100)}%"
                elif r["status"] == "queued" and r.get("queue_position"):
                    info = f"第 {r['queue_position']} 位，{wait_text(r.get('eta_start_s'))}后开始"
                elif r["status"] == "failed":
                    info = (r.get("error") or "").splitlines()[0][:60] if r.get("error") else ""
                else:
                    info = f"{r['elapsed_s']:.0f} 秒" if r.get("elapsed_s") else ""
                rows.append([r["id"], r.get("label"), STATUS.get(r["status"], r["status"]), info])
            table(rows, ["运行", "标签", "状态", "进度 / 说明"])
        out(runs, show)
        return 0
    if sub == "wait":
        return _wait(c, pid, a)
    if sub == "cancel":
        ids = [r["id"] for r in run_refs(c, pid, a.run)]
        done = [c.post(f"/projects/{pid}/runs/{i}/cancel")["cancelled"] for i in ids]
        out(done, lambda d: print(f"✓ 已取消 {sum(len(x) for x in d)} 个运行"))
        return 0
    if sub == "delete":
        ids = [r["id"] for r in run_refs(c, pid, a.run)]
        for i in ids:
            c.delete(f"/projects/{pid}/runs/{i}")
        print(f"✓ 已删除 {len(ids)} 个运行（在回收站里，可以恢复）")
        return 0
    if sub == "logs":
        r = run_refs(c, pid, [a.run_one])[0]
        log = c.get(f"/projects/{pid}/runs/{r['id']}/log", params={"lines": a.tail})
        out(log, lambda l: print(l.get("log") or l.get("note", "")))
        return 0
    if sub == "download":
        r = run_refs(c, pid, [a.run_one])[0]
        dest_dir = Path(a.output).expanduser()
        dest_dir.mkdir(parents=True, exist_ok=True)
        suffix = ("-" + "_".join(a.vars.split(",")[:4]) if a.vars else "") + (f"-{a.time.replace(':', '-')}" if a.time else "")
        dest = dest_dir / f"{r['id']}{suffix}.nc"
        params = {k: v for k, v in (("vars", a.vars), ("time", a.time)) if v}
        if params:
            print("服务器正在裁剪结果文件……", file=sys.stderr)
        last = [0.0]

        def prog(done, total):
            if time.time() - last[0] > 0.3 and sys.stderr.isatty():
                last[0] = time.time()
                pct = f"{done / total * 100:5.1f}%" if total else ""
                print(f"\r下载中 {done / 2**20:8.1f} MB {pct}", end="", file=sys.stderr)
        c.download(f"/projects/{pid}/runs/{r['id']}/download", dest, params or None, prog)
        if sys.stderr.isatty():
            print("\r" + " " * 40 + "\r", end="", file=sys.stderr)
        out({"file": str(dest), "bytes": dest.stat().st_size}, lambda d: print(f"✓ {d['file']}（{d['bytes'] / 2**20:.1f} MB）"))
        return 0
    raise ShoalError("未知子命令", exit_code=2)


def _wait(c: Client, pid: str, a) -> int:
    if a.run:
        ids = [r["id"] for r in run_refs(c, pid, a.run)]
    else:
        ids = [r["id"] for r in c.get(f"/projects/{pid}/runs") if r["status"] in ("queued", "running")]
        if not ids:
            print("这个项目现在没有排队或运行中的运行")
            return 0
    t0 = time.time()
    tty = sys.stderr.isatty()
    while True:
        st = [x for x in c.get(f"/projects/{pid}/runs") if x["id"] in ids]
        done = [x for x in st if x["status"] not in ("queued", "running")]
        running = [x for x in st if x["status"] == "running"]
        queued = [x for x in st if x["status"] == "queued"]
        n = len(st) or 1
        bar = "█" * round(10 * len(done) / n) + "░" * (10 - round(10 * len(done) / n))
        eta = max([x.get("eta_finish_s") or 0 for x in queued] or [0])
        line = f"[{bar}] {len(done)}/{len(st)} 完成，{len(running)} 个运行中，{len(queued)} 个排队" + (f"（预计 {wait_text(eta)}）" if eta else "")
        if tty and not JSON_OUT:
            print("\r" + line + "   ", end="", file=sys.stderr, flush=True)
        if not running and not queued:
            break
        if a.timeout and time.time() - t0 > a.timeout:
            if tty:
                print(file=sys.stderr)
            raise ShoalError(f"等待超过 {a.timeout} 秒，运行仍未全部结束", exit_code=1)
        time.sleep(5)
    if tty and not JSON_OUT:
        print(file=sys.stderr)
    failed = [x for x in st if x["status"] != "done"]
    mins = (time.time() - t0) / 60

    def show(_):
        if failed:
            print(f"✗ {len(st) - len(failed)} 个完成，{len(failed)} 个没有成功：")
            for x in failed:
                print(f"  {x['id']}  {x.get('label')}  {STATUS.get(x['status'], x['status'])}  {(x.get('error') or '').splitlines()[0][:80] if x.get('error') else ''}")
            print("  查看原因：shoal runs logs <项目> <运行>")
        else:
            print(f"✓ {len(st)} 个运行全部完成（用时 {mins:.0f} 分钟）")
    out(st, show)
    return 3 if failed else 0


# ------------------------------------------------------------------ commands: MCP and self management
def cmd_mcp(a) -> int:
    _, prof = config.profile(a.profile)
    server = (a.server or prof.get("server") or "https://你的服务器").rstrip("/")
    url = server + "/api/v1/mcp"
    print(f"""把 Shoal 接到本地 AI 工具（远程 MCP，地址 {url}）：

Claude Code
  claude mcp add --transport http shoal {url}
  然后在 Claude Code 里输入 /mcp，选 shoal → Authenticate，在浏览器里授权

Codex
  codex mcp add shoal --url {url}
  codex mcp login shoal --scopes shoal:read,shoal:run,shoal:write

Claude Desktop / claude.ai
  设置 → 连接器 → 添加自定义连接器，填上面的地址，按提示授权

授权可以随时在 Shoal 网页“账号 → 命令行与 AI 工具”里吊销。""")
    return 0


def cmd_self_update(a) -> int:
    from .selfupdate import self_update

    return self_update(a)


def cmd_self_uninstall(a) -> int:
    from .selfupdate import self_uninstall

    return self_uninstall(a)


def _maybe_hint_update(a) -> None:
    """At most once a day: tell the user (on stderr) when the server offers a newer CLI. Never fails."""
    try:
        data = config.load()
        last = float(data.get("last_update_check", 0))
        if time.time() - last < 86400:
            return
        data["last_update_check"] = time.time()
        config.save(data)
        _, prof = config.profile(a.profile)
        if not prof.get("server"):
            return
        info = httpx.get(prof["server"].rstrip("/") + "/api/v1/info", timeout=5).json()
        latest = info.get("latest_cli_version")
        if latest and _ver(latest) > _ver(__version__):
            print(f"提示：有新版命令行 {latest}（当前 {__version__}），运行 shoal self-update 升级", file=sys.stderr)
        if info.get("min_cli_version") and _ver(info["min_cli_version"]) > _ver(__version__):
            print(f"提示：服务器要求命令行至少 {info['min_cli_version']}，请运行 shoal self-update", file=sys.stderr)
    except Exception:  # noqa: BLE001
        pass


def _ver(s: str) -> tuple:
    return tuple(int(x) for x in str(s).split(".")[:3] if x.isdigit())


# ------------------------------------------------------------------ argument parser
def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="shoal", description="Shoal 命令行：在自己的电脑上提交、查看、等待和下载模型运行。")
    ap.add_argument("--version", action="version", version=f"shoal {__version__}")
    ap.add_argument("--profile", help="使用哪个配置（例如 local 连本机桌面版）")
    ap.add_argument("--server", help="这一次使用的服务器地址")
    ap.add_argument("--json", action="store_true", help="输出 JSON（方便脚本处理）")
    sub = ap.add_subparsers(dest="cmd", metavar="命令")

    p = sub.add_parser("login", help="登录（浏览器授权）")
    p.add_argument("url", nargs="?", help="服务器地址；用安装脚本装的可以省略")
    p.add_argument("--scopes", default="read,run", help="申请的权限：read,run,write（默认 read,run）")
    p.add_argument("--token", action="store_true", help="改为粘贴网页里生成的手动令牌")
    p.add_argument("--no-browser", action="store_true", help="不自动打开浏览器，只打印授权地址")
    p.set_defaults(fn=cmd_login)
    sub.add_parser("logout", help="退出登录并吊销本机令牌").set_defaults(fn=cmd_logout)
    sub.add_parser("whoami", help="当前身份").set_defaults(fn=cmd_whoami)
    sub.add_parser("usage", help="并行份额、排队情况和磁盘配额").set_defaults(fn=cmd_usage)

    p = sub.add_parser("config", help="查看或修改本机配置")
    cs = p.add_subparsers(dest="config_cmd")
    q = cs.add_parser("set-server", help="设置默认服务器地址")
    q.add_argument("value")
    cs.add_parser("show", help="显示当前配置")
    p.set_defaults(fn=cmd_config)

    p = sub.add_parser("projects", help="项目")
    ps = p.add_subparsers(dest="projects_cmd")
    ps.add_parser("list", help="列出项目")
    q = ps.add_parser("show", help="项目详情")
    q.add_argument("project")
    p.set_defaults(fn=cmd_projects)

    p = sub.add_parser("configs", help="生态配置")
    cs = p.add_subparsers(dest="configs_cmd")
    q = cs.add_parser("list", help="列出配置")
    q.add_argument("project")
    q = cs.add_parser("show", help="显示配置的完整 spec")
    q.add_argument("project")
    q.add_argument("config")
    q = cs.add_parser("create", help="基于已有配置另存为新配置")
    q.add_argument("project")
    q.add_argument("--from-file", required=True, help='JSON：{"base": "配置", "name": "新名称", "patch": {...}}')
    p.set_defaults(fn=cmd_configs)

    p = sub.add_parser("scan", help="参数扫描：每个取值生成一个配置")
    p.add_argument("project")
    p.add_argument("--config", required=True, help="基准配置（ID、key 或名称）")
    p.add_argument("--param", required=True, help="参数路径，如 htl.e2e.params.F1.m、ltl.zoo_mortality_factor")
    p.add_argument("--values", required=True, help="取值，用逗号分隔")
    p.add_argument("--name", help="实验名称")
    p.add_argument("--start", action="store_true", help="立即提交运行")
    p.set_defaults(fn=cmd_scan)

    p = sub.add_parser("runs", help="运行")
    rs = p.add_subparsers(dest="runs_cmd")
    q = rs.add_parser("submit", help="提交运行")
    q.add_argument("project")
    q.add_argument("--config", action="append", required=True, help="配置（可以写多次）")
    q = rs.add_parser("status", help="运行状态、进度和排队位置")
    q.add_argument("project")
    q.add_argument("run", nargs="*")
    q = rs.add_parser("wait", help="等待运行结束（有失败时退出码为 3）")
    q.add_argument("project")
    q.add_argument("run", nargs="*")
    q.add_argument("--active", action="store_true", help="等待项目里所有排队和运行中的运行（不写运行时的默认行为）")
    q.add_argument("--timeout", type=float, default=0, help="最多等多少秒（0 = 一直等）")
    q = rs.add_parser("cancel", help="取消运行")
    q.add_argument("project")
    q.add_argument("run", nargs="+")
    q = rs.add_parser("delete", help="删除运行（进回收站；需要 write 权限）")
    q.add_argument("project")
    q.add_argument("run", nargs="+")
    q = rs.add_parser("logs", help="查看 gotm.log 末尾")
    q.add_argument("project")
    q.add_argument("run_one", metavar="run")
    q.add_argument("--tail", type=int, default=40)
    q = rs.add_parser("download", help="下载 result.nc（可只取部分变量和时段，支持断点续传）")
    q.add_argument("project")
    q.add_argument("run_one", metavar="run")
    q.add_argument("-o", "--output", default=".", help="保存到哪个目录")
    q.add_argument("--vars", help="只要这些变量，逗号分隔")
    q.add_argument("--time", help="时段，如 2015:2017 或 2015-03-01:2015-09-30")
    p.set_defaults(fn=cmd_runs)

    sub.add_parser("mcp", help="怎样把 Shoal 接到 Claude Code / Codex 等 AI 工具").set_defaults(fn=cmd_mcp)
    sub.add_parser("self-update", help="升级命令行").set_defaults(fn=cmd_self_update)
    sub.add_parser("self-uninstall", help="卸载命令行").set_defaults(fn=cmd_self_uninstall)
    return ap


def _hoist(argv: list[str]) -> list[str]:
    """Global options are accepted anywhere (shoal runs status P --json): move them in front of the command."""
    front, rest, i = [], [], 0
    while i < len(argv):
        t = argv[i]
        if t == "--json":
            front.append(t)
        elif t in ("--server", "--profile") and i + 1 < len(argv):
            front += [t, argv[i + 1]]
            i += 1
        elif t.startswith(("--server=", "--profile=")):
            front.append(t)
        else:
            rest.append(t)
        i += 1
    return front + rest


def main(argv: list[str] | None = None) -> None:
    global JSON_OUT
    ap = parser()
    a = ap.parse_args(_hoist(list(sys.argv[1:] if argv is None else argv)))
    JSON_OUT = bool(a.json)
    if not getattr(a, "fn", None):
        ap.print_help()
        sys.exit(0 if not (argv if argv is not None else sys.argv[1:]) else 2)
    for name, attr in (("projects", "projects_cmd"), ("configs", "configs_cmd"), ("runs", "runs_cmd"), ("config", "config_cmd")):
        if a.cmd == name and not getattr(a, attr, None):
            if name in ("projects", "config"):
                setattr(a, attr, "list" if name == "projects" else "show")
            else:
                ap.parse_args([name, "--help"])
    try:
        code = a.fn(a)
    except NeedLogin as e:
        print(f"✗ {e}", file=sys.stderr)
        code = e.exit_code
    except ShoalError as e:
        print(f"✗ {e}", file=sys.stderr)
        code = e.exit_code
    except httpx.HTTPError as e:
        print(f"✗ 网络错误：{e}（检查网络，或是否需要先连学校 VPN）", file=sys.stderr)
        code = 1
    except KeyboardInterrupt:
        print("\n已中断", file=sys.stderr)
        code = 130
    if a.cmd not in ("self-update", "self-uninstall", "login") and not os.environ.get("SHOAL_NO_UPDATE_CHECK"):
        _maybe_hint_update(a)
    sys.exit(code or 0)
