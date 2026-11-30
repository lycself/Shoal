"""Tool registry shared by the in-app AI assistant and the remote MCP endpoint (multi-user design §12.1).

A tool is a name, a JSON Schema for its arguments, the access level it needs (read / run / write) and an
implementation that runs as the current user. Browser sessions (the assistant) may use every tool marked for
the assistant; CLI / MCP tokens only the tools their scopes allow. Results are compact summaries meant for a
language model: no full time series, at most a few thousand tokens.
"""
from __future__ import annotations

import copy
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

from . import db, events, projects, results
from .config import REPO, load_settings
from .context import current_user, server_mode
from .ecosystem import builder
from .ecosystem.hosts import HOSTS, host_summary

PRIMER_DIR = REPO / "frontend" / "src" / "primer" / "content"


@dataclass
class Tool:
    name: str
    description: str
    scope: str  # "read" | "run" | "write"
    fn: Callable[..., Any]
    properties: dict = field(default_factory=dict)
    required: tuple[str, ...] = ()
    assistant: bool = True  # offered to the in-app assistant
    mcp: bool = True        # offered over MCP

    def schema(self) -> dict:
        return {"type": "object", "properties": self.properties, "required": list(self.required)}


REGISTRY: dict[str, Tool] = {}

S = {"type": "string"}
PID = {"type": "string", "description": "项目 ID（list_projects 返回的 id）"}
RID_LIST = {"type": "array", "items": {"type": "string"}, "description": "运行 ID 列表"}


def tool(name: str, description: str, scope: str = "read", properties: dict | None = None,
         required: tuple[str, ...] = (), assistant: bool = True, mcp: bool = True):
    def deco(fn):
        REGISTRY[name] = Tool(name, description, scope, fn, properties or {}, required, assistant, mcp)
        return fn
    return deco


class ToolDenied(PermissionError):
    pass


def allowed(t: Tool) -> bool:
    return current_user().has_scope(t.scope)


def call(name: str, args: dict | None, *, source: str = "assistant", conv: str | None = None) -> Any:
    t = REGISTRY.get(name)
    if t is None or (source == "assistant" and not t.assistant) or (source == "mcp" and not t.mcp):
        raise ValueError(f"未知工具 {name}")
    if not allowed(t):
        raise ToolDenied(f"当前授权没有“{ {'read': '读取', 'run': '提交运行', 'write': '修改删除'}[t.scope] }”权限，不能调用 {name}")
    args = dict(args or {})
    unknown = set(args) - set(t.properties)
    for k in unknown:
        args.pop(k)
    missing = [k for k in t.required if k not in args]
    if missing:
        raise ValueError(f"缺少参数：{', '.join(missing)}")
    if name == "propose_config_change":
        args["_source"] = source
        args["_conv"] = conv
    return t.fn(**args)


