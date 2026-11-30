"""MCP tools for everything else a signed-in user can do in the web app (multi-user design §12.3).

An MCP authorization may do what its owner can do after signing in, except managing the account itself:
password, e-mail, sign-in sessions, access tokens and authorizations, and the AI assistant's key and address.
Those stay in the browser. Each tool calls the same function as the web route it mirrors (shoal.server), so
quota checks, the heavy-work limiter and the trash behave exactly as they do in the browser.

Access levels: read = look at things; run = make new things that use compute or disk (projects, site
builds, runs, scans, shelf studies, uploads); write = change or delete what already exists.
"""
from __future__ import annotations

import math
from typing import Any

from . import events, projects
from .ecosystem import builder
from .ops import PID, RID_LIST, S, _deep_merge, _run_brief, apply_proposal, list_proposals, parse_param, tool

RID = {"type": "string", "description": "运行 ID"}
CID = {"type": "string", "description": "生态配置 ID"}
EID = {"type": "string", "description": "实验 ID"}
SID = {"type": "string", "description": "陆架研究 ID"}
DATE = {"type": "string", "description": "日期 YYYY-MM-DD（留空 = 运行的分析时段）"}
MODE = {"type": "string", "enum": ["integral", "surface", "bottom", "mean"], "description": "深度积分 / 表层 / 底层 / 垂向平均"}
MAXP = {"type": "integer", "default": 120, "description": "每条序列最多返回的点数（等间隔抽稀；需要完整数据用 download_run）"}
SIM = {"type": "object", "description": "模拟设置，如 {\"mode\": \"repeat\", \"repeat_year\": 2014, \"years\": 1, \"spinup_years\": 4, "
                                        "\"dt\": 1800, \"nlev\": 83} 或 {\"mode\": \"period\", \"period\": [1981, 2017], \"spinup_years\": 5}"}
SITE = {"type": "object", "description": "站点：{\"kind\": \"generated\", \"name\": \"…\", \"lat\": 56, \"lon\": 3, \"depth\": 73, "
                                         "\"forcing_years\": [2014, 2014]}（ERA5 + WOA 自动下载）；或 list_templates 里的 site_presets 之一；"
                                         "或上传的 GOTM 设置 {\"kind\": \"imported\", \"path\": \"<create_upload_link 上传后返回的 path>\", \"name\": \"…\"}"}
PARAM = {"type": "string", "description": "参数路径，如 htl.e2e.params.F1.m、ltl.zoo_mortality_factor、fabm:instances/N1/parameters/x"}


def _web():
    from . import server  # imported lazily: shoal.server imports this module's registry through shoal.mcp

    return server


def _analysis_window(pid: str, rid: str, start: str | None) -> str | None:
    if start:
        return start
    return (projects.get_run(pid, rid).get("timing") or {}).get("analysis_start")


# ------------------------------------------------------------------ compact results for a language model
def _round(x: float) -> float | None:
    if x is None or (isinstance(x, float) and not math.isfinite(x)):
        return None
    if x == 0:
        return 0.0
    return float(f"{x:.4g}")


def _thin_idx(n: int, m: int) -> list[int]:
    """Indices that thin a list of length n to at most m points; the same n always gives the same indices,
    so parallel lists (dates and values) stay aligned."""
    if n <= m:
        return list(range(n))
    step = (n - 1) / (m - 1)
    return sorted({round(i * step) for i in range(m)})


class _Compactor:
    def __init__(self, max_points: int) -> None:
        self.m = max(10, min(int(max_points or 120), 2000))
        self.thinned = False

    def __call__(self, obj: Any) -> Any:
        if isinstance(obj, float):
            return _round(obj)
        if isinstance(obj, dict):
            return {k: self(v) for k, v in obj.items()}
        if isinstance(obj, (list, tuple)):
            items = list(obj)
            if len(items) > self.m and all(not isinstance(v, dict) for v in items):
                items = [items[i] for i in _thin_idx(len(items), self.m)]
                self.thinned = True
            return [self(v) for v in items]
        return obj


def _compact(obj: Any, max_points: int = 120) -> Any:
    c = _Compactor(max_points)
    out = c(obj)
    if c.thinned:
        return {"data": out, "note": f"长序列已等间隔抽稀到不超过 {c.m} 个点；需要完整数据用 download_run 下载 result.nc"}
    return out


