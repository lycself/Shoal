"""Project store.

<workspace>/projects/<pid>/
    project.json            name, site spec, simulation settings, template
    site/                   forcing files (site.json, meteo, WOA profiles) — built by a site job
    configs/<cid>.json      ecosystem configuration specs (host + HTL modules + overrides)
    experiments/<eid>.json  experiment = ordered set of runs (config + label)
    runs/<rid>/             gotm.yaml, fabm.yaml, result.nc, gotm.log, run.json
    shelf/                  3D column-ensemble set-ups and results
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import uuid
from pathlib import Path

from .config import projects_dir, trash_dir
from .context import check_id
from .ecosystem import builder

PAPER1 = "Powley et al. (2026) Prog. Oceanogr. 243, 103701"
PAPER2 = "Vijayakumaran et al. (2026) EGUsphere-2026-3078 (ECOSMO E2E v2.0)"


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def _slug(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-").lower()
    return (s[:24] or "project") + "-" + uuid.uuid4().hex[:6]


def _read(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8"))


def _write(p: Path, data: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def project_dir(pid: str) -> Path:
    d = projects_dir() / check_id(pid, "项目")
    if not d.is_dir() or not (d / "project.json").exists():
        raise KeyError(f"项目不存在：{pid}")
    return d


# ----------------------------------------------------------------- templates
SITE_PRESETS = {
    "central_north_sea": {
        "kind": "generated", "name": "北海中部 56°N 3°E", "lat": 56.0, "lon": 3.0, "depth": 73.0,
        "forcing_years": [2014, 2014],
        "note": "季节性层化的温带陆架站点（73 m）；ECOSMO E2E 的基准站点（Vijayakumaran et al. 2026 §3.1）",
    },
    "central_north_sea_long": {
        "kind": "generated", "name": "北海中部 56°N 3°E（1981–2017）", "lat": 56.0, "lon": 3.0, "depth": 73.0,
        "forcing_years": [1981, 2017],
        "note": "1981–2017 真实年份序列（Powley et al. 2026 的模拟期）",
    },
    "northern_north_sea_case": {
        "kind": "gotm_case", "case": "nns_annual", "name": "北海北部 PROVESS 1998（离线算例）",
        "note": "GOTM 官方算例，自带强迫数据，无需联网",
    },
}

SIM_PRESETS = {
    "paper2": {"mode": "repeat", "repeat_year": 2014, "years": 1, "spinup_years": 19, "dt": 1800.0, "nlev": 83,
               "relax_ts_days": 30.0, "relax_nut_days": 365.0, "relax_nutrients": True},
    "paper2_quick": {"mode": "repeat", "repeat_year": 2014, "years": 1, "spinup_years": 4, "dt": 1800.0, "nlev": 83,
                     "relax_ts_days": 30.0, "relax_nut_days": 365.0, "relax_nutrients": True},
    "paper1": {"mode": "period", "period": [1981, 2017], "spinup_years": 5, "analysis_from": 1986, "dt": 1800.0,
               "nlev": 51, "relax_ts_days": 30.0, "relax_nut_days": 365.0, "relax_nutrients": True},
    "case": {"mode": "repeat", "repeat_year": 1998, "years": 1, "spinup_years": 2, "dt": 1800.0, "nlev": 55,
             "relax_nutrients": False},
}


def _cfg(name: str, desc: str, spec: dict, origin: str) -> dict:
    return {"name": name, "description": desc, "spec": builder.normalize_spec(spec), "origin": origin}


HOST_NAME = {"ecosmo": "ECOSMO", "ersem": "ERSEM", "ergom": "ERGOM"}

# Experiment templates (designs): ready-made controlled comparisons a researcher can start from. Each
# creates its configurations and an experiment whose "baseline" names the configuration every other one
# is compared with.
# "ref" is the published study the design follows (shown as a citation, not as the design's identity).
DESIGNS = {
    "baseline": {
        "label": "低营养级基线", "hosts": "any",
        "question": "只有营养盐和浮游生物时，这片海一年怎么转？",
        "description": "只运行低营养级模型（不加鱼和底栖），看冬季混合、春季水华和夏季分层。适合作为其他实验的参照。",
        "runs_per_host": 1, "ref": "",
    },
    "topdown": {
        "label": "下行控制", "hosts": "any",
        "question": "鱼和底栖对浮游生物有多大影响？调高死亡率能否代替显式的鱼？",
        "description": "以只有浮游生物的水柱为基准，分别加入底栖、加入鱼、两者都加，以及不加鱼只把浮游动物死亡率调高 20%。可以检验鱼和底栖的效应是否可以简单相加。",
        "runs_per_host": 5, "ref": PAPER2 + " §3.3",
    },
    "benthos": {
        "label": "拿掉底栖", "hosts": "any",
        "question": "拿掉大型底栖动物后，鱼类如何响应？不同宿主模型是否一致？",
        "description": "以鱼和底栖都在的完整食物网为基准，只拿掉大型底栖动物。选几个低营养级模型就各算一遍。",
        "runs_per_host": 2, "ref": PAPER2 + " §3.4",
    },
    "hosts": {
        "label": "宿主模型对比", "hosts": "multi",
        "question": "同一套鱼和底栖接到不同的低营养级模型上，结果是否一致？",
        "description": "把同一套鱼和底栖分别接到所选的几个低营养级模型上，比较完整食物网的结果（至少选两个模型）。",
        "runs_per_host": 1, "ref": PAPER2 + " §3.5",
    },
    "coupling": {
        "label": "单向 vs 双向", "hosts": "ersem",
        "question": "鱼对饵料的反馈（双向耦合）会改变什么？",
        "description": "以单向耦合为基准（鱼吃浮游动物，但不从水里扣掉），换成双向耦合（吃多少扣多少，呼吸排泄还回水里），另附一个没有鱼的运行作参照。",
        "runs": 3, "ref": PAPER1 + " §2.3",
    },
    "framework": {
        "label": "功能群 vs 粒径谱", "hosts": "ersem",
        "question": "用功能群还是粒径谱表示鱼，结果有何差异？",
        "description": "以没有鱼的水柱为基准，分别接入按“吃什么、住哪里”分组的功能群模型和按体重分档的粒径谱模型。",
        "runs": 3, "ref": f"{PAPER1}; {PAPER2}",
    },
    "threshold": {
        "label": "底栖临界点扫描", "hosts": "first",
        "question": "底栖摄食能力和死亡损耗变化时，系统是渐变还是突变？",
        "description": "底栖摄食能力取 6 档、死亡与采捕损耗取 3 档，组合成 18 个彼此独立的固定情景，各自从同一初态算到稳态，拼成一张相图。需要较长积分（建议 50 年以上）。",
        "runs": 18, "ref": "",
    },
}

# the two-parameter grid of the threshold template: macrobenthos feeding (fraction of the default) x loss rate
THRESHOLD_X = [1.0, 0.5, 0.25, 0.1, 0.05, 0.02]
THRESHOLD_Y = [0.001, 0.003, 0.01]


def design_contents(designs: list[str], hosts: list[str]) -> tuple[list[dict], list[dict]]:
    """(configs, experiments) for a set of experiment designs and lower-trophic hosts.

    Each experiment carries its design id, its host and the key of its baseline configuration."""
    hosts = [h for h in hosts if h in HOST_NAME] or ["ersem"]
    configs: dict[str, dict] = {}
    experiments: list[dict] = []

    def cfg(key: str, name: str, desc: str, spec: dict, ref: str) -> str:
        if key not in configs:
            c = _cfg(name, desc, spec, ref)
            c["key"] = key
            configs[key] = c
        return key

    def exp(design: str, name: str, keys: list[str], baseline: str, host: str | None, labels: dict | None = None, **extra) -> None:
        D = DESIGNS[design]
        experiments.append({"name": name, "description": D["description"], "paper": D["ref"], "design": design,
                            "host": host, "baseline_key": baseline,
                            "items": [{"key": k, "label": (labels or {}).get(k, configs[k]["name"])} for k in keys], **extra})

    def e2e_cfgs(h: str, only: tuple[str, ...] | None = None) -> dict[str, str]:
        """The five E2E configurations of a host; ``only`` creates just the named ones."""
        L = HOST_NAME[h]
        zoo = 0.8 if h == "ecosmo" else 1.0  # ECOSMO's zooplankton closure is lowered when fish are coupled
        ref = DESIGNS["topdown"]["ref"]
        make = {
            "ltl": lambda: cfg(f"{h}_ltl", f"{L} 仅低营养级", "只有营养盐和浮游生物，没有鱼和底栖", {"host": h, "htl": {"kind": "none"}}, ref),
            "mb": lambda: cfg(f"{h}_mb", f"{L} + 大型底栖", "只加入海底的大型底栖动物（贝类、多毛类等）", {"host": h, "htl": {"kind": "e2e", "e2e": {"macrobenthos": True, "fish1": False, "fish2": False}}, "ltl": {"zoo_mortality_factor": zoo}}, ref),
            "fish": lambda: cfg(f"{h}_fish", f"{L} + 鱼类", "只加入两类鱼（中上层吃浮游动物的鱼、贴底吃底栖和小鱼的鱼），没有底栖", {"host": h, "htl": {"kind": "e2e", "e2e": {"macrobenthos": False, "fish1": True, "fish2": True}}, "ltl": {"zoo_mortality_factor": zoo}}, ref),
            "control": lambda: cfg(f"{h}_control", f"{L} + 鱼类 + 底栖（完整）", "两类鱼和大型底栖动物都在，是最完整的食物网", {"host": h, "htl": {"kind": "e2e"}, "ltl": {"zoo_mortality_factor": zoo}}, ref),
            "zoo120": lambda: cfg(f"{h}_zoo120", f"{L} 浮游动物死亡率 +20%", "不加鱼，只把浮游动物的经验死亡率调高 20%，假装被模型外的鱼吃掉", {"host": h, "htl": {"kind": "none"}, "ltl": {"zoo_mortality_factor": 1.2}}, ref),
        }
        return {k: f() for k, f in make.items() if only is None or k in only}

    def mizer_cfgs() -> dict[str, str]:
        ref = DESIGNS["coupling"]["ref"]
        return {
            "baseline": cfg("ersem_ltl", "ERSEM 仅低营养级", "只有营养盐和浮游生物，没有鱼和底栖", {"host": "ersem", "htl": {"kind": "none"}}, ref),
            "offline": cfg("mizer_offline", "ERSEM + MIZER 单向", "鱼吃浮游动物长大，但吃掉的饵料不从水里扣除，呼吸排泄也不还回水里", {"host": "ersem", "htl": {"kind": "mizer", "mizer": {"feedback": False}}}, ref),
            "twoway": cfg("mizer_twoway", "ERSEM + MIZER 双向", "鱼吃多少就从水里扣多少，呼吸和排泄按比例还回水里；同时去掉浮游动物原来用来代替鱼的经验死亡项", {"host": "ersem", "htl": {"kind": "mizer", "mizer": {"feedback": True}}, "ltl": {"z4_cannibalism": False, "z4_basal_mortality": False}}, ref),
        }

    for d in designs:
        D = DESIGNS.get(d)
        if not D:
            continue
        if d == "baseline":
            for h in hosts:
                k = e2e_cfgs(h, ("ltl",))["ltl"]
                exp(d, f"低营养级基线 · {HOST_NAME[h]}", [k], k, h)
        elif d == "topdown":
            for h in hosts:
                c = e2e_cfgs(h)
                exp(d, f"下行控制 · {HOST_NAME[h]}", [c[k] for k in ("ltl", "mb", "fish", "control", "zoo120")], c["ltl"], h)
        elif d == "benthos":
            for h in hosts:
                c = e2e_cfgs(h, ("control", "fish"))
                exp(d, f"拿掉底栖 · {HOST_NAME[h]}", [c["control"], c["fish"]], c["control"], h,
                    {c["control"]: f"{HOST_NAME[h]} 完整食物网", c["fish"]: f"{HOST_NAME[h]} 拿掉底栖"})
        elif d == "hosts" and len(hosts) >= 2:
            keys = [e2e_cfgs(h, ("control",))["control"] for h in hosts]
            exp(d, "宿主模型对比", keys, keys[0], None, {k: f"{HOST_NAME[h]} 完整" for k, h in zip(keys, hosts)})
        elif d == "coupling":
            c = mizer_cfgs()
            # the one-way run is the baseline: the question is what the feedback changes
            exp(d, "单向 vs 双向", [c["offline"], c["twoway"], c["baseline"]], c["offline"], "ersem")
        elif d == "framework":
            m, e = mizer_cfgs(), e2e_cfgs("ersem", ("control",))
            exp(d, "功能群 vs 粒径谱", [m["baseline"], e["control"], m["twoway"]], m["baseline"], "ersem",
                {m["baseline"]: "ERSEM 仅低营养级", e["control"]: "ERSEM + 功能群（E2E）", m["twoway"]: "ERSEM + 粒径谱（MIZER 双向）"})
        elif d == "threshold":
            h = hosts[0]
            base = e2e_cfgs(h, ("control",))["control"]
            spec0 = configs[base]["spec"]
            keys, cells = [], {}
            for x in THRESHOLD_X:
                for y in THRESHOLD_Y:
                    s = _apply_param(_apply_param(spec0, {"kind": "e2e", "group": "MB", "key": "grazing_factor"}, x),
                                     {"kind": "e2e", "group": "MB", "key": "m"}, y)
                    k = cfg(f"{h}_thr_{x:g}_{y:g}", f"{HOST_NAME[h]} 底栖摄食×{x:g} · 损耗 {y:g}",
                            f"底栖摄食能力为默认值的 {x:g} 倍，每日死亡与采捕损耗 {y:g} d⁻¹，其余同完整食物网", s, "")
                    keys.append(k)
                    cells[k] = {"x": x, "y": y}
            experiments.append({"name": f"底栖临界点扫描 · {HOST_NAME[h]}", "description": D["description"], "paper": "",
                                "design": d, "host": h, "baseline_key": keys[0],
                                "items": [{"key": k, "label": f"摄食×{cells[k]['x']:g} · 损耗 {cells[k]['y']:g}", **cells[k]} for k in keys],
                                "scan2d": {"x": {"label": "底栖摄食能力（相对默认值）", "values": THRESHOLD_X},
                                           "y": {"label": "底栖死亡与采捕损耗 (d⁻¹)", "values": THRESHOLD_Y}}})
    # the low-trophic baseline of the MIZER designs and of the E2E designs is the same configuration
    return list(configs.values()), experiments


# Old template ids map onto designs, so saved links and the assistant keep working.
TEMPLATES = {
    "paper2": {"designs": ["topdown", "hosts"], "hosts": ["ecosmo", "ersem", "ergom"]},
    "paper1": {"designs": ["coupling"], "hosts": ["ersem"], "site": "central_north_sea_long", "sim": "paper1"},
    "union": {"designs": ["topdown", "coupling", "framework"], "hosts": ["ersem"]},
    "offline_demo": {"designs": ["topdown", "coupling", "framework"], "hosts": ["ersem"], "site": "northern_north_sea_case", "sim": "case"},
    "blank": {"designs": ["baseline"], "hosts": ["ersem"]},
}


def describe_designs(designs: list[str], hosts: list[str]) -> tuple[str, str]:
    labels = [DESIGNS[d]["label"] for d in designs if d in DESIGNS]
    refs = sorted({part.split(" §")[0].strip() for d in designs for part in DESIGNS.get(d, {}).get("ref", "").split(";") if part.strip()})
    desc = "；".join(labels) + f"（宿主：{' / '.join(HOST_NAME[h] for h in hosts if h in HOST_NAME)}）"
    return desc, "; ".join(refs)


# ------------------------------------------------------------------- CRUD
def list_projects() -> list[dict]:
    out = []
    for d in sorted(projects_dir().iterdir()):
        f = d / "project.json"
        if f.exists():
            try:
                p = _read(f)
                p["n_runs"] = len(list((d / "runs").glob("*/run.json"))) if (d / "runs").exists() else 0
                out.append(p)
            except Exception:
                continue
    out.sort(key=lambda p: p.get("modified", p.get("created", "")), reverse=True)
    return out


def create_project(name: str, template: str = "", site: dict | None = None, simulation: dict | None = None,
                   description: str = "", designs: list[str] | None = None, hosts: list[str] | None = None,
                   offline: bool = False) -> dict:
    t = TEMPLATES.get(template, {}) if template else {}
    designs = designs or t.get("designs") or ["baseline"]
    hosts = hosts or t.get("hosts") or ["ersem"]
    bad = [d for d in designs if d not in DESIGNS] + [h for h in hosts if h not in HOST_NAME]
    if bad:
        raise ValueError(f"未知的实验设计或宿主：{', '.join(bad)}")
    if "hosts" in designs and len(hosts) < 2:
        raise ValueError("“宿主模型对比”需要至少选择两个宿主")
    if offline:
        t = {**t, "site": "northern_north_sea_case", "sim": "case"}
    site_key = t.get("site", "central_north_sea")
    sim = dict(SIM_PRESETS[t.get("sim", "paper2_quick")])
    auto_desc, refs = describe_designs(designs, hosts)
    site_spec = dict(site or SITE_PRESETS[site_key])
    pid = _slug(name or "project")
    d = projects_dir() / pid
    d.mkdir(parents=True)
    if simulation:
        sim.update(simulation)
    if site_spec.get("kind") == "generated" and sim.get("mode") == "repeat":
        sim["repeat_year"] = int(site_spec["forcing_years"][-1])
    proj = {
        "id": pid, "name": name or f"{site_spec.get('name', '新站点')}", "description": description or auto_desc,
        "designs": designs, "hosts": hosts, "paper": refs, "site": site_spec, "site_status": "missing",
        "simulation": sim, "created": _now(), "modified": _now(),
    }
    _write(d / "project.json", proj)
    _write_contents(d, *design_contents(designs, hosts))
    return proj


def _write_contents(d: Path, configs: list[dict], experiments: list[dict]) -> list[dict]:
    """Write design configurations and experiments into a project folder.

    Configurations already present (same design key) are reused, so adding a template to an existing
    project shares its baseline runs instead of duplicating them. Experiments already present (same design
    and host) are skipped. Returns the experiments written."""
    key_to_id = {}
    for f in (d / "configs").glob("*.json") if (d / "configs").exists() else []:
        c = _read(f)
        if c.get("key"):
            key_to_id.setdefault(c["key"], c["id"])
    for c in configs:
        if c["key"] in key_to_id:
            continue
        cid = uuid.uuid4().hex[:8]
        key_to_id[c["key"]] = cid
        _write(d / "configs" / f"{cid}.json", {"id": cid, "created": _now(), **c})
    have = set()
    for f in (d / "experiments").glob("*.json") if (d / "experiments").exists() else []:
        e = _read(f)
        if e.get("design"):
            have.add((e["design"], e.get("host")))
    out = []
    for n, e in enumerate(experiments):
        if (e["design"], e.get("host")) in have:
            continue
        eid = uuid.uuid4().hex[:8]
        items = [{**{k: v for k, v in i.items() if k != "key"}, "config_id": key_to_id[i["key"]]} for i in e["items"]]
        rec = {"id": eid, "created": _now(), "order": n, **{k: v for k, v in e.items() if k not in ("items", "baseline_key")},
               "baseline": key_to_id[e["baseline_key"]], "items": items}
        _write(d / "experiments" / f"{eid}.json", rec)
        out.append(rec)
    return out


def add_designs(pid: str, designs: list[str], hosts: list[str] | None = None) -> list[dict]:
    """Add experiments from built-in templates (designs) to an existing project."""
    d = project_dir(pid)
    p = _read(d / "project.json")
    hosts = hosts or p.get("hosts") or ["ersem"]
    bad = [x for x in designs if x not in DESIGNS] + [h for h in hosts if h not in HOST_NAME]
    if bad:
        raise ValueError(f"未知的实验模板或宿主：{', '.join(bad)}")
    if "hosts" in designs and len(hosts) < 2:
        raise ValueError("宿主模型对比需要至少两个低营养级模型")
    out = _write_contents(d, *design_contents(designs, hosts))
    p["designs"] = sorted(set(p.get("designs", [])) | set(designs), key=list(DESIGNS).index)
    p["modified"] = _now()
    _write(d / "project.json", p)
    return out


def get_project(pid: str) -> dict:
    d = project_dir(pid)
    p = _read(d / "project.json")
    from .sites.builder import load_site

    p["site_info"] = load_site(d / "site")
    if p["site_info"] and p.get("site_status") != "building":
        p["site_status"] = "ready"
    return p


def update_project(pid: str, patch: dict) -> dict:
    d = project_dir(pid)
    p = _read(d / "project.json")
    for k in ("name", "description", "simulation", "site", "site_status", "notes"):
        if k in patch:
            if k == "simulation" and isinstance(patch[k], dict):
                p.setdefault("simulation", {}).update(patch[k])
            else:
                p[k] = patch[k]
    if "site" in patch:
        # a new site spec invalidates downloaded forcing
        shutil.rmtree(d / "site", ignore_errors=True)
        p["site_status"] = "missing"
    p["modified"] = _now()
    _write(d / "project.json", p)
    return get_project(pid)


def delete_project(pid: str) -> None:
    d = project_dir(pid)
    dst = trash_dir() / f"{pid}-{dt.datetime.now():%Y%m%d%H%M%S}"
    shutil.move(str(d), str(dst))
    os.utime(dst)  # the trash keeps things N days from deletion, not from their last edit


# configs
def list_configs(pid: str) -> list[dict]:
    d = project_dir(pid) / "configs"
    return sorted((_read(f) for f in d.glob("*.json")), key=lambda c: c.get("created", "")) if d.exists() else []


def get_config(pid: str, cid: str) -> dict:
    f = project_dir(pid) / "configs" / f"{check_id(cid, '配置')}.json"
    if not f.exists():
        raise KeyError(f"配置不存在：{cid}")
    return _read(f)


def save_config(pid: str, data: dict) -> dict:
    d = project_dir(pid) / "configs"
    cid = check_id(data.get("id") or uuid.uuid4().hex[:8], "配置")
    old = {}
    if (d / f"{cid}.json").exists():
        old = _read(d / f"{cid}.json")
    c = {**old, **data, "id": cid}
    c["spec"] = builder.normalize_spec(c.get("spec", {}))
    c.setdefault("created", _now())
    c["modified"] = _now()
    builder.build_fabm_yaml(c["spec"])  # validate
    _write(d / f"{cid}.json", c)
    return c


def delete_config(pid: str, cid: str) -> None:
    (project_dir(pid) / "configs" / f"{check_id(cid, '配置')}.json").unlink(missing_ok=True)


# experiments
def list_experiments(pid: str) -> list[dict]:
    d = project_dir(pid) / "experiments"
    exps = sorted((_read(f) for f in d.glob("*.json")), key=lambda c: (c.get("created", ""), c.get("order", 0))) if d.exists() else []
    if any("design" not in e for e in exps):
        cfgs = {c["id"]: c for c in list_configs(pid)}
        for e in exps:
            if "design" not in e:
                _infer_design(e, cfgs)
    return exps


def _infer_design(e: dict, cfgs: dict) -> None:
    """Experiments written before designs were recorded: recognise them by name and content (not saved)."""
    n = e.get("name", "")
    specs = [cfgs.get(i["config_id"], {}).get("spec", {}) for i in e.get("items", [])]
    if e.get("scan"):
        d = "scan"
    elif n.startswith("下行控制"):
        d = "topdown"
    elif "单向" in n and "双向" in n:
        d = "coupling"
    elif "功能群" in n and "粒径谱" in n:
        d = "framework"
    elif n.startswith("宿主模型对比"):
        d = "hosts"
    elif n.endswith("低营养级") and len(specs) == 1:
        d = "baseline"
    else:
        d = None
    e["design"] = d
    hosts = {s.get("host") for s in specs if s}
    e["host"] = hosts.pop() if len(hosts) == 1 else None
    items = e.get("items", [])
    base = items[0]["config_id"] if items else None
    if d == "coupling":
        for i, s in zip(items, specs):
            if (s.get("htl") or {}).get("kind") == "mizer" and not (s["htl"].get("mizer") or {}).get("feedback", True):
                base = i["config_id"]
    e["baseline"] = base


def save_experiment(pid: str, data: dict) -> dict:
    d = project_dir(pid) / "experiments"
    eid = check_id(data.get("id") or uuid.uuid4().hex[:8], "实验")
    old = _read(d / f"{eid}.json") if (d / f"{eid}.json").exists() else {}
    e = {**old, **data, "id": eid}
    e.setdefault("created", _now())
    _write(d / f"{eid}.json", e)
    return e


def delete_experiment(pid: str, eid: str) -> None:
    (project_dir(pid) / "experiments" / f"{check_id(eid, '实验')}.json").unlink(missing_ok=True)


# runs
def list_runs(pid: str) -> list[dict]:
    d = project_dir(pid) / "runs"
    if not d.exists():
        return []
    runs = []
    for f in d.glob("*/run.json"):
        try:
            runs.append(_read(f))
        except Exception:
            pass
    runs.sort(key=lambda r: r.get("created", ""), reverse=True)
    return runs


def get_run(pid: str, rid: str) -> dict:
    f = run_dir(pid, rid) / "run.json"
    if not f.exists():
        raise KeyError(f"运行不存在：{rid}")
    return _read(f)


def run_dir(pid: str, rid: str) -> Path:
    return project_dir(pid) / "runs" / check_id(rid, "运行")


def write_run(pid: str, run: dict) -> None:
    _write(run_dir(pid, run["id"]) / "run.json", run)


def delete_run(pid: str, rid: str, to_trash: bool = False) -> None:
    """Delete a run; ``to_trash`` (CLI / MCP) moves it to the trash instead, where it can be restored."""
    d = run_dir(pid, rid)
    if not d.exists():
        return
    if to_trash:
        dst = trash_dir() / f"{pid}--run-{rid}-{dt.datetime.now():%Y%m%d%H%M%S}"
        shutil.move(str(d), str(dst))
        os.utime(dst)
    else:
        shutil.rmtree(d, ignore_errors=True)


# ------------------------------------------------------------- parameter scans
def _apply_param(spec: dict, param: dict, value) -> dict:
    import copy

    s = copy.deepcopy(spec)
    kind = param["kind"]
    if kind == "e2e":
        s["htl"]["e2e"].setdefault("params", {}).setdefault(param["group"], {})[param["key"]] = value
    elif kind == "mizer":
        s["htl"]["mizer"].setdefault("params", {})[param["key"]] = value
    elif kind == "ltl":
        s["ltl"][param["key"]] = value
    elif kind == "override":
        s["overrides"] = [o for o in s.get("overrides", []) if o["path"] != param["path"]] + [{"path": param["path"], "value": value}]
    else:
        raise ValueError(f"未知参数类型 {kind}")
    return s


def create_scan(pid: str, data: dict) -> dict:
    """One configuration per value of a parameter, grouped in an experiment with scan metadata."""
    base = get_config(pid, data["config_id"])
    param = data["param"]
    values = [float(v) for v in data["values"]]
    if not values:
        raise ValueError("请至少给出一个取值")
    label = param.get("label") or param.get("key") or param.get("path")
    items = []
    for v in values:
        spec = _apply_param(base["spec"], param, v)
        c = save_config(pid, {"name": f"{base['name']} · {label}={v:g}", "description": f"参数扫描：{label} = {v:g}（基于 {base['name']}）",
                              "spec": spec, "origin": f"参数扫描（{base['name']}）", "scan_value": v})
        items.append({"config_id": c["id"], "label": f"{label} = {v:g}"})
    exp = save_experiment(pid, {"name": data.get("name") or f"参数扫描：{label}（{base['name']}）",
                                "description": f"{label} 取 {', '.join(f'{v:g}' for v in values)}，其余设置同“{base['name']}”。",
                                "paper": "", "items": items, "design": "scan", "host": base["spec"]["host"],
                                "baseline": items[0]["config_id"],
                                "scan": {"param": param, "label": label, "values": values, "base_config": base["id"]}})
    return exp


def create_scan2d(pid: str, data: dict) -> dict:
    """A grid of configurations over two parameters (a phase diagram), in one experiment."""
    base = get_config(pid, data["config_id"])
    px, py = data["x"], data["y"]
    xs, ys = [float(v) for v in px["values"]], [float(v) for v in py["values"]]
    if not xs or not ys:
        raise ValueError("两个参数都至少要给出一个取值")
    lx = px["param"].get("label") or px["param"].get("key")
    ly = py["param"].get("label") or py["param"].get("key")
    items = []
    for x in xs:
        for y in ys:
            spec = _apply_param(_apply_param(base["spec"], px["param"], x), py["param"], y)
            c = save_config(pid, {"name": f"{base['name']} · {lx}={x:g} · {ly}={y:g}",
                                  "description": f"二维扫描：{lx} = {x:g}，{ly} = {y:g}（基于 {base['name']}）",
                                  "spec": spec, "origin": f"二维扫描（{base['name']}）"})
            items.append({"config_id": c["id"], "label": f"{lx}={x:g} · {ly}={y:g}", "x": x, "y": y})
    return save_experiment(pid, {"name": data.get("name") or f"二维扫描：{lx} × {ly}（{base['name']}）",
                                 "description": f"{lx} 取 {len(xs)} 档、{ly} 取 {len(ys)} 档，共 {len(items)} 个固定情景，其余设置同“{base['name']}”。",
                                 "paper": "", "items": items, "design": "scan2d", "host": base["spec"]["host"],
                                 "baseline": items[0]["config_id"],
                                 "scan2d": {"x": {"label": px.get("label") or lx, "values": xs, "param": px["param"]},
                                            "y": {"label": py.get("label") or ly, "values": ys, "param": py["param"]},
                                            "base_config": base["id"]}})