def openai_tools() -> list[dict]:
    """Function-calling definitions for the in-app assistant."""
    return [{"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.schema()}}
            for t in REGISTRY.values() if t.assistant]


def mcp_tools() -> list[dict]:
    """MCP tool list for the current token: only the tools its scopes allow."""
    return [{"name": t.name, "description": t.description, "inputSchema": t.schema()}
            for t in REGISTRY.values() if t.mcp and allowed(t)]


# ------------------------------------------------------------------ helpers
def _deep_merge(a: dict, b: dict) -> dict:
    out = copy.deepcopy(a)
    for k, v in b.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _run_brief(r: dict) -> dict:
    return {"id": r["id"], "label": r.get("label"), "status": r.get("status"), "config_id": r.get("config_id"),
            "progress": round(r.get("progress") or 0, 3), "elapsed_s": r.get("elapsed"), "error": r.get("error"),
            "analysis_start": (r.get("timing") or {}).get("analysis_start")}


def parse_param(path: str) -> dict:
    """'htl.e2e.params.F1.m' → the parameter descriptor projects.create_scan expects."""
    p = (path or "").strip()
    m = re.fullmatch(r"htl\.e2e\.params\.([A-Za-z0-9_]+)\.([A-Za-z0-9_]+)", p)
    if m:
        return {"kind": "e2e", "group": m.group(1), "key": m.group(2), "label": f"{m.group(1)}.{m.group(2)}"}
    m = re.fullmatch(r"htl\.mizer\.params\.([A-Za-z0-9_]+)", p)
    if m:
        return {"kind": "mizer", "key": m.group(1), "label": m.group(1)}
    m = re.fullmatch(r"ltl\.([A-Za-z0-9_]+)", p)
    if m:
        return {"kind": "ltl", "key": m.group(1), "label": m.group(1)}
    m = re.fullmatch(r"(?:fabm|override)[.:](.+)", p)
    if m:
        return {"kind": "override", "path": m.group(1), "label": m.group(1).rsplit("/", 1)[-1]}
    raise ValueError("参数路径的写法：htl.e2e.params.<功能群>.<参数>、htl.mizer.params.<参数>、ltl.<参数> 或 fabm:<FABM yaml 路径>")


# ------------------------------------------------------------------ read tools
@tool("whoami", "当前账号：身份、并行上限、排队情况与磁盘配额")
def whoami() -> dict:
    u = current_user()
    out: dict = {"user": {"username": u.username, "display_name": u.display_name, "role": u.role},
                 "mode": "server" if server_mode() else "desktop",
                 "scopes": sorted(u.scopes) if u.scopes is not None else ["read", "run", "write"]}
    try:
        from .runner import get_runner

        out["compute"] = get_runner().user_status(u.id)
    except AttributeError:
        pass
    if server_mode():
        from . import storage

        out["storage"] = storage.usage_summary(u.id)
    return out


@tool("list_projects", "列出所有项目")
def list_projects() -> list:
    return [{"id": p["id"], "name": p["name"], "designs": p.get("designs") or p.get("template"),
             "site_status": p.get("site_status"), "n_runs": p.get("n_runs")} for p in projects.list_projects()]


@tool("get_project", "项目详情：站点、模拟设置、生态配置列表、实验与运行", properties={"project_id": PID}, required=("project_id",))
def get_project(project_id: str) -> dict:
    pid = project_id
    p = projects.get_project(pid)
    return {"project": {k: p.get(k) for k in ("id", "name", "description", "paper", "site", "site_status", "simulation", "site_info")},
            "configs": [{"id": c["id"], "name": c["name"], "host": c["spec"]["host"], "htl": c["spec"]["htl"]["kind"],
                         "description": c.get("description")} for c in projects.list_configs(pid)],
            "experiments": [{"id": e["id"], "name": e["name"], "items": e["items"]} for e in projects.list_experiments(pid)],
            "runs": [{"id": r["id"], "label": r["label"], "status": r["status"]} for r in projects.list_runs(pid)[:30]]}


@tool("get_config", "读取一个生态配置的完整 spec（宿主、高营养级模块、参数覆盖）",
      properties={"project_id": PID, "config_id": S}, required=("project_id", "config_id"))
def get_config(project_id: str, config_id: str) -> dict:
    return projects.get_config(project_id, config_id)


@tool("host_info", "低营养级宿主及高营养级模块的默认参数（文献表格值）",
      properties={"host": {"type": "string", "enum": list(HOSTS)}}, required=("host",))
def host_info(host: str) -> dict:
    if host not in HOSTS:
        raise ValueError(f"未知宿主 {host}")
    return {"host": host_summary(HOSTS[host]), "htl_defaults": builder.htl_parameter_table(host)}


@tool("list_runs", "项目的运行记录（状态、配置、耗时）", properties={"project_id": PID}, required=("project_id",))
def list_runs(project_id: str) -> list:
    return [_run_brief(r) for r in projects.list_runs(project_id)[:40]]


@tool("run_status", "若干运行的状态、进度、排队位置与预计剩余时间",
      properties={"project_id": PID, "run_ids": RID_LIST}, required=("project_id",))
def run_status(project_id: str, run_ids: list[str] | None = None) -> list:
    from .runner import get_runner

    runs = projects.list_runs(project_id)
    if run_ids:
        want = set(run_ids)
        runs = [r for r in runs if r["id"] in want]
    out = []
    queue = get_runner().queue_info() if hasattr(get_runner(), "queue_info") else {}
    for r in runs[:60]:
        b = _run_brief(r)
        q = queue.get(r.get("job_id"))
        if q:
            b.update(q)
        out.append(b)
    return out


@tool("run_log", "运行日志 gotm.log 的末尾若干行（排查失败原因）",
      properties={"project_id": PID, "run_id": S, "lines": {"type": "integer", "default": 40}}, required=("project_id", "run_id"))
def run_log(project_id: str, run_id: str, lines: int = 40) -> dict:
    f = projects.run_dir(project_id, run_id) / "gotm.log"
    if not f.exists():
        return {"log": "", "note": "还没有日志"}
    text = f.read_text(errors="replace").splitlines()
    n = max(1, min(int(lines), 200))
    return {"log": "\n".join(text[-n:]), "total_lines": len(text)}


@tool("list_output_variables", "运行输出中可用的变量（按类别）",
      properties={"project_id": PID, "run_id": S}, required=("project_id", "run_id"))
def list_output_variables(project_id: str, run_id: str) -> dict:
    v = results.list_variables(projects.run_dir(project_id, run_id))
    return {g["label"]: [x["name"] for x in g["vars"]][:60] for g in v["groups"]}


@tool("variable_stats", "某变量的年循环统计（深度积分/表层/底层/平均），用于描述季节变化",
      properties={"project_id": PID, "run_id": S, "var": S, "mode": {"type": "string", "enum": ["integral", "surface", "bottom", "mean"]}},
      required=("project_id", "run_id", "var"))
def variable_stats(project_id: str, run_id: str, var: str, mode: str = "integral") -> dict:
    pid = project_id
    run = projects.get_run(pid, run_id)
    start = (run.get("timing") or {}).get("analysis_start")
    ac = results.annual_cycle([(run["label"], projects.run_dir(pid, run_id))], var, mode, start)
    s = ac["series"][0]
    if s.get("missing"):
        return {"error": "变量不存在"}
    vals = [v for v in s["mean"] if v is not None]
    imax = s["mean"].index(max(vals))
    imin = s["mean"].index(min(vals))
    edges = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334, 365]
    monthly = []
    for i in range(12):
        xs = [x for d, x in zip(s["doy"], s["mean"]) if edges[i] < d <= edges[i + 1] and x is not None]
        monthly.append(round(sum(xs) / len(xs), 4) if xs else None)
    return {"units": ac["units"], "annual_mean": sum(vals) / len(vals), "max": max(vals), "max_doy": s["doy"][imax],
            "min": min(vals), "min_doy": s["doy"][imin], "monthly_means": monthly}


