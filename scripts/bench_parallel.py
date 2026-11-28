"""Parallel throughput benchmark: how many GOTM runs should the server run at once? (design §11.4)

Prepares one run of the offline North Sea case (ERSEM + E2E) in a scratch workspace, then starts N copies at
the same time for each N and measures the wall time. Hyper-threaded CPUs (e.g. 2 × Xeon X5660, 12 cores /
24 threads) usually gain little beyond the physical core count while each run gets slower; the table shows
where throughput stops growing.

    .venv/bin/python scripts/bench_parallel.py                 # N = 1, 6, 11, 16, 22 (capped at CPUs − 2)
    .venv/bin/python scripts/bench_parallel.py --n 1 4 8 12 --years 3
    .venv/bin/python scripts/bench_parallel.py --out /srv/shoal/workspace/benchmark.json

The result is written to <workspace>/benchmark.json (SHOAL_WORKSPACE, default <repo>/workspace), where the
admin page shows it next to the "parallel runs" setting.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend"))


def main() -> None:
    cpus = os.cpu_count() or 2
    ap = argparse.ArgumentParser(description="Shoal 并行吞吐量测试")
    ap.add_argument("--n", type=int, nargs="+", default=[1, 6, 11, 16, 22], help="同时运行的数量")
    ap.add_argument("--years", type=int, default=5, help="每个运行模拟的年数（含预热）")
    ap.add_argument("--nlev", type=int, default=83)
    ap.add_argument("--config", default="ersem_control", help="使用离线演示项目里的哪个配置（按 key）")
    ap.add_argument("--out", default="", help="结果文件（默认 <workspace>/benchmark.json）")
    a = ap.parse_args()
    target_ws = Path(os.environ.get("SHOAL_WORKSPACE", REPO / "workspace")).expanduser()
    out = Path(a.out) if a.out else target_ws / "benchmark.json"
    ns = sorted({n for n in a.n if 1 <= n <= max(1, cpus - 2)} | {1})

    scratch = Path(tempfile.mkdtemp(prefix="shoal-bench-"))
    os.environ["SHOAL_WORKSPACE"] = str(scratch)
    os.environ["SHOAL_MODE"] = "desktop"
    from shoal import projects
    from shoal.config import gotm_executable, kernel_env
    from shoal.runs import prepare_run
    from shoal.sites import builder as sites

    exe = gotm_executable()
    if exe is None:
        sys.exit("找不到 GOTM 内核：先运行 kernel/build.py")
    try:
        p = projects.create_project("bench", "offline_demo")
        d = projects.project_dir(p["id"])
        site = sites.build_case_site(d / "site", "nns_annual")
        cfgs = projects.list_configs(p["id"])
        cfg = next((c for c in cfgs if c.get("key") == a.config), None) or next(c for c in cfgs if c["spec"]["htl"]["kind"] == "e2e")
        sim = dict(p["simulation"])
        sim.update({"years": 1, "spinup_years": max(0, a.years - 1), "nlev": a.nlev})
        template = scratch / "template"
        print(f"准备运行：{cfg['name']}，{a.years} 年，{a.nlev} 层 …")
        prepare_run(template, d / "site", site, sim, cfg["spec"])
        results = []
        for n in ns:
            dirs = []
            for i in range(n):
                # siblings of the template: the relative forcing paths in gotm.yaml resolve the same way
                rd = scratch / f"n{n}_r{i}"
                shutil.copytree(template, rd)
                dirs.append(rd)
            print(f"同时运行 {n} 个 …", end="", flush=True)
            t0 = time.time()
            procs = [subprocess.Popen([str(exe), "gotm.yaml"], cwd=rd, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
                                      env=kernel_env()) for rd in dirs]
            ends = []
            for pr in procs:
                pr.wait()
                ends.append(time.time() - t0)
            wall = time.time() - t0
            bad = sum(1 for pr in procs if pr.returncode != 0)
            per = sum(ends) / len(ends)
            rph = n / wall * 3600
            results.append({"n": n, "wall_s": round(wall, 1), "seconds_per_run": round(per, 1), "runs_per_hour": round(rph, 2), "failed": bad})
            print(f" 用时 {wall:.0f} 秒，单个 {per:.0f} 秒，每小时 {rph:.1f} 个" + (f"，{bad} 个失败" if bad else ""))
            if bad:
                log = subprocess.run([str(exe), "gotm.yaml"], cwd=dirs[0], capture_output=True, text=True, env=kernel_env())
                sys.exit("GOTM 运行失败，日志末尾：\n" + "\n".join((log.stdout + log.stderr).splitlines()[-15:]))
            for rd in dirs:
                shutil.rmtree(rd, ignore_errors=True)
    except BaseException:
        shutil.rmtree(scratch, ignore_errors=True)
        raise
    import platform

    doc = {"date": dt.datetime.now().isoformat(timespec="seconds"), "host": platform.node(),
           "cpu_logical": cpus, "case": f"{cfg['name']}，{a.years} 年，{a.nlev} 层", "results": results}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    best = max(results, key=lambda r: r["runs_per_hour"])
    print(f"\n吞吐量最高：同时 {best['n']} 个（每小时 {best['runs_per_hour']:.1f} 个）。结果已写入 {out}")
    shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    main()