# ------------------------------------------------------------------ reference (read)
@tool("list_templates", "新建项目可用的模板：实验设计（designs）、项目模板、低营养级宿主、站点预设和模拟设置预设",
      assistant=False)
def list_templates() -> dict:
    t = _web().templates()
    return {"designs": [{k: d.get(k) for k in ("id", "label", "question", "description", "hosts", "runs", "runs_per_host")} for d in t["designs"]],
            "templates": t["templates"], "hosts": t["hosts"], "site_presets": t["site_presets"], "sim_presets": t["sim_presets"]}


@tool("system_info", "模型内核（GOTM/FABM 版本）与本账号可用的计算能力", assistant=False)
def system_info() -> dict:
    return _web().kernel()


@tool("point_depth", "某经纬度的水深（ETOPO）以及是否陆地，用于选站点", assistant=False,
      properties={"lat": {"type": "number"}, "lon": {"type": "number"}}, required=("lat", "lon"))
def point_depth(lat: float, lon: float) -> dict:
    return _web().point_info(float(lat), float(lon))


@tool("preview_fabm_yaml", "生成某个生态配置（或给定 spec）对应的 fabm.yaml 文本，用于检查模型结构", assistant=False,
      properties={"project_id": PID, "config_id": CID, "spec": {"type": "object", "description": "直接给 spec 时不需要项目和配置"}})
def preview_fabm_yaml(project_id: str = "", config_id: str = "", spec: dict | None = None) -> dict:
    if spec is None:
        if not (project_id and config_id):
            raise ValueError("请给出 project_id + config_id，或直接给 spec")
        spec = projects.get_config(project_id, config_id)["spec"]
    text = _web().fabm_yaml(builder.normalize_spec(spec)).body.decode()
    return {"fabm_yaml": text}


@tool("foodweb_graph", "生态配置的食物网结构（节点与摄食关系）", assistant=False,
      properties={"project_id": PID, "config_id": CID, "spec": {"type": "object"}})
def foodweb_graph(project_id: str = "", config_id: str = "", spec: dict | None = None) -> dict:
    if spec is None:
        if not (project_id and config_id):
            raise ValueError("请给出 project_id + config_id，或直接给 spec")
        spec = projects.get_config(project_id, config_id)["spec"]
    return _web().foodweb_graph(builder.normalize_spec(spec))


# ------------------------------------------------------------------ projects and sites
@tool("create_project", "新建项目：选实验设计和宿主（或项目模板）、站点与模拟设置；默认立即构建站点（下载强迫数据）",
      scope="run", assistant=False, properties={
          "name": S, "description": S,
          "template": {"type": "string", "description": "项目模板 ID（list_templates.templates），与 designs/hosts 二选一"},
          "designs": {"type": "array", "items": S, "description": "实验设计 ID 列表，如 [\"baseline\", \"topdown\"]"},
          "hosts": {"type": "array", "items": {"type": "string", "enum": ["ersem", "ecosmo", "ergom"]}},
          "site": SITE, "simulation": SIM,
          "offline": {"type": "boolean", "description": "用自带强迫数据的离线算例站点"},
          "build_site": {"type": "boolean", "default": True}}, required=("name",))
def create_project(name: str, description: str = "", template: str = "", designs: list[str] | None = None,
                   hosts: list[str] | None = None, site: dict | None = None, simulation: dict | None = None,
                   offline: bool = False, build_site: bool = True) -> dict:
    p = _web().create_project({"name": name, "description": description, "template": template, "designs": designs,
                               "hosts": hosts, "site": site, "simulation": simulation, "offline": offline,
                               "build_site": build_site})
    events.emit("projects", {})
    return {"project_id": p["id"], "name": p["name"], "site_status": p.get("site_status"),
            "configs": [{"id": c["id"], "name": c["name"]} for c in projects.list_configs(p["id"])],
            "experiments": [{"id": e["id"], "name": e["name"]} for e in projects.list_experiments(p["id"])]}


@tool("update_project", "修改项目的名称、说明、笔记、模拟设置（合并）或站点。换站点会清掉已下载的强迫数据，默认随即重新构建。",
      scope="write", assistant=False, properties={
          "project_id": PID, "name": S, "description": S, "notes": S, "simulation": SIM, "site": SITE,
          "build_site": {"type": "boolean", "default": True, "description": "换了站点时是否立即重新构建"}}, required=("project_id",))
