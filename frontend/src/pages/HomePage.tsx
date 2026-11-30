import { useEffect, useState } from "react";
import { ask } from "../dialog";
import { api } from "../api";
import { MapCanvas } from "../components/MapCanvas";
import { Plot, seriesColor } from "../components/Plot";
import { Btn, Check, Icon, IconBtn, Logo, Modal, StatusBadge, fmtLatLon, useAsync } from "../components/ui";
import { SitePicker, siteNotes } from "../components/SitePicker";
import { Term } from "../components/Term";
import { HOST_LABEL, HTL_LABEL, Page, useApp } from "../store";
import { startLesson } from "../components/Guide";
import { baselineFirst } from "./ExperimentsPage";

export default function HomePage() {
  const { project } = useApp();
  const [showNew, setShowNew] = useState(false);
  const [initial, setInitial] = useState<{ lat: number; lon: number; name?: string } | null>(null);
  useEffect(() => {
    // other pages (e.g. a clicked shelf column) can open the dialog at a given point
    const h = (e: Event) => { setInitial((e as CustomEvent).detail ?? null); setShowNew(true); };
    window.addEventListener("new-project", h);
    return () => window.removeEventListener("new-project", h);
  }, []);
  return (
    <>
      {project ? <ProjectHub onNew={() => setShowNew(true)} /> : <Welcome onNew={() => setShowNew(true)} />}
      {showNew && <NewProject initial={initial} onClose={() => { setShowNew(false); setInitial(null); }} />}
    </>
  );
}