@tool("compare_runs", "比较若干运行在分析时段内的年均指标（浮游植物/动物、鱼类、底栖、NPP、CO2 通量等）及相对第一个运行的变化",
      properties={"project_id": PID, "run_ids": RID_LIST}, required=("project_id", "run_ids"))
def compare_runs(project_id: str, run_ids: list[str]) -> dict:
    pid = project_id
    runs = [(projects.get_run(pid, r)["label"], projects.run_dir(pid, r), projects.get_run(pid, r)) for r in run_ids]
    return results.compare(runs)


@tool("primer_search", "在“入门教程”章节中检索相关段落", properties={"query": S}, required=("query",))
def primer_search(query: str, k: int = 5) -> list[dict]:
    terms = [t for t in re.split(r"[\s,，。、]+", query.lower()) if t]
    hits = []
    for f in sorted(PRIMER_DIR.glob("*.md")):
        text = f.read_text(encoding="utf-8")
        for para in re.split(r"\n\s*\n", text):
            low = para.lower()
            score = sum(low.count(t) for t in terms)
            for t in terms:  # Chinese: character bigram overlap
                if re.search(r"[一-鿿]", t):
                    score += sum(1 for i in range(len(t) - 1) if t[i:i + 2] in para)
            if score:
                hits.append((score, f.stem, para.strip()[:900]))
    hits.sort(reverse=True)
    return [{"chapter": c, "text": t} for _, c, t in hits[:k]]