def update_project(project_id: str, name: str | None = None, description: str | None = None, notes: str | None = None,
                   simulation: dict | None = None, site: dict | None = None, build_site: bool = True) -> dict:
    patch = {k: v for k, v in {"name": name, "description": description, "notes": notes, "simulation": simulation,
                               "site": site}.items() if v is not None}
    if not patch:
        raise ValueError("没有要修改的内容")
    p = _web().patch_project(project_id, patch)
    if site is not None and build_site:
        _web().build_site(project_id)
        p = projects.get_project(project_id)
    events.emit("projects", {})
    return {k: p.get(k) for k in ("id", "name", "description", "notes", "site", "site_status", "simulation")}


@tool("build_site", "（重新）构建项目站点：下载 ERA5 气象与 WOA 剖面、生成 GOTM 强迫；在后台进行，用 list_jobs 或 get_project 查看进度",
      scope="run", assistant=False, properties={"project_id": PID}, required=("project_id",))
def build_site(project_id: str) -> dict:
    return _web().build_site(project_id)


@tool("site_forcing", "站点强迫数据概览：逐日气象（风、气温、短波辐射等）和 WOA 月平均温盐营养盐剖面", assistant=False,
      properties={"project_id": PID, "max_points": MAXP}, required=("project_id",))
def site_forcing(project_id: str, max_points: int = 120) -> Any:
    return _compact(_web().site_forcing(project_id), max_points)


@tool("create_upload_link", "生成上传链接（10 分钟内有效，只能用一次）：把本地 GOTM 设置目录打成 zip 上传到本账号；"
      "上传返回的 path 用于 update_project / create_project 的站点 {\"kind\": \"imported\", \"path\": …}",
      scope="run", assistant=False, properties={"name": {"type": "string", "description": "压缩包文件名（可选）"}})
def create_upload_link(name: str = "") -> dict:
    from . import api_v1

    return api_v1.signed_upload(name)


# ------------------------------------------------------------------ configurations
@tool("replace_config", "用完整 spec 替换已有配置（不是合并；只想改几个参数用 update_config）", scope="write", assistant=False,
      properties={"project_id": PID, "config_id": CID, "spec": {"type": "object"}, "name": S, "description": S},
      required=("project_id", "config_id", "spec"))
def replace_config(project_id: str, config_id: str, spec: dict, name: str | None = None, description: str | None = None) -> dict:
    cfg = projects.get_config(project_id, config_id)
    data = {**cfg, "spec": builder.normalize_spec(spec)}
    if name:
        data["name"] = name
    if description is not None:
        data["description"] = description
    c = projects.save_config(project_id, data)
    events.emit("configs", {"project": project_id})
    return {"config_id": c["id"], "name": c["name"]}


@tool("delete_config", "删除生态配置（已有的运行不受影响）", scope="write", assistant=False,
      properties={"project_id": PID, "config_id": CID}, required=("project_id", "config_id"))
def delete_config(project_id: str, config_id: str) -> dict:
    projects.get_config(project_id, config_id)
    _web().delete_config(project_id, config_id)
    events.emit("configs", {"project": project_id})
    return {"deleted": config_id}


# ------------------------------------------------------------------ experiments
@tool("save_experiment", "新建或修改实验（一组要互相比较的配置）。不给 experiment_id = 新建；给了 = 修改（需要修改删除权限）",
      scope="run", assistant=False, properties={
          "project_id": PID, "experiment_id": EID, "name": S, "description": S,
          "items": {"type": "array", "items": {"type": "object", "properties": {"config_id": S, "label": S}, "required": ["config_id"]},
                    "description": "参加比较的配置，每个一次运行"},
          "baseline": {"type": "string", "description": "作为对照的配置 ID（默认第一个）"}}, required=("project_id",))