function Welcome({ onNew }: { onNew: () => void }) {
  const { projects, openProject, setPage } = useApp();
  return (
    <div className="page" style={{ maxWidth: 980, paddingTop: 56 }}>
      <div style={{ display: "flex", alignItems: "center", gap: 12, fontSize: 30, fontWeight: 300, letterSpacing: "-0.02em", color: "var(--fg-strong)" }}><Logo size={38} />Shoal</div>
      <div className="muted" style={{ marginBottom: 8 }}>浅海端到端生态模拟平台：在全球任意陆架海上，把物理环境、营养盐、浮游生物、海底底栖动物和鱼放进同一个模型，用对照实验研究它们怎么互相影响。</div>
      <div className="soft small" style={{ marginBottom: 32, lineHeight: 1.7 }}>一个项目就是一片海：先准备这片海的物理数据，再搭食物网、设计对照实验、运行，最后分析结果。</div>
      <div style={{ display: "grid", gridTemplateColumns: "1fr 1.2fr", gap: 48 }}>
        <div>
          <div className="eyebrow" style={{ marginBottom: 10 }}>开始</div>
          <div style={{ padding: "4px 0 14px", borderBottom: "1px solid var(--border)" }}>
            <Btn variant="primary" icon="mortar-board" data-guide="start-lesson" onClick={() => startLesson("first")}>跟着做第一课</Btn>
            <div className="soft small" style={{ marginTop: 6, lineHeight: 1.6 }}>用软件自带的北海北部算例（不用联网），在界面上一步步走完一次研究流程：看站点、跑实验、读结果。</div>
          </div>
          <button className="action-tile" onClick={onNew}><Icon name="new-folder" className="lead" /><span><span className="t">新建项目…</span><span className="d">选一片海，再选从哪些实验开始</span></span></button>
          <button className="action-tile" onClick={() => setPage("primer")}><Icon name="book" className="lead" /><span><span className="t">学习库</span><span className="d">水柱怎么分层、浮游生物怎么长、鱼怎么接进模型</span></span></button>
        </div>
        <div>
          <div className="eyebrow" style={{ marginBottom: 10 }}>最近的项目</div>
          {!projects.length ? <div className="soft">还没有项目</div> : projects.map((p) => (
            <button key={p.id} className="action-tile" onClick={() => openProject(p.id)}>
              <Icon name="folder" className="lead" />
              <span className="grow"><span className="t">{p.name}</span><span className="d">{p.site?.name} · {p.n_runs ?? 0} 次运行</span></span>
              <StatusBadge status={p.site_status} />
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}

interface Step { n: number; page: Page; title: string; why: string; state: "done" | "todo" | "busy" | "warn" | "optional"; facts: React.ReactNode; action: string; onAction?: () => void }

function ProjectHub({ onNew }: { onNew: () => void }) {
  const { project, projects, openProject, setPage, revision, jobs, refreshProjects, toast, setSelectedRuns } = useApp();
  const p = project!;
  const cfgs = useAsync(() => api.get<any[]>(`/projects/${p.id}/configs`), [p.id, revision]);
  const exps = useAsync(() => api.get<any[]>(`/projects/${p.id}/experiments`), [p.id, revision]);
  const runs = useAsync(() => api.get<any[]>(`/projects/${p.id}/runs`), [p.id, revision]);
  const shelves = useAsync(() => api.get<any[]>(`/projects/${p.id}/shelf`), [p.id, revision]);
  const site = p.site_info || p.site;
  const rs = runs.data ?? [];
  const done = rs.filter((r) => r.status === "done");
  const busy = Object.values(jobs).filter((j) => j.project === p.id && (j.status === "running" || j.status === "queued"));
  const siteJob = busy.find((j) => j.kind === "site");
  const hosts = Array.from(new Set((cfgs.data ?? []).map((c) => HOST_LABEL[c.spec.host])));
  const htls = Array.from(new Set((cfgs.data ?? []).map((c) => HTL_LABEL[c.spec.htl.kind])));
  const sim = p.simulation;
  const simYears = sim.mode === "repeat" ? `${sim.repeat_year} 年强迫重复 ${(+sim.years || 1) + (+sim.spinup_years || 0)} 年（末 ${sim.years} 年分析）` : `${sim.period?.[0]}–${sim.period?.[1]}，预热 ${sim.spinup_years ?? 0} 年`;
  const steps: Step[] = [
    { n: 1, page: "site", title: "站点与物理", why: "下载这片海的天气、实测水温盐度剖面和水深，设定水柱分多少层、算多少年。", state: p.site_status === "ready" ? "done" : p.site_status === "building" ? "busy" : "warn",
      facts: <>{site.name} · {site.lat != null ? fmtLatLon(site.lat, site.lon) : ""} · {site.depth ?? "?"} m · {sim.nlev} 层 · {simYears}
        {p.site_status === "building" && siteJob && <div className="small" style={{ color: "var(--accent)", marginTop: 2 }}>正在构建：{siteJob.message ?? "…"}（{Math.round((siteJob.progress ?? 0) * 100)}%）</div>}
        {p.site_status === "error" && <div className="small" style={{ color: "var(--danger)", marginTop: 2 }}>上次构建失败：{String(p.site_error ?? "").slice(0, 160)}。点“重新构建”重试。</div>}</>,
      action: p.site_status === "ready" ? "查看" : p.site_status === "error" ? "重新构建" : "构建站点" },
    { n: 2, page: "foodweb", title: "食物网配置", why: "决定模型里有哪些生物：用哪个浮游生物模型（宿主），接不接鱼和海底底栖，鱼对饵料有没有反馈。", state: (cfgs.data?.length ?? 0) > 0 ? "done" : "todo",
      facts: <>{cfgs.data?.length ?? 0} 个配置 · 宿主 {hosts.join(" / ") || "–"} · {htls.join(" / ") || "–"}</>, action: "编辑" },
    { n: 3, page: "experiments", title: "实验与运行", why: "把几个配置组成一组对照实验：选一个基准，其余每个只改一处，然后运行。", state: busy.some((j) => j.kind === "run") ? "busy" : done.length ? "done" : "todo",
      facts: <>{exps.data?.length ?? 0} 组实验 · 完成 {done.length} / {rs.length} 次运行{busy.filter((j) => j.kind === "run").length ? ` · ${busy.filter((j) => j.kind === "run").length} 次运行进行中` : ""}{rs.some((r) => r.status === "failed") ? ` · ${rs.filter((r) => r.status === "failed").length} 次失败` : ""}</>,
      action: done.length || rs.length ? "继续运行" : `全部运行（${(exps.data ?? []).reduce((n, e) => n + (e.items?.length ?? 0), 0)} 次）`,
      // first visit: start every experiment of the template in one click, then show the queue
      onAction: rs.length || p.site_status !== "ready" ? undefined : async () => {
        try {
          let n = 0;
          for (const e of exps.data ?? []) n += (await api.post<any[]>(`/projects/${p.id}/experiments/${e.id}/run`, {})).length;
          toast(`已提交 ${n} 次运行，可以在“实验与运行”中查看进度`, "ok");
        } catch (err: any) { toast(String(err.message), "bad"); }
        setPage("experiments");
      } },
    { n: 4, page: "results", title: "结果分析", why: "所有变化都相对实验的基准：看哪些指标变了多少、发生在哪个月哪一层，读图说明解释可能的原因。", state: done.length ? "done" : "todo",
      facts: done.length ? <>可分析 {done.length} 次运行：指标对比、时间–深度矩阵、年循环、差值、粒径谱、食物网差异</> : <>需要至少一次完成的运行</>,
      action: "打开" },
    { n: 5, page: "results", title: "验证与稳态", why: "检查模型有没有稳住、和实测对不对得上。下结论之前先看这一步。", state: done.length ? "optional" : "todo",
      facts: <>对比模拟的温盐、营养盐与 WOA23 观测气候态；检查预热是否充分、跨年循环是否已收敛</>, action: "验证",
      onAction: () => { if (done[0]) setSelectedRuns([done[0].id]); setPage("results"); setTimeout(() => window.dispatchEvent(new CustomEvent("results-tab", { detail: "validate" })), 50); } },
    { n: 6, page: "shelf", title: "三维陆架（可选）", why: "把成百上千根水柱铺满整片陆架，看浅海和深海的空间差异。", state: (shelves.data ?? []).some((s) => s.status === "done") ? "done" : (shelves.data ?? []).some((s) => s.status === "running") ? "busy" : "optional",
      facts: <>{shelves.data?.length ?? 0} 项陆架研究 · 水柱集合，空间分布图与区域统计</>, action: "打开" },
  ];
  const stateIcon = { done: ["pass-filled", "var(--ok)"], todo: ["circle-large-outline", "var(--fg-soft)"], busy: ["loading", "var(--accent)"], warn: ["warning", "var(--warn)"], optional: ["circle-large-outline", "var(--fg-soft)"] } as const;
  const notes = site?.lat != null ? siteNotes(site.lat, site.lon, site.depth) : [];
  // the first unfinished step is "next"; while it is still running nothing is highlighted
  const firstOpen = steps.findIndex((x) => x.state !== "done" && x.state !== "optional");
  const nextIdx = firstOpen >= 0 && steps[firstOpen].state !== "busy" ? firstOpen : -1;
  return (
    <div className="page" style={{ maxWidth: 1240 }}>
      <div className="page-header">
        <div>
          <div className="page-title">{p.name}</div>
          <div className="page-hint">{p.description}</div>
          {p.paper && <div className="soft small" style={{ marginTop: 2, fontStyle: "italic" }}>方法参考：{p.paper}</div>}
        </div>
      </div>
      <div className="hub">
        <section>
          <div className="sec-title">研究流程<span className="soft">按顺序完成，每一步都可以回来修改</span><span className="grow" /><a className="link small" style={{ fontWeight: 400 }} onClick={() => startLesson("first")}>第一次用？跟着做第一课</a></div>
          <div className="steps">
            {steps.map((s, i) => {
              const [ic, col] = stateIcon[s.state];
              return (
                <div key={s.n} data-guide={`hub-step-${s.n}`} className={`step ${i === nextIdx ? "next" : ""}`}>
                  <span className="step-mark" style={{ color: col }}><Icon name={ic} spin={s.state === "busy"} /></span>
                  <div className="grow">
                    <div className="step-title"><span className="step-n">{s.n}</span>{s.title}{i === nextIdx && <span className="step-next">下一步</span>}</div>
                    <div className="step-why">{s.why}</div>
                    <div className="step-facts">{s.facts}</div>
                  </div>
                  <Btn size="sm" variant={i === nextIdx ? "primary" : "ghost"}
                    onClick={async () => {
                      if (s.onAction) return s.onAction();
                      if (s.n === 1 && p.site_status !== "ready" && p.site_status !== "building") await api.post(`/projects/${p.id}/site/build`);
                      if (s.n === 4 && done.length) {
                        // open the first finished experiment, baseline first, so every percentage has a stated reference
                        const latest = (cid: string) => rs.find((r) => r.config_id === cid);
                        const e = (exps.data ?? []).find((x) => x.items.length && x.items.every((it: any) => latest(it.config_id)?.status === "done"));
                        setSelectedRuns(e ? baselineFirst(e).map((it: any) => latest(it.config_id).id) : done.slice(0, 1).map((r) => r.id));
                      }
                      setPage(s.page);
                    }}>{s.action}</Btn>
                </div>
              );
            })}
          </div>
        </section>
        <aside className="col" style={{ gap: 26 }}>
          <section data-guide="hub-site">
            <div className="sec-title">站点<span className="soft">{site.name}</span></div>
            {site?.lat != null && <MapCanvas box={[Math.floor(site.lat - 7), Math.ceil(site.lat + 7), Math.floor(site.lon - 11), Math.ceil(site.lon + 11)]} marker={{ lat: site.lat, lon: site.lon }} height={240} showBathyLegend={false} />}
            {site?.lat != null && <div className="soft small" style={{ marginTop: 6 }}>{fmtLatLon(site.lat, site.lon)} · 水深 {site.depth ?? "?"} m</div>}
            {p.site_status === "ready" && <SeaSeason pid={p.id} lat={site?.lat ?? 50} />}
            {notes.length > 0 && <div className="reading" style={{ fontSize: 12.5, marginTop: 6 }}><ul>{notes.slice(0, 3).map((x, i) => <li key={i} className={x.warn ? "reading-warn" : undefined}>{x.text}</li>)}</ul></div>}
          </section>
          <section>
            <div className="sec-title">最近运行<span className="grow" /><a className="link small" onClick={() => setPage("experiments")}>全部</a></div>
            <div className="plain-list">
              {rs.slice(0, 5).map((r) => (
                <div key={r.id} className="row"><StatusBadge status={r.status} /><span className="grow ellipsis">{r.label}</span><span className="soft small num">{(r.created || "").slice(5, 16).replace("T", " ")}</span></div>
              ))}
              {!rs.length && <div className="soft small">还没有运行</div>}
            </div>
          </section>
          <section>
            <div className="sec-title">其他项目<span className="grow" /><Btn size="sm" icon="new-folder" onClick={onNew}>新建项目…</Btn><IconBtn icon="refresh" title="刷新项目列表" size="sm" onClick={() => refreshProjects()} /></div>
            <div className="plain-list">
              {projects.filter((x) => x.id !== p.id).map((x) => (
                <div key={x.id} className="row hover" onClick={() => openProject(x.id)}>
                  <span className="grow ellipsis" title={x.site?.name}>{x.name}</span>
                  <IconBtn icon="trash" title="移到回收站" danger size="sm" onClick={async (e) => { e.stopPropagation(); if (!(await ask(`将项目“${x.name}”移到回收站（workspace/trash）？可以从那里手动恢复。`, { danger: true, ok: "移到回收站" }))) return; await api.del(`/projects/${x.id}`); toast("已移到回收站", "ok"); refreshProjects(); }} />
                </div>
              ))}
              {projects.length <= 1 && <div className="soft small">没有其他项目</div>}
            </div>
          </section>
        </aside>
      </div>
    </div>
  );
}

/** Winter and summer temperature profiles from the observed climatology: is this sea stratified in summer? */
function SeaSeason({ pid, lat }: { pid: string; lat: number }) {
  const dark = useApp((s) => s.dark);
  const f = useAsync(() => api.get<any>(`/projects/${pid}/site/forcing`), [pid]);
  const woa = f.data?.woa;
  if (!woa?.temperature?.length || !woa.depth?.length) return null;
  const [win, sum] = lat >= 0 ? [1, 7] : [7, 1];  // February and August (or the southern-hemisphere opposites)
  const T = (m: number) => woa.temperature[m] as (number | null)[];
  const top = (m: number) => T(m).find((x) => x != null) as number, bot = (m: number) => [...T(m)].reverse().find((x) => x != null) as number;
  const dt = top(sum) - bot(sum);
  return (
    <>
      <Plot height={200} data={[[win, "冬季（2 月）"], [sum, "夏季（8 月）"]].map(([m, l], i) => ({ type: "scatter", mode: "lines+markers", x: T(m as number), y: woa.depth, name: l as string, line: { color: seriesColor(i === 0 ? 0 : 3, dark), width: 2 }, marker: { size: 4 } }))}
        layout={{ yaxis: { autorange: "reversed", title: { text: "深度 (m)" } }, xaxis: { title: { text: "水温 (°C，实测气候态 WOA23)" } }, legend: { orientation: "h", y: 1.12, x: 0 }, margin: { t: 26, b: 40, l: 50, r: 10 } }} />
      <p className="small" style={{ margin: "4px 0 0", lineHeight: 1.65 }}>{dt > 2 ? <>夏季表层比底层暖约 <b>{dt.toFixed(1)} °C</b>：这是一片季节性分层的海。冬季上下搅匀，夏季分成上暖下冷两层。</> : <>夏季表底温差只有约 <b>{dt.toFixed(1)} °C</b>：水浅、潮流强，全年基本上下搅匀。</>}</p>
    </>
  );
}

const EXAMPLES: { name: string; lat: number; lon: number; note: string }[] = [
  { name: "北海中部", lat: 56.0, lon: 3.0, note: "73 m，夏季强分层，模型参数的标定站点" },
  { name: "多格浜浅滩", lat: 54.7, lon: 2.0, note: "24 m，浅滩，全年较混合" },
  { name: "北海北部", lat: 59.33, lon: 1.28, note: "110 m，深水季节分层" },
  { name: "胶州湾口外", lat: 36.0, lon: 120.4, note: "17 m，暖温带、强潮、全年透混" },
];

function NewProject({ onClose, initial }: { onClose: () => void; initial?: { lat: number; lon: number; name?: string } | null }) {
  const { refreshProjects, openProject, setPage, toast } = useApp();
  const t = useAsync(() => api.get("/templates"), []);
  const designs: any[] = (t.data as any)?.designs ?? [];
  const hostNames: Record<string, string> = (t.data as any)?.hosts ?? { ersem: "ERSEM", ecosmo: "ECOSMO", ergom: "ERGOM" };
  const [step, setStep] = useState<1 | 2>(1);
  const [chosen, setChosen] = useState<string[]>(["baseline"]);
  const [hosts, setHosts] = useState<string[] | null>(null);
  const [showHosts, setShowHosts] = useState(false);
  const [showAdv, setShowAdv] = useState(false);
  const [name, setName] = useState("");
  const [loc, setLoc] = useState(initial ? { lat: initial.lat, lon: initial.lon, label: initial.name ?? "" } : { lat: 56.0, lon: 3.0, label: "北海中部" });
  const [mapKey, setMapKey] = useState(0);
  const [years, setYears] = useState<[number, number]>([2014, 2014]);
  const [offline, setOffline] = useState(false);
  const [busy, setBusy] = useState(false);
  const toggle = (arr: string[], x: string) => (arr.includes(x) ? arr.filter((y) => y !== x) : [...arr, x]);
  const advice = hostAdvice(loc.lat, loc.lon);
  // the lower-trophic model is picked for the user from the sea; host-comparison questions use all three
  const hs = hosts ?? (chosen.some((c) => c === "benthos" || c === "hosts") ? ["ersem", "ecosmo", "ergom"] : [offline ? "ersem" : advice.pick]);
  const runs = chosen.reduce((n, id) => {
    const d = designs.find((x) => x.id === id);
    if (!d) return n;
    if (d.hosts === "ersem" || d.hosts === "first") return n + (d.runs ?? 1);
    if (d.hosts === "multi") return hs.length >= 2 ? n + hs.length : n;
    return n + (d.runs_per_host ?? 1) * hs.length;
  }, 0);
  const needsMulti = chosen.includes("hosts") && hs.length < 2;
  const labelOf = (id: string) => designs.find((d) => d.id === id)?.label ?? id;
  const autoName = offline ? "北海北部（离线算例）" : `${loc.label || fmtLatLon(loc.lat, loc.lon, 1)}`;
  const create = async () => {
    setBusy(true);
    try {
      const body: any = { name: name || autoName, designs: chosen, hosts: hs, offline };
      if (!offline) {
        body.site = { kind: "generated", name: loc.label || fmtLatLon(loc.lat, loc.lon, 1), lat: loc.lat, lon: loc.lon, depth: null, forcing_years: years };
        body.simulation = years[0] === years[1] ? { mode: "repeat", repeat_year: years[1] } : { mode: "period", period: years, spinup_years: 2 };
      }
      const p = await api.post("/projects", body);
      await refreshProjects();
      await openProject(p.id);
      toast(offline ? "项目已创建（离线算例）" : "项目已创建，正在后台下载这片海的数据", "ok");
      onClose();
      setPage("home");
    } catch (e: any) { toast(String(e.message), "bad"); } finally { setBusy(false); }
  };
  return (
    <Modal title={step === 1 ? "新建项目 · 第 1 步：选一片海" : "新建项目 · 第 2 步：从哪些实验开始"} icon="new-folder" onClose={onClose} width={step === 1 ? 900 : 760} footer={step === 1 ? <>
      <span className="soft small grow">{offline ? "离线算例自带天气和剖面数据，不需要联网。" : "创建后会在后台下载这里的天气（ERA5）、水温盐度剖面（WOA23）和水深（ETOPO），约 1–3 分钟。"}</span>
      <Btn onClick={onClose}>取消</Btn>
      <Btn variant="primary" icon="arrow-right" onClick={() => setStep(2)}>下一步</Btn>
    </> : <>
      <span className="soft small grow">将生成 {runs} 个运行配置；创建后可以在“实验与运行”页随时增删、自建实验。</span>
      <Btn icon="arrow-left" onClick={() => setStep(1)}>上一步</Btn>
      <Btn variant="primary" icon={busy ? "loading" : "check"} spin={busy} disabled={busy || needsMulti} onClick={create}>创建项目</Btn>
    </>}>
      {step === 1 ? (
        <div className="col" style={{ gap: 10 }}>
          <div className="row wrap" style={{ gap: 6 }}>
            <span className="soft small">示例海区</span>
            {EXAMPLES.map((e) => <button key={e.name} className={`chip ${!offline && loc.lat === e.lat && loc.lon === e.lon ? "on" : ""}`} data-tip={e.note} onClick={() => { setOffline(false); setLoc({ lat: e.lat, lon: e.lon, label: e.name }); setMapKey((k) => k + 1); }}>{e.name}</button>)}
            <span className="grow" />
            <label className="row soft small" style={{ gap: 6, cursor: "pointer" }}><input type="checkbox" checked={offline} onChange={(e) => setOffline(e.target.checked)} />没有网络：用离线算例</label>
          </div>
          {offline
            ? <div className="soft" style={{ padding: "40px 0", lineHeight: 1.7 }}>使用 GOTM 官方算例（北海北部 59.33°N 1.28°E，110 m，1998 年）自带的天气与剖面，不需要下载任何数据，适合课堂演示或没有网络的时候。</div>
            : <SitePicker key={mapKey} lat={loc.lat} lon={loc.lon} onChange={(lat, lon, n) => setLoc({ lat, lon, label: n ?? "" })} height={400} />}
          {!offline && <div className="row wrap" style={{ gap: 12 }}>
            <span className="opt">站点名称<input className="input sm" value={loc.label} placeholder={fmtLatLon(loc.lat, loc.lon, 1)} onChange={(e) => setLoc({ ...loc, label: e.target.value })} style={{ width: 200 }} /></span>
            <a className="link small" onClick={() => setShowAdv(!showAdv)}>{showAdv ? "收起高级设置" : "高级设置：天气年份"}</a>
            {showAdv && <><span className="opt">天气年份<input className="input num sm" type="number" value={years[0]} onChange={(e) => setYears([+e.target.value, years[1]])} style={{ width: 70 }} />–<input className="input num sm" type="number" value={years[1]} onChange={(e) => setYears([years[0], +e.target.value])} style={{ width: 70 }} /></span>
              <span className="soft small">同一年：反复用这一年的天气直到稳态（适合对照实验）；不同年：按真实年份连续算（研究年际变化）。</span></>}
          </div>}
        </div>
      ) : (
        <div className="col" style={{ gap: 4 }}>
          <p className="soft small" style={{ margin: "0 0 6px", lineHeight: 1.65 }}>下面是内置的实验模板，每个会生成一组对照实验（一个基准，其余每个只改一处）。它们只是起点：创建以后可以在“食物网配置”改任何设置，在“实验与运行”自己组合对照、做参数扫描。什么都不选也可以，之后再加。</p>
          <div className="options">
            {designs.map((d) => (
              <label key={d.id} className={`option ${chosen.includes(d.id) ? "on" : ""}`}>
                <input type="checkbox" aria-label={d.label} checked={chosen.includes(d.id)} onChange={() => setChosen(toggle(chosen, d.id))} />
                <span><span className="t">{d.label}</span><span className="d">{d.question}　{d.description}</span>{d.ref && <span className="d soft" style={{ fontStyle: "italic" }}>方法参考：{d.ref}</span>}</span>
              </label>
            ))}
          </div>
          <div className="row wrap" style={{ gap: 8, marginTop: 12 }}>
            <span className="small">低营养级模型（<Term k="宿主" />）：<b>{hs.map((h) => hostNames[h]).join(" / ")}</b>{!hosts && <span className="soft">（{chosen.some((c) => c === "benthos" || c === "hosts") ? "比较宿主的模板需要三个都算" : "按这片海自动选择"}）</span>}</span>
            <a className="link small" onClick={() => setShowHosts(!showHosts)}>{showHosts ? "收起" : "更改"}</a>
          </div>
          {showHosts && <div className="host-list">
            {Object.entries(hostNames).sort(([a], [b]) => HOST_ORDER.indexOf(a) - HOST_ORDER.indexOf(b)).map(([k, n]) => (
              <label key={k} className="host-row">
                <Check checked={hs.includes(k)} onChange={() => setHosts(toggle(hs, k).length ? toggle(hs, k) : hs)} />
                <b>{n}</b>
                <span className="grow">{HOST_INFO[k]?.what}<span className="soft small">　原始率定海区：{HOST_INFO[k]?.tuned}</span></span>
                {!offline && advice.pick === k && <span className="tag">推荐</span>}
              </label>
            ))}
            <p className="soft small" style={{ margin: "6px 0 0", lineHeight: 1.65 }}>{!offline && advice.text}</p>
          </div>}
          {needsMulti && <div className="reading-warn small" style={{ marginTop: 6 }}>“宿主模型对比”需要至少两个低营养级模型。</div>}
          <div className="row" style={{ gap: 8, marginTop: 12 }}><span className="small">项目名称</span><input className="input sm grow" value={name} placeholder={autoName} onChange={(e) => setName(e.target.value)} /></div>
          <span className="soft small">已选：{chosen.map(labelOf).join("、") || "无"}</span>
        </div>
      )}
    </Modal>
  );
}

const HOST_ORDER = ["ersem", "ecosmo", "ergom"];

/** What each lower-trophic host is like, in one plain sentence, and where its parameters were tuned. */
const HOST_INFO: Record<string, { what: string; tuned: string }> = {
  ersem: { what: "过程最完整：4 类浮游植物、3 类浮游动物、细菌、碳酸盐系统和海底沉积物。", tuned: "西北欧陆架" },
  ecosmo: { what: "中等复杂度：2 类浮游植物、2 类浮游动物，计算速度快。", tuned: "北海和波罗的海" },
  ergom: { what: "结构精简：1 类浮游动物，擅长刻画缺氧、固氮蓝藻和富营养化。", tuned: "波罗的海" },
};

/** Which host to start with at a given place, and why (plain language). */
function hostAdvice(lat: number, lon: number): { pick: string; text: string } {
  const baltic = lat >= 53.5 && lat <= 66 && lon > 13 && lon <= 30;
  const nwes = lat >= 48 && lat <= 62.5 && lon >= -12 && lon <= 13;
  if (baltic) return { pick: "ergom", text: "当前站点位于波罗的海，ERGOM 的默认参数针对该海区率定，可优先选用。" };
  if (nwes) return { pick: "ersem", text: "当前站点位于西北欧陆架，三个宿主的默认参数及鱼类模块均在此海区率定。" };
  return { pick: "ersem", text: "该海区不在默认参数的原始率定范围内，建议优先选用过程最完整的 ERSEM；若关注缺氧或河口富营养化，可加选 ERGOM，并勾选“宿主模型对比”检验结论在不同宿主间的一致性。" };
}