# ------------------------------------------------------------------ run tools
@tool("propose_config_change", "提出对生态配置的修改（深度合并到 spec），可另存为新配置。用户在网页上批准后才生效。",
      scope="run", properties={
          "project_id": PID, "config_id": S,
          "spec_patch": {"type": "object", "description": "例如 {\"htl\": {\"e2e\": {\"params\": {\"F1\": {\"m\": 0.002}}}}} 或 {\"ltl\": {\"zoo_mortality_factor\": 1.2}}"},
          "new_name": {"type": "string", "description": "若给出则另存为新配置"},
          "reason": S}, required=("project_id", "config_id", "spec_patch", "reason"))
def propose_config_change(project_id: str, config_id: str, spec_patch: dict, reason: str = "", new_name: str | None = None,
                          _source: str = "assistant", _conv: str | None = None) -> dict:
    cfg = projects.get_config(project_id, config_id)
    new_spec = builder.normalize_spec(_deep_merge(cfg["spec"], spec_patch))
    builder.build_fabm_yaml(new_spec)  # validate
    prop = {"id": uuid.uuid4().hex[:8], "project_id": project_id, "config_id": config_id, "config_name": cfg["name"],
            "new_name": new_name, "spec_patch": spec_patch, "spec": new_spec, "reason": reason, "status": "pending",
            "source": _source}
    save_proposal(prop)
    auto = _source == "assistant" and load_settings()["assistant"].get("auto_apply")
    if auto:
        prop = apply_proposal(prop["id"])
    events.emit("proposal", {"conv": _conv, "proposal": prop})
    if _conv:
        events.emit("assistant", {"conv": _conv, "type": "proposal", "proposal": prop})
    return {"proposal_id": prop["id"], "status": prop["status"], "note": "已应用" if auto else "已提交给用户，在网页上批准后生效"}


@tool("create_config", "新建生态配置：基于已有配置（base_config_id）加 spec_patch 另存，或直接给完整 spec（不修改原配置）",
      scope="run", assistant=False, properties={
          "project_id": PID, "name": S, "base_config_id": S, "spec_patch": {"type": "object"},
          "spec": {"type": "object", "description": "完整 spec（get_config 返回的格式）；给了就不需要 base_config_id"}, "description": S},
      required=("project_id", "name"))
def create_config(project_id: str, name: str, base_config_id: str = "", spec_patch: dict | None = None,
                  spec: dict | None = None, description: str = "") -> dict:
    if spec is None:
        if not base_config_id:
            raise ValueError("请给出 base_config_id，或完整 spec")
        base = projects.get_config(project_id, base_config_id)
        spec, origin = base["spec"], f"命令行 / AI 工具（基于 {base['name']}）"
        description = description or f"基于 {base['name']}"
    else:
        origin = "命令行 / AI 工具"
    spec = builder.normalize_spec(_deep_merge(spec, spec_patch or {}))
    c = projects.save_config(project_id, {"name": name, "description": description, "spec": spec, "origin": origin})
    events.emit("configs", {"project": project_id})
    return {"config_id": c["id"], "name": c["name"]}


@tool("run_configs", "用项目的站点与模拟设置运行若干配置（每个配置一次 GOTM 运行）；simulation 可临时覆盖模拟设置", scope="run",
      properties={"project_id": PID, "config_ids": {"type": "array", "items": S},
                  "simulation": {"type": "object", "description": "只对这次运行生效的模拟设置，如 {\"spinup_years\": 10}"}},
      required=("project_id", "config_ids"))
def run_configs(project_id: str, config_ids: list[str], simulation: dict | None = None) -> list:
    from .runner import get_runner

    runs = get_runner().start_runs(project_id, [{"config_id": c} for c in config_ids], None, simulation)
    return [{"run_id": r["id"], "label": r["label"], "status": r["status"]} for r in runs]