def save_experiment(project_id: str, experiment_id: str = "", name: str | None = None, description: str | None = None,
                    items: list[dict] | None = None, baseline: str | None = None) -> dict:
    from .context import current_user

    have = {e["id"]: e for e in projects.list_experiments(project_id)}
    if experiment_id:
        if experiment_id not in have:
            raise KeyError(f"实验不存在：{experiment_id}")
        if not current_user().has_scope("write"):
            raise PermissionError("修改已有实验需要“修改删除”权限")
    elif not items or not name:
        raise ValueError("新建实验需要 name 和 items")
    cfgs = {c["id"] for c in projects.list_configs(project_id)}
    for i in items or []:
        if i.get("config_id") not in cfgs:
            raise KeyError(f"配置不存在：{i.get('config_id')}")
    data: dict = {"id": experiment_id} if experiment_id else {}
    for k, v in (("name", name), ("description", description), ("items", items), ("baseline", baseline)):
        if v is not None:
            data[k] = v
    if not experiment_id:
        data.setdefault("baseline", items[0]["config_id"])
        data.setdefault("description", "")
    e = _web().save_experiment(project_id, data)
    events.emit("configs", {"project": project_id})
    return {"experiment_id": e["id"], "name": e.get("name"), "items": e.get("items"), "baseline": e.get("baseline")}


@tool("delete_experiment", "删除实验（只删分组，配置和运行都保留）", scope="write", assistant=False,
      properties={"project_id": PID, "experiment_id": EID}, required=("project_id", "experiment_id"))
def delete_experiment(project_id: str, experiment_id: str) -> dict:
    _web().delete_experiment(project_id, experiment_id)
    events.emit("configs", {"project": project_id})
    return {"deleted": experiment_id}


@tool("run_experiment", "运行一个实验里的全部（或部分）配置；可临时覆盖模拟设置", scope="run", assistant=False,
      properties={"project_id": PID, "experiment_id": EID, "only": {"type": "array", "items": S, "description": "只运行这些配置 ID"},
                  "simulation": SIM}, required=("project_id", "experiment_id"))
def run_experiment(project_id: str, experiment_id: str, only: list[str] | None = None, simulation: dict | None = None) -> list:
    runs = _web().run_experiment(project_id, experiment_id, {"only": only, "simulation": simulation})
    return [{"run_id": r["id"], "label": r["label"], "status": r["status"]} for r in runs]


@tool("add_designs", "把内置实验设计（如 topdown、benthos、threshold）加入已有项目，可立即运行", scope="run", assistant=False,
      properties={"project_id": PID, "designs": {"type": "array", "items": S}, "hosts": {"type": "array", "items": S},
                  "start": {"type": "boolean", "default": False}}, required=("project_id", "designs"))
def add_designs(project_id: str, designs: list[str], hosts: list[str] | None = None, start: bool = False) -> list:
    exps = _web().add_designs(project_id, {"designs": designs, "hosts": hosts, "start": start})
    events.emit("configs", {"project": project_id})
    return [{"experiment_id": e["id"], "name": e["name"], "configs": [i["config_id"] for i in e["items"]]} for e in exps]


@tool("create_scan2d", "二维参数扫描（相图）：两个参数的取值两两组合，每格一个配置，组成一个实验，可立即运行", scope="run", assistant=False,
      properties={"project_id": PID, "config_id": CID, "x_param": PARAM, "x_values": {"type": "array", "items": {"type": "number"}},
                  "y_param": PARAM, "y_values": {"type": "array", "items": {"type": "number"}}, "name": S,
                  "start": {"type": "boolean", "default": False}},
      required=("project_id", "config_id", "x_param", "x_values", "y_param", "y_values"))
def create_scan2d(project_id: str, config_id: str, x_param: str, x_values: list[float], y_param: str, y_values: list[float],
                  name: str = "", start: bool = False) -> dict:
    exp = _web().create_scan2d(project_id, {"config_id": config_id, "name": name, "start": start,
                                            "x": {"param": parse_param(x_param), "values": x_values},
                                            "y": {"param": parse_param(y_param), "values": y_values}})
    events.emit("configs", {"project": project_id})
    return {"experiment_id": exp["id"], "name": exp["name"], "n_configs": len(exp["items"]), "started": start}


# ------------------------------------------------------------------ runs
@tool("get_run", "一个运行的完整记录：配置 spec、模拟设置、时间安排、状态、耗时、错误", assistant=False,
      properties={"project_id": PID, "run_id": RID}, required=("project_id", "run_id"))
def get_run(project_id: str, run_id: str) -> dict:
    return projects.get_run(project_id, run_id)


@tool("update_run", "给运行改标签、加星标或写笔记", scope="write", assistant=False,
      properties={"project_id": PID, "run_id": RID, "label": S, "starred": {"type": "boolean"}, "notes": S},
      required=("project_id", "run_id"))
def update_run(project_id: str, run_id: str, label: str | None = None, starred: bool | None = None, notes: str | None = None) -> dict:
    data = {k: v for k, v in {"label": label, "starred": starred, "notes": notes}.items() if v is not None}
    r = _web().patch_run(project_id, run_id, data)
    events.emit("runs", {"project": project_id})
    return _run_brief(r) | {"starred": r.get("starred"), "notes": r.get("notes")}


@tool("run_file", "读取运行目录里的 gotm.yaml、fabm.yaml 或 gotm.log（按行分页：start_line 起最多 max_lines 行）", assistant=False,
      properties={"project_id": PID, "run_id": RID, "name": {"type": "string", "enum": ["gotm.yaml", "fabm.yaml", "gotm.log"]},
                  "start_line": {"type": "integer", "default": 1}, "max_lines": {"type": "integer", "default": 300, "description": "最多 1000"}},
      required=("project_id", "run_id", "name"))
def run_file(project_id: str, run_id: str, name: str, start_line: int = 1, max_lines: int = 300) -> dict:
    if name not in ("gotm.yaml", "fabm.yaml", "gotm.log"):
        raise ValueError("只能读 gotm.yaml、fabm.yaml 或 gotm.log；result.nc 用 download_run")
    lines = _web().run_file(project_id, run_id, name).body.decode(errors="replace").splitlines()
    i0 = max(1, int(start_line)) - 1
    n = max(1, min(int(max_lines), 1000))
    chunk, size = [], 0
    for line in lines[i0:i0 + n]:  # a page also stops at about 12k characters (long YAML lines)
        if chunk and size + len(line) > 12000:
            break
        chunk.append(line)
        size += len(line) + 1
    out = {"name": name, "total_lines": len(lines), "start_line": i0 + 1, "end_line": i0 + len(chunk), "text": "\n".join(chunk)}
    if i0 + len(chunk) < len(lines):
        out["next_start_line"] = i0 + len(chunk) + 1
    return out


# ------------------------------------------------------------------ results (the charts of the results pages)
@tool("result_summary", "一个运行的结果总表：各类群年均生物量、通量等（分析时段）", assistant=False,
      properties={"project_id": PID, "run_id": RID}, required=("project_id", "run_id"))
def result_summary(project_id: str, run_id: str) -> Any:
    return _compact(_web().run_summary(project_id, run_id))


@tool("result_timeseries", "若干运行某变量的时间序列（深度积分/表层/底层/平均）", assistant=False,
      properties={"project_id": PID, "run_ids": RID_LIST, "var": S, "mode": MODE, "start": DATE, "end": DATE, "max_points": MAXP},
      required=("project_id", "run_ids", "var"))
def result_timeseries(project_id: str, run_ids: list[str], var: str, mode: str = "integral", start: str | None = None,
                      end: str | None = None, max_points: int = 120) -> Any:
    start = _analysis_window(project_id, run_ids[0], start) if run_ids else start
    return _compact(_web().res_timeseries(project_id, {"run_ids": run_ids, "var": var, "mode": mode, "start": start, "end": end}), max_points)


@tool("result_annual_cycle", "若干运行某变量的平均年循环（按年内日期，含年际范围）", assistant=False,
      properties={"project_id": PID, "run_ids": RID_LIST, "var": S, "mode": MODE, "start": DATE, "end": DATE, "max_points": MAXP},
      required=("project_id", "run_ids", "var"))
def result_annual_cycle(project_id: str, run_ids: list[str], var: str, mode: str = "integral", start: str | None = None,
                        end: str | None = None, max_points: int = 120) -> Any:
    start = _analysis_window(project_id, run_ids[0], start) if run_ids else start
    return _compact(_web().res_annual(project_id, {"run_ids": run_ids, "var": var, "mode": mode, "start": start, "end": end}), max_points)


@tool("result_profiles", "若干运行某变量的月平均垂向剖面", assistant=False,
      properties={"project_id": PID, "run_ids": RID_LIST, "var": S, "months": {"type": "array", "items": {"type": "integer"}, "description": "月份 1–12"},
                  "start": DATE, "end": DATE, "max_points": MAXP}, required=("project_id", "run_ids", "var"))
def result_profiles(project_id: str, run_ids: list[str], var: str, months: list[int] | None = None, start: str | None = None,
                    end: str | None = None, max_points: int = 120) -> Any:
    start = _analysis_window(project_id, run_ids[0], start) if run_ids else start
    return _compact(_web().res_profiles(project_id, {"run_ids": run_ids, "var": var, "months": months, "start": start, "end": end}), max_points)