@tool("create_scan", "参数扫描：参数每个取值生成一个配置并组成一个实验，可选择立即运行", scope="run", assistant=False, properties={
    "project_id": PID, "config_id": S,
    "param": {"type": "string", "description": "参数路径，如 htl.e2e.params.F1.m、ltl.zoo_mortality_factor、fabm:instances/N1/parameters/x"},
    "values": {"type": "array", "items": {"type": "number"}}, "start": {"type": "boolean", "default": False}, "name": S},
    required=("project_id", "config_id", "param", "values"))
def create_scan(project_id: str, config_id: str, param: str, values: list[float], start: bool = False, name: str = "") -> dict:
    from .runner import get_runner

    exp = projects.create_scan(project_id, {"config_id": config_id, "param": parse_param(param), "values": values, "name": name})
    out = {"experiment_id": exp["id"], "name": exp["name"], "configs": [i["config_id"] for i in exp["items"]]}
    if start:
        runs = get_runner().start_runs(project_id, exp["items"], exp["id"])
        out["runs"] = [{"run_id": r["id"], "label": r["label"]} for r in runs]
    events.emit("configs", {"project": project_id})
    return out


@tool("cancel_runs", "取消排队中或运行中的运行", scope="run", assistant=False,
      properties={"project_id": PID, "run_ids": RID_LIST}, required=("project_id", "run_ids"))
def cancel_runs(project_id: str, run_ids: list[str]) -> dict:
    from .runner import get_runner

    done = []
    for rid in run_ids:
        r = projects.get_run(project_id, rid)
        jid = r.get("job_id")
        if jid and r.get("status") in ("queued", "running"):
            try:
                get_runner().cancel(jid)
                done.append(rid)
            except KeyError:
                pass
    return {"cancelled": done}


# each waiting call holds one of the web server's worker threads: only a few may wait at once
_WAITERS = threading.BoundedSemaphore(8)


@tool("wait_runs", "等待运行结束，最多等 max_seconds 秒（上限 300）；到时间就返回当前进度和预计剩余时间，可再次调用接着等",
      scope="read", assistant=False,
      properties={"project_id": PID, "run_ids": RID_LIST, "max_seconds": {"type": "integer", "default": 60}},
      required=("project_id", "run_ids"))
def wait_runs(project_id: str, run_ids: list[str], max_seconds: int = 60) -> dict:
    limit = max(1, min(int(max_seconds), 300))
    t0 = time.time()
    if not _WAITERS.acquire(blocking=False):
        return {"finished": False, "waited_s": 0, "runs": run_status(project_id, run_ids),
                "note": "服务器上同时等待的请求太多，这次没有等待；请过一会儿再调用"}
    try:
        while True:
            st = run_status(project_id, run_ids)
            pending = [r for r in st if r["status"] in ("queued", "running")]
            if not pending or time.time() - t0 >= limit:
                return {"finished": not pending, "waited_s": round(time.time() - t0), "runs": st}
            time.sleep(min(5.0, max(0.5, limit - (time.time() - t0))))
    finally:
        _WAITERS.release()


@tool("download_run", "生成运行结果 result.nc 的下载链接（10 分钟内有效），可只取部分变量和时段；用 curl 等工具下载到本地",
      scope="read", assistant=False, properties={
          "project_id": PID, "run_id": S, "vars": {"type": "array", "items": S, "description": "只要这些变量（留空 = 全部）"},
          "time": {"type": "string", "description": "时段，如 2015:2017 或 2015-03-01:2015-09-30"}}, required=("project_id", "run_id"))
def download_run(project_id: str, run_id: str, vars: list[str] | None = None, time: str | None = None) -> dict:  # noqa: A002
    from . import api_v1

    projects.get_run(project_id, run_id)
    return api_v1.signed_download(project_id, run_id, vars or [], time or "")


# ------------------------------------------------------------------ write tools
@tool("update_config", "直接修改已有配置（深度合并 spec_patch）", scope="write", assistant=False, properties={
    "project_id": PID, "config_id": S, "spec_patch": {"type": "object"}, "name": S}, required=("project_id", "config_id", "spec_patch"))