@tool("result_hovmoller", "某变量的时间–深度分布（Hovmöller 图的数据，已抽稀）", assistant=False,
      properties={"project_id": PID, "run_id": RID, "var": S, "start": DATE, "end": DATE, "max_points": {**MAXP, "default": 30, "description": "时间和深度方向各最多返回的点数（二维数据，默认 30×30）"}},
      required=("project_id", "run_id", "var"))
def result_hovmoller(project_id: str, run_id: str, var: str, start: str | None = None, end: str | None = None,
                     max_points: int = 30) -> Any:
    return _compact(_web().run_hovmoller(project_id, run_id, var, start, end), max_points)


@tool("result_difference", "两个运行某变量的差（b − a）随时间和深度的分布及统计", assistant=False,
      properties={"project_id": PID, "run_a": RID, "run_b": RID, "var": S, "start": DATE, "end": DATE, "max_points": {**MAXP, "default": 30, "description": "时间和深度方向各最多返回的点数（二维数据，默认 30×30）"}},
      required=("project_id", "run_a", "run_b", "var"))
def result_difference(project_id: str, run_a: str, run_b: str, var: str, start: str | None = None, end: str | None = None,
                      max_points: int = 30) -> Any:
    return _compact(_web().res_difference(project_id, {"a": run_a, "b": run_b, "var": var, "start": start, "end": end}), max_points)


@tool("result_size_spectrum", "鱼类粒径谱（MIZER）或功能群生物量分布", assistant=False,
      properties={"project_id": PID, "run_id": RID, "start": DATE, "end": DATE, "max_points": MAXP}, required=("project_id", "run_id"))
def result_size_spectrum(project_id: str, run_id: str, start: str | None = None, end: str | None = None, max_points: int = 120) -> Any:
    return _compact(_web().run_spectrum(project_id, run_id, start, end), max_points)


@tool("result_foodweb", "运行的食物网结构及各节点年均生物量、各摄食通量", assistant=False,
      properties={"project_id": PID, "run_id": RID}, required=("project_id", "run_id"))
def result_foodweb(project_id: str, run_id: str) -> Any:
    return _compact(_web().run_foodweb(project_id, run_id))


@tool("run_validation", "模型月气候态与 WOA23 观测的对比（温度、盐度、营养盐、溶解氧；偏差和相关）", assistant=False,
      properties={"project_id": PID, "run_id": RID, "max_points": MAXP}, required=("project_id", "run_id"))
def run_validation(project_id: str, run_id: str, max_points: int = 120) -> Any:
    return _compact(_web().run_validation(project_id, run_id), max_points)


@tool("run_spinup", "逐年年均值与年际漂移，判断是否已达到稳态（spin-up 是否足够）", assistant=False,
      properties={"project_id": PID, "run_id": RID, "max_points": MAXP}, required=("project_id", "run_id"))
def run_spinup(project_id: str, run_id: str, max_points: int = 120) -> Any:
    return _compact(_web().run_spinup(project_id, run_id), max_points)


# ------------------------------------------------------------------ jobs
@tool("list_jobs", "本账号正在排队或运行的后台任务（GOTM 运行、站点构建、陆架研究）", assistant=False)
def list_jobs() -> list:
    return _web().list_jobs()


@tool("cancel_job", "取消一个后台任务（list_jobs 里的 id），如站点构建或陆架研究", scope="run", assistant=False,
      properties={"job_id": S}, required=("job_id",))
def cancel_job(job_id: str) -> dict:
    return _web().cancel_job(job_id)


# ------------------------------------------------------------------ 3D shelf studies
@tool("shelf_region_boxes", "陆架研究可用的预设海区范围（经纬度框）", assistant=False)
def shelf_region_boxes() -> list:
    return _web().shelf_region_boxes()


@tool("shelf_plan", "规划陆架研究：按范围和分辨率布置水柱网格，并在本机实测一年水柱的耗时，估算总计算时间和磁盘", scope="run",
      assistant=False, properties={
          "project_id": PID, "box": {"type": "array", "items": {"type": "number"}, "description": "[lat0, lat1, lon0, lon1]"},
          "res": {"type": "number", "description": "网格分辨率（度）"}, "min_depth": {"type": "number"}, "max_depth": {"type": "number"},
          "config_ids": {"type": "array", "items": S}, "years": {"type": "integer"}, "nlev": {"type": "integer"},
          "dt": {"type": "number"}, "tide_scale": {"type": "number"}}, required=("project_id", "box", "res"))