def update_config(project_id: str, config_id: str, spec_patch: dict, name: str | None = None) -> dict:
    cfg = projects.get_config(project_id, config_id)
    spec = builder.normalize_spec(_deep_merge(cfg["spec"], spec_patch))
    data = {**cfg, "spec": spec}
    if name:
        data["name"] = name
    c = projects.save_config(project_id, data)
    events.emit("configs", {"project": project_id})
    return {"config_id": c["id"], "name": c["name"]}


@tool("delete_runs", "删除运行（移到回收站，可恢复）", scope="write", assistant=False,
      properties={"project_id": PID, "run_ids": RID_LIST}, required=("project_id", "run_ids"))
def delete_runs(project_id: str, run_ids: list[str]) -> dict:
    from .runner import get_runner

    for rid in run_ids:
        projects.run_dir(project_id, rid)
        get_runner().cancel_for(project_id, rid)
        projects.delete_run(project_id, rid, to_trash=True)
    events.emit("runs", {"project": project_id})
    return {"deleted": run_ids, "note": "已移到回收站"}


@tool("delete_project", "删除项目（移到回收站，可恢复）", scope="write", assistant=False, properties={"project_id": PID}, required=("project_id",))
def delete_project(project_id: str) -> dict:
    from .runner import get_runner

    projects.project_dir(project_id)
    get_runner().cancel_for(project_id)
    projects.delete_project(project_id)
    return {"deleted": project_id, "note": "已移到回收站"}


# ------------------------------------------------------------------ proposals (per user, persisted)
def _prop_row(r: dict) -> dict:
    return {"id": r["id"], "project_id": r["project"], "config_id": r["config_id"], "config_name": r["config_name"],
            "new_name": r["new_name"], "spec_patch": db.loads(r["spec_patch"], {}), "spec": db.loads(r["spec"], {}),
            "reason": r["reason"], "source": r["source"], "status": r["status"], "saved_config_id": r["saved_config_id"],
            "created_at": r["created_at"]}


def save_proposal(p: dict) -> None:
    db.run("INSERT INTO proposals(id, user_id, project, config_id, config_name, new_name, spec_patch, spec, reason, source, status, created_at) "
           "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
           (p["id"], current_user().id, p["project_id"], p["config_id"], p["config_name"], p.get("new_name"),
            db.dumps(p.get("spec_patch")), db.dumps(p["spec"]), p.get("reason", ""), p.get("source", "assistant"),
            p.get("status", "pending"), db.now()))


def list_proposals(status: str | None = "pending") -> list[dict]:
    sql = "SELECT * FROM proposals WHERE user_id = ?"
    args: list = [current_user().id]
    if status:
        sql += " AND status = ?"
        args.append(status)
    return [_prop_row(r) for r in db.rows(sql + " ORDER BY created_at DESC LIMIT 100", tuple(args))]


def get_proposal(pid: str) -> dict:
    r = db.row("SELECT * FROM proposals WHERE id = ? AND user_id = ?", (pid, current_user().id))
    if not r:
        raise KeyError("提案不存在或已过期")
    return _prop_row(r)


def apply_proposal(prop_id: str, reject: bool = False) -> dict:
    prop = get_proposal(prop_id)
    if prop["status"] != "pending":
        return prop
    if reject:
        db.run("UPDATE proposals SET status = 'rejected' WHERE id = ?", (prop_id,))
        return get_proposal(prop_id)
    pid = prop["project_id"]
    cfg = projects.get_config(pid, prop["config_id"])
    if prop.get("new_name"):
        saved = projects.save_config(pid, {"name": prop["new_name"], "description": prop.get("reason", ""), "spec": prop["spec"],
                                           "origin": f"{'AI 工具' if prop['source'] == 'mcp' else 'AI 助手'}提案（基于 {cfg['name']}）"})
    else:
        saved = projects.save_config(pid, {**cfg, "spec": prop["spec"]})
    db.run("UPDATE proposals SET status = 'applied', saved_config_id = ? WHERE id = ?", (saved["id"], prop_id))
    events.emit("configs", {"project": pid})
    return get_proposal(prop_id)


# every other operation of the web app (registered on import)
from . import ops_web  # noqa: E402,F401