def shelf_plan(project_id: str, box: list[float], res: float, **kw) -> dict:
    out = _web().shelf_plan(project_id, {"box": box, "res": res, **{k: v for k, v in kw.items() if v is not None}})
    g = out["grid"]
    return {"n_columns": len(g.get("points", [])), "grid": {k: v for k, v in g.items() if k != "points"}, "estimate": out["estimate"]}


@tool("create_shelf_study", "新建陆架研究（多个水柱组成的区域模拟），建好后用 start_shelf_study 开始计算", scope="run", assistant=False,
      properties={"project_id": PID, "name": S, "box": {"type": "array", "items": {"type": "number"}, "description": "[lat0, lat1, lon0, lon1]"},
                  "res": {"type": "number"}, "min_depth": {"type": "number"}, "max_depth": {"type": "number"},
                  "forcing_year": {"type": "integer"}, "years": {"type": "integer"}, "nlev": {"type": "integer"},
                  "dt": {"type": "number"}, "tide_scale": {"type": "number"}, "config_ids": {"type": "array", "items": S}},
      required=("project_id", "box", "res", "config_ids"))
def create_shelf_study(project_id: str, box: list[float], res: float, config_ids: list[str], **kw) -> dict:
    st = _web().shelf_create(project_id, {"box": box, "res": res, "config_ids": config_ids, **{k: v for k, v in kw.items() if v is not None}})
    return {"study_id": st["id"], "name": st["name"], "n_columns": len(st.get("points", [])), "estimate": st.get("estimate")}


@tool("list_shelf_studies", "项目的陆架研究列表（状态、进度）", assistant=False, properties={"project_id": PID}, required=("project_id",))
def list_shelf_studies(project_id: str) -> list:
    return [{k: v for k, v in s.items() if k != "points"} for s in _web().shelf_list(project_id)]


@tool("get_shelf_study", "一个陆架研究的设置、状态和估算", assistant=False,
      properties={"project_id": PID, "study_id": SID}, required=("project_id", "study_id"))
def get_shelf_study(project_id: str, study_id: str) -> dict:
    st = _web().shelf_get(project_id, study_id)
    return {**{k: v for k, v in st.items() if k != "points"}, "n_columns": len(st.get("points", []))}


@tool("start_shelf_study", "开始（或继续）陆架研究的计算；可只算部分配置", scope="run", assistant=False,
      properties={"project_id": PID, "study_id": SID, "only": {"type": "array", "items": S}}, required=("project_id", "study_id"))
def start_shelf_study(project_id: str, study_id: str, only: list[str] | None = None) -> dict:
    return _web().shelf_start(project_id, study_id, {"only": only})


@tool("shelf_results", "陆架研究的结果：每个配置各指标在所有水柱上的统计（最小/平均/最大），以及分页的逐水柱年均值", assistant=False,
      properties={"project_id": PID, "study_id": SID, "metrics": {"type": "array", "items": S, "description": "只要这些指标（留空 = 全部）"},
                  "offset": {"type": "integer", "default": 0}, "limit": {"type": "integer", "default": 30, "description": "每页水柱数，最多 200"},
                  "include_monthly": {"type": "boolean", "default": False, "description": "附带各水柱的月平均序列"}},
      required=("project_id", "study_id"))
def shelf_results(project_id: str, study_id: str, metrics: list[str] | None = None, offset: int = 0, limit: int = 30,
                  include_monthly: bool = False) -> Any:
    r = _web().shelf_results(project_id, study_id)
    i0, n = max(0, int(offset)), max(1, min(int(limit), 200))
    out = []
    for res in r["results"]:
        pts = res.get("points", [])
        keys = [k for k in res.get("meta", {}) if not metrics or k in metrics]
        stats = {}
        for k in keys:
            vals = [p["metrics"][k] for p in pts if isinstance((p.get("metrics") or {}).get(k), (int, float))]
            if vals:
                stats[k] = {"min": min(vals), "mean": sum(vals) / len(vals), "max": max(vals), "n_columns": len(vals)}
        page = []
        for p in pts[i0:i0 + n]:
            row = {k: p.get(k) for k in ("i", "lat", "lon", "depth")}
            row["metrics"] = {k: v for k, v in (p.get("metrics") or {}).items() if k in keys}
            if include_monthly:
                row["monthly"] = p.get("monthly")
            page.append(row)
        out.append({"config_id": res.get("config_id"), "config_name": res.get("config_name"),
                    "meta": {k: res["meta"][k] for k in keys}, "stats": stats, "n_columns": len(pts),
                    "columns": page, "next_offset": i0 + n if i0 + n < len(pts) else None})
    return _compact({"study": r["study"], "results": out})


@tool("shelf_region_stats", "陆架研究按海区汇总的均值和总量（各配置）", assistant=False,
      properties={"project_id": PID, "study_id": SID}, required=("project_id", "study_id"))
def shelf_region_stats(project_id: str, study_id: str) -> Any:
    return _compact(_web().shelf_regions(project_id, study_id))


@tool("delete_shelf_study", "删除陆架研究及其全部水柱结果（不进回收站）", scope="write", assistant=False,
      properties={"project_id": PID, "study_id": SID}, required=("project_id", "study_id"))
def delete_shelf_study(project_id: str, study_id: str) -> dict:
    _web().shelf_get(project_id, study_id)
    _web().shelf_delete(project_id, study_id)
    return {"deleted": study_id}


# ------------------------------------------------------------------ trash
@tool("list_trash", "回收站里的项目和运行（name 用于 restore_trash）", assistant=False)
def list_trash() -> list:
    return _web().trash_list()


@tool("restore_trash", "从回收站恢复一个项目或运行", scope="write", assistant=False,
      properties={"name": {"type": "string", "description": "list_trash 返回的 name"}}, required=("name",))
def restore_trash(name: str) -> dict:
    out = _web().trash_restore({"name": name})
    events.emit("projects", {})
    return out


@tool("empty_trash", "清空回收站：永久删除其中全部内容，不能恢复。只在用户明确要求时调用。", scope="write", assistant=False,
      properties={"confirm": {"type": "boolean", "description": "必须为 true"}}, required=("confirm",))
def empty_trash(confirm: bool) -> dict:
    if confirm is not True:
        raise ValueError("清空回收站不能恢复：确认用户要求后以 confirm=true 调用")
    return _web().trash_empty()


# ------------------------------------------------------------------ proposals, settings, profile
@tool("list_proposals", "配置修改提案（AI 助手或 propose_config_change 提出的）", assistant=False,
      properties={"status": {"type": "string", "enum": ["pending", "applied", "rejected", ""], "default": "pending"}})
def list_proposals_tool(status: str = "pending") -> list:
    return [{k: v for k, v in p.items() if k != "spec"} for p in list_proposals(status or None)]


@tool("decide_proposal", "批准（应用到配置）或拒绝一个配置修改提案", scope="write", assistant=False,
      properties={"proposal_id": S, "approve": {"type": "boolean"}}, required=("proposal_id", "approve"))
def decide_proposal(proposal_id: str, approve: bool) -> dict:
    p = apply_proposal(proposal_id, reject=not approve)
    return {k: v for k, v in p.items() if k != "spec"}


@tool("get_settings", "本账号的偏好设置（语言、AI 助手模型等；不含密钥）", assistant=False)
def get_settings() -> dict:
    return _web().get_settings()


@tool("update_settings", "修改偏好设置：语言、AI 助手的模型名和是否自动应用提案。AI 密钥和服务地址只能在网页上改。", scope="write",
      assistant=False, properties={"language": S, "assistant_model": S, "assistant_auto_apply": {"type": "boolean"}})
def update_settings(language: str | None = None, assistant_model: str | None = None, assistant_auto_apply: bool | None = None) -> dict:
    data: dict = {}
    if language is not None:
        data["language"] = language
    a = {k: v for k, v in {"model": assistant_model, "auto_apply": assistant_auto_apply}.items() if v is not None}
    if a:
        data["assistant"] = a
    if not data:
        raise ValueError("没有要修改的内容")
    return _web().put_settings(data)


@tool("update_profile", "修改本账号显示的名字（服务器模式）", scope="write", assistant=False,
      properties={"display_name": S}, required=("display_name",))
def update_profile(display_name: str) -> dict:
    from .auth import accounts
    from .context import current_user, server_mode

    if not server_mode():
        raise ValueError("桌面版没有账号")
    return accounts.update_profile(current_user().id, {"display_name": display_name})
