import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import { ask } from "../dialog";
import { api } from "../api";
import { MapCanvas } from "../components/MapCanvas";
import { Plot, colorscaleFor, seriesColor } from "../components/Plot";
import { SitePicker, siteNotes } from "../components/SitePicker";
import { Term } from "../components/Term";
import { Btn, Empty, Icon, Loading, Modal, Notice, Progress, Select, Seg, Split, StatusBadge, Tabs, cssVar, fmtLatLon, useAsync, HelpLink, PanelToggle } from "../components/ui";
import { clineDepth, eventLayer, extremeEvents, smoothDays } from "../components/annotate";
import { useApp } from "../store";

const MONTHS = ["1月", "2月", "3月", "4月", "5月", "6月", "7月", "8月", "9月", "10月", "11月", "12月"];
type Tab = "map" | "meteo" | "woa" | "grid";

export default function SitePage() {
  const { project, jobs, refreshProject } = useApp();
  const p = project!;
  const siteJob = Object.values(jobs).find((j) => j.project === p.id && j.kind === "site" && (j.status === "running" || j.status === "queued"));
  const forcing = useAsync(() => (p.site_status === "ready" ? api.get(`/projects/${p.id}/site/forcing`) : Promise.resolve(null)), [p.id, p.site_status]);
  const [tab, setTab] = useState<Tab>("map");
  const [edit, setEdit] = useState(false);
  const [moveTo, setMoveTo] = useState<{ lat: number; lon: number } | null>(null);
  const site = p.site_info || p.site;
  const kindLabel = { generated: "开放数据生成", gotm_case: "GOTM 官方算例", imported: "导入的 GOTM 设置" }[site.kind as string] ?? site.kind;

  return (
    <div className="page fill">
      <Split header={<>
      <div className="page-header">
        <div>
          <div className="row"><PanelToggle id="site" label="站点信息与模拟设置" /><div className="page-title">站点与物理</div><HelpLink chapter="02-water-column" title="一维水柱物理（学习库）" /></div>
          <div className="page-hint" data-guide="site-hint">这片海的天气、实测剖面和水深，以及水柱怎么分层、算多少年。先看右侧的天气和剖面，了解它一年里怎么冷暖、是否分层。</div>
        </div>
        <div className="page-actions">
          <StatusBadge status={siteJob ? "building" : p.site_status} />
          <Btn icon="edit" onClick={() => { setMoveTo(null); setEdit(true); }}>更换站点</Btn>
          <Btn icon="refresh" disabled={!!siteJob} onClick={async () => { if (p.site_status === "ready" && !(await ask("重新下载并生成站点的气象、气候态和地形数据？已有的运行结果不受影响，但之后的新运行会用新数据。", { ok: "重新构建" }))) return; await api.post(`/projects/${p.id}/site/build`); refreshProject(); }}>{p.site_status === "ready" ? "重新构建" : "构建站点"}</Btn>
        </div>
      </div>
      {siteJob && (
        <div className="panel panel-pad">
          <div className="row"><Icon name="loading" spin /><b className="grow">{siteJob.message || "准备中…"}</b><span className="soft num">{Math.round(siteJob.progress * 100)}%</span></div>
          <Progress value={siteJob.progress} style={{ marginTop: 8 }} />
          <div className="hint" style={{ marginTop: 6 }}>首次构建需要下载 ERA5 小时数据和 WOA23 月气候态剖面，约 1–4 分钟；之后使用缓存。</div>
        </div>
      )}
      {p.site_status === "error" && <Notice kind="danger">站点构建失败：{p.site_error}。请检查网络后重试，或改用离线演示站点。</Notice>}
      </>} id="site" label="站点信息与模拟设置" initial={360} min={300} max={480} side={
        <div className="split-scroll site-side">
          <div className="tree-head">站点<span className="actions"><PanelToggle id="site" label="站点信息与模拟设置" inPanel /></span></div>
          <section className="site-summary">
            <h2>{site.name}</h2>
            <div className="site-kind">{kindLabel}</div>
            <div className="site-facts">
              <div><span>位置</span><b className="num">{fmtLatLon(site.lat, site.lon, 2)}</b></div>
              <div><span>水深</span><b className="num">{site.depth ?? "?"} m</b></div>
              <div><span>气象年份</span><b className="num">{site.forcing_years?.join(" – ")}</b></div>
              {site.woa_cell && <div><span>WOA 格点</span><b className="num">{fmtLatLon(site.woa_cell[0], site.woa_cell[1], 1)}</b></div>}
            </div>
            {site.sources && <div className="kv small site-sources">
              {Object.entries(site.sources).map(([k, v]) => (
                <Fragment key={k}><span className="k">{{ meteo: "气象", profiles: "剖面", depth: "水深" }[k] ?? k}</span><span className="v">{String(v)}</span></Fragment>
              ))}
            </div>}
            {p.site.note && <p className="site-note">{p.site.note}</p>}
            {site.lat != null && <ul className="site-notes">{siteNotes(site.lat, site.lon, site.depth).map((x, i) => <li key={i} className={x.warn ? "warn" : undefined}><Icon name={x.warn ? "warning" : "info"} />{x.text}</li>)}</ul>}
          </section>
          <SimSettings />
        </div>
      }>
        <Tabs value={tab} onChange={setTab} tabs={[
          { id: "map", label: "位置", icon: "map" },
          { id: "meteo", label: "气象强迫", icon: "cloud", hidden: !forcing.data?.meteo },
          { id: "woa", label: "气候态剖面", icon: "layers", hidden: !forcing.data?.woa },
          { id: "grid", label: "垂向网格", icon: "list-flat" },
        ]} />
        {tab === "map" && <SiteMap lat={site.lat} lon={site.lon} onPick={(lat, lon) => { setMoveTo({ lat: +lat.toFixed(2), lon: +lon.toFixed(2) }); setEdit(true); }} />}
        {tab !== "map" && <div className="split-scroll" style={{ padding: "16px 20px" }}>
          {tab === "meteo" && (forcing.loading ? <Loading /> : forcing.data?.meteo ? <MeteoChart m={forcing.data.meteo} /> : <Empty icon="cloud" title="没有 ERA5 图表">该站点使用 GOTM 算例自带的强迫文件。</Empty>)}
          {tab === "woa" && forcing.data?.woa && <WoaView w={forcing.data.woa} depth={site.depth} />}
          {tab === "grid" && <GridView depth={site.depth ?? 80} nlev={p.simulation.nlev} />}
        </div>}
      </Split>
      {edit && <SiteEditor at={moveTo} onClose={() => { setEdit(false); setMoveTo(null); }} />}
    </div>
  );
}

/** The location map fills its pane: the latitude span stays fixed (±7°) and the longitude span
 *  follows the pane's shape, so a wide window shows more coastline instead of white margins. */
function SiteMap({ lat, lon, onPick }: { lat: number; lon: number; onPick: (lat: number, lon: number) => void }) {
  const ref = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState<[number, number] | null>(null);
  useEffect(() => {
    let t = 0;
    const measure = () => ref.current && setSize([ref.current.clientWidth, ref.current.clientHeight]);
    const ro = new ResizeObserver(() => { window.clearTimeout(t); t = window.setTimeout(measure, 120); });
    measure();
    if (ref.current) ro.observe(ref.current);
    return () => { window.clearTimeout(t); ro.disconnect(); };
  }, []);
  const LEGEND = 76; // padding, the bathymetry legend and the hint underneath the map
  let box: [number, number, number, number] | null = null;
  if (size) {
    const [w, h] = size, plotW = w - 64, plotH = Math.max(200, h - LEGEND - 34);
    const kx = Math.cos((lat * Math.PI) / 180);
    const half = Math.min(40, Math.max(6, (7 * plotW) / plotH / kx));
    box = [Math.floor(lat - 7), Math.ceil(lat + 7), Math.floor(lon - half), Math.ceil(lon + half)];
  }
  return (
    <div className="site-map" ref={ref}>
      {size && box && <MapCanvas box={box} marker={{ lat, lon }} height={Math.max(240, size[1] - LEGEND)} onPick={onPick} />}
      <div className="site-map-hint">鼠标悬停显示坐标与水深；点击地图上的其他位置，可以把站点移到那里。</div>
    </div>
  );
}

function SimSettings() {
  const { project, refreshProject, toast, setDirty: markDirty } = useApp();
  const p = project!;
  const [s, setS] = useState<any>(p.simulation);
  const [dirty, setDirty] = useState(false);
  // a background job refreshes the project object; only a different project (or a clean form) resets the edits
  useEffect(() => { setS(p.simulation); setDirty(false); }, [p.id]);
  useEffect(() => { if (!dirty) setS(p.simulation); }, [p.simulation]);
  useEffect(() => { markDirty("site-sim", dirty ? "站点页的模拟设置" : null); return () => markDirty("site-sim", null); }, [dirty]);
  const fy = (p.site_info || p.site).forcing_years || [2014, 2014];
  const total = s.mode === "repeat" ? (+s.years || 1) + (+s.spinup_years || 0) : (Math.min(s.period?.[1] ?? fy[1], fy[1]) - Math.max(s.period?.[0] ?? fy[0], fy[0]) + 1) + (+s.spinup_years || 0);
  const set = (k: string, v: any) => { setS({ ...s, [k]: v }); setDirty(true); };
  const save = async () => { await api.patch(`/projects/${p.id}`, { simulation: s }); setDirty(false); toast("模拟设置已保存（下次运行生效）", "ok"); refreshProject(); };
  // every field says in one plain line what it does to the simulation
  const HINT: Record<string, string> = {
    years: "预热之后真正拿来分析、画图的年数。",
    spinup_years: "开机的初始数字彼此不平衡，先空转这么多年再分析。鱼和底栖要 15–20 年才稳。",
    nlev: "水柱从海面到海底切成多少层；默认约 1 米一层。",
    dt: "每算一步前进多少秒；越小越稳但越慢。",
    relax_ts_days: "单根水柱没有海流送热，用它把温盐轻轻拉回实测背景；天数越大拉得越轻。",
    relax_nut_days: "同上，作用于营养盐；默认一年才轻扶一次，不干扰水华和耗氧。",
  };
  const field = (label: React.ReactNode, control: React.ReactNode, hint?: string, unit?: string) => (
    <div className="sf">
      <label className="sf-label">{label}</label>
      <div className="sf-control">{control}{unit !== undefined && <span className="unit">{unit}</span>}</div>
      {hint && <div className="hint">{hint}</div>}
    </div>
  );
  const num = (k: string, label: string, unit: string, opt?: any) => field(
    <Term k={label.replace(/^(温盐|营养盐) ?/, "")}>{label}</Term>,
    <input className="input num" type="number" value={s[k] ?? ""} onChange={(e) => set(k, e.target.value === "" ? null : +e.target.value)} {...opt} />,
    HINT[k], unit,
  );
  return (
    <div className="sim">
      <div className="tree-head">模拟设置<span className="actions"><span className="soft" style={{ textTransform: "none", letterSpacing: 0, fontWeight: 500 }}>共 {total} 个模拟年</span></span></div>

      <section className="sim-group">
        <h3>时间：算哪几年</h3>
        {field("气象驱动", <Seg value={s.mode} options={[["repeat", "重复同一年"], ["period", "真实年份"]]} onChange={(v) => set("mode", v)} />,
          s.mode === "repeat" ? "反复使用同一年的天气，直到模型稳定；适合做对照实验。" : "按真实年份逐年推进，用来研究年际变化，前几年作为预热。")}
        {s.mode === "repeat" ? <div className="sf-pair">{num("repeat_year", "强迫年", "年")}{num("years", "分析年数", "年", { min: 1 })}</div> : <>
          {field("时段", <span className="pair">
            <input className="input num" type="number" value={s.period?.[0] ?? fy[0]} onChange={(e) => set("period", [+e.target.value, s.period?.[1] ?? fy[1]])} />–
            <input className="input num" type="number" value={s.period?.[1] ?? fy[1]} onChange={(e) => set("period", [s.period?.[0] ?? fy[0], +e.target.value])} />
          </span>, undefined, "年")}
          {num("analysis_from", "分析起始", "年")}
        </>}
        {num("spinup_years", "预热", "年", { min: 0 })}
      </section>

      <section className="sim-group">
        <h3>网格：怎么切这根水柱</h3>
        <div className="sf-pair">{num("nlev", "垂向层数", "层", { min: 5 })}{num("dt", "时间步长", "s")}</div>
      </section>

      <section className="sim-group">
        <h3>补偿一维简化</h3>
        <p className="sim-lead">单根水柱没有海流和真实潮汐，下面几项替它们把温盐、营养盐和底层混合维持在合理范围。</p>
        <div className="sf-pair">{num("relax_ts_days", "温盐松弛", "天")}{num("relax_nut_days", "营养盐松弛", "天")}</div>
        {field("松弛营养盐", <Select value={s.relax_nutrients === false ? "0" : "1"} onChange={(v) => set("relax_nutrients", v === "1")}><option value="1">开（WOA23）</option><option value="0">关</option></Select>)}
        {field(<Term k="潮流混合" />, <Select value={String(s.tide_scale ?? 1)} onChange={(v) => set("tide_scale", +v)}>
          <option value="0">无潮（如地中海、波罗的海）</option><option value="0.5">弱</option><option value="1">中等（北海中部，默认）</option><option value="2">强（如东海、乔治浅滩）</option><option value="3">很强（大潮差海湾）</option>
        </Select>, "用周期性的水平压强梯度模拟 M2 潮流带来的底层湍流。潮流越强，浅水越容易全年混合、不形成分层。")}
      </section>

      <div className={`sim-save ${dirty ? "show" : ""}`}>
        <span className="grow">有未保存的修改，下次运行生效</span>
        <Btn onClick={() => { setS(p.simulation); setDirty(false); }}>撤销</Btn>
        <Btn variant="primary" icon="save" onClick={save}>保存</Btn>
      </div>
    </div>
  );
}

/** Charts on this page fill the window height (the tab area starts about 220 px from the top). */
const fillH = (min: number, offset = 240) => Math.max(min, (typeof window !== "undefined" ? window.innerHeight : 900) - offset);

function MeteoChart({ m }: { m: any }) {
  const dark = useApp((s) => s.dark);
  const panels: [string, string, string, number][] = [["airt", "2 m 气温", "°C", 9], ["swr", "向下短波辐射", "W m⁻²", 1], ["wind", "10 m 风速", "m s⁻¹", 0], ["cloud", "云量", "比例", 4]];
  const n = panels.length, gap = 0.035, h = (1 - gap * (n - 1)) / n;
  // daily values as a faint trace, the 30-day running mean on top: the season reads at a glance, the weather stays visible
  const data: any[] = [];
  const placers: ((px: [number, number]) => any[])[] = [];
  const yRanges: ([number, number] | undefined)[] = [];
  panels.forEach(([k, name, unit, ci], i) => {
    const ya = i ? `y${i + 1}` : "y", c = seriesColor(ci, dark);
    data.push({ x: m.date, y: m[k], name, type: "scatter", mode: "lines", line: { width: 1, color: c }, opacity: 0.35, xaxis: "x", yaxis: ya, hovertemplate: `%{x}<br>${name} %{y}<extra></extra>` });
    data.push({ x: m.date, y: smoothDays(m.date, m[k], 30), name: `${name}（30 天平均）`, type: "scatter", mode: "lines", line: { width: 2.2, color: c }, xaxis: "x", yaxis: ya, hoverinfo: "skip" });
    const evs = k === "airt" ? extremeEvents(m.date, m[k], "最热的一天", "最冷的一天", (d: string) => String(d).slice(0, 10))
      : k === "wind" ? extremeEvents(m.date, m[k], "风最大（风暴）", undefined, (d: string) => String(d).slice(0, 10))
      : k === "swr" ? extremeEvents(m.date, m[k], "日照最强", undefined, (d: string) => String(d).slice(0, 10)) : [];
    // each short panel gets head- and foot-room; labels go where they cover none of the daily or smoothed values
    const vals = (m[k] as (number | null)[]).filter((v) => v !== null && isFinite(v as number)) as number[];
    const lo = Math.min(...vals), hi = Math.max(...vals), r = hi - lo || 1;
    const yr: [number, number] = [lo - 0.45 * r, hi + 0.55 * r];
    const smooth = smoothDays(m.date, m[k], 30);
    const evList = evs.map((e) => ({ ...e, low: false }));
    const opts = { units: unit, yaxis: ya, digits: 3, series: [{ x: m.date, y: m[k] }, { x: m.date, y: smooth }], yRange: yr };
    // placed for the real size of this panel (a quarter of the plot height), daily and smoothed lines both as obstacles
    placers.push((px) => eventLayer(evList, { ...opts, px: [px[0], px[1] / n] }).annotations);
    const ev = eventLayer(evList, opts);
    if (ev.marker) data.push(ev.marker);
    yRanges[i] = yr;
  });
  const layout: any = { showlegend: false, margin: { l: 66, r: 20, t: 10, b: 36 }, xaxis: { anchor: `y${n}` }, hovermode: "x unified" };
  panels.forEach(([, name, unit], i) => {
    layout[i ? `yaxis${i + 1}` : "yaxis"] = { domain: [1 - (i + 1) * h - i * gap, 1 - i * gap - i * h], title: { text: `${name}<br><span style="font-size:10px">${unit}</span>` }, ...(yRanges[i] ? { range: yRanges[i] } : {}) };
  });
  return (
    <div className="col" style={{ gap: 8 }}>
      <div className="muted small">ERA5 逐日气象再分析数据（细线为逐日值，粗线为 30 天滑动平均）。风速决定表层风生混合强度，短波辐射与气温决定海面净热通量，共同控制水柱层化与春季水华的启动时间。</div>
      <Plot height={fillH(620, 200)} data={data} layout={(px: [number, number]) => ({ ...layout, annotations: placers.flatMap((f) => f(px)) })} />
    </div>
  );
}

const CLINE: Record<string, string> = { temperature: "温跃层", salinity: "盐跃层", nitrate: "营养跃层", phosphate: "营养跃层", silicate: "营养跃层", oxygen: "氧跃层" };
function WoaView({ w, depth }: { w: any; depth?: number }) {
  const dark = useApp((s) => s.dark);
  const [v, setV] = useState("temperature");
  const [mode, setMode] = useState<"section" | "profiles">("section");
  const meta: Record<string, [string, string, string]> = {
    temperature: ["温度", "°C", "temp"], salinity: ["盐度", "PSU", "salt"], nitrate: ["硝酸盐", "mmol N m⁻³", "N3_n"],
    phosphate: ["磷酸盐", "mmol P m⁻³", "N1_p"], silicate: ["硅酸盐", "mmol Si m⁻³", "N5_s"], oxygen: ["溶解氧", "mmol O₂ m⁻³", "O2_o"],
  };
  const z = useMemo(() => (w[v] ?? []).length ? w.depth.map((_: number, k: number) => w[v].map((prof: number[]) => prof[k])) : [], [w, v]);
  // per month: the depth where the profile changes fastest (thermocline, halocline, nutricline, oxycline)
  const cline = useMemo(() => (w[v] ?? []).map((prof: number[]) => clineDepth(w.depth, prof, v === "temperature" ? 0.03 : 0.08)), [w, v]);
  return (
    <div className="col" style={{ gap: 10 }}>
      <div className="row">
        <Select value={v} onChange={setV}>{Object.entries(meta).filter(([k]) => w[k]).map(([k, [l]]) => <option key={k} value={k}>{l}</option>)}</Select>
        <Seg value={mode} options={[["section", "月 × 深度", "symbol-color"], ["profiles", "逐月剖面", "graph-line"]]} onChange={setMode} />
        <span className="soft small grow">World Ocean Atlas 2023（WOA23）多年月平均气候态剖面，用于提供模型初始场及积分过程中的气候态松弛（补偿一维模型缺失的水平平流输运）。</span>
      </div>
      {mode === "section" ? (
        <Plot height={fillH(460)} data={[{ type: "heatmap", x: MONTHS, y: w.depth, z, colorscale: colorscaleFor(meta[v][2], dark), colorbar: { title: { text: meta[v][1], side: "right" }, thickness: 12, len: 0.9 }, hovertemplate: "%{x} %{y} m<br>%{z:.3f}<extra></extra>", zsmooth: "best" },
          { type: "contour", x: MONTHS, y: w.depth, z, showscale: false, contours: { coloring: "none", showlabels: true, labelfont: { size: 10, color: "#1b1b1b" } }, line: { color: "rgba(0,0,0,.35)", width: 0.8 }, hoverinfo: "skip" },
          ...(cline.some((x: number | null) => x !== null) ? [{ type: "scatter", mode: "lines+markers", x: MONTHS, y: cline, name: CLINE[v], connectgaps: false, line: { color: cssVar("--glow"), width: 2, dash: "dash" }, marker: { size: 6, color: cssVar("--glow") }, hovertemplate: `%{x} ${CLINE[v]} %{y:.0f} m<extra></extra>` }] : [])]}
          layout={{ yaxis: { range: [Math.max(...w.depth), 0], title: { text: "深度 (m)" } }, margin: { l: 60, r: 10, t: 40, b: 36 }, title: { text: `${meta[v][0]}（${meta[v][1]}）${cline.some((x: number | null) => x !== null) ? `　<span style="font-size:11px;color:${cssVar("--glow")}">┄ ${CLINE[v]}：上下变化最快的深度</span>` : ""}` }, showlegend: false,
            annotations: [] }} />
      ) : (
        <Plot height={fillH(460)} data={(w[v] ?? []).map((prof: number[], m: number) => ({
          x: prof, y: w.depth, type: "scatter", mode: "lines", name: MONTHS[m], line: { width: 1.6, color: `hsl(${220 - (Math.cos(((m - 1) / 12) * 2 * Math.PI) * 0.5 + 0.5) * 200}, 65%, ${dark ? 62 : 45}%)` },
        }))} layout={{ yaxis: { autorange: "reversed", title: { text: "深度 (m)" } }, xaxis: { title: { text: meta[v][1] } }, legend: { orientation: "v", x: 1.02, y: 1 }, margin: { r: 90 } }} />
      )}
    </div>
  );
}

function GridView({ depth, nlev }: { depth: number; nlev: number }) {
  const h = depth / nlev;
  const centers = Array.from({ length: nlev }, (_, i) => (i + 0.5) * h);
  return (
    <div className="col" style={{ gap: 10 }}>
      <div className="muted small">水柱从海面到海底等厚划分为 {nlev} 层（每层约 {h.toFixed(2)} m）。加密分层有助于分辨温跃层与次表层叶绿素最大值，但会相应增加计算耗时；一般陆架水柱每层 1 m 左右即可。</div>
      <Plot height={fillH(460)} data={[
        { type: "bar", orientation: "h", y: centers, x: centers.map(() => h), marker: { color: "rgba(10,102,194,.25)", line: { color: "rgba(10,102,194,.8)", width: 0.6 } }, width: centers.map(() => h * 0.92), hovertemplate: "层中心 %{y:.2f} m<br>厚度 %{x:.2f} m<extra></extra>" },
      ]} layout={{ yaxis: { autorange: "reversed", title: { text: "深度 (m)" }, range: [depth, 0] }, xaxis: { title: { text: "层厚 (m)" }, range: [0, h * 1.08] }, showlegend: false, bargap: 0 }} />
    </div>
  );
}

function SiteEditor({ onClose, at }: { onClose: () => void; at?: { lat: number; lon: number } | null }) {
  const { project, refreshProject, toast, me } = useApp();
  const server = me?.mode === "server";
  const p = project!;
  const [mode, setMode] = useState<"generated" | "case" | "import">("generated");
  const [upload, setUpload] = useState<{ busy: boolean; result: { path: string; name: string } | null; error: string }>({ busy: false, result: null, error: "" });
  const sendZip = async (file: File) => {
    setUpload({ busy: true, result: null, error: "" });
    try {
      const res = await fetch(`/api/imports?name=${encodeURIComponent(file.name)}`, { method: "POST", headers: { "Content-Type": "application/zip" }, body: file });
      const j = await res.json();
      if (!res.ok) throw new Error(j.detail ?? res.statusText);
      setUpload({ busy: false, result: j, error: "" });
    } catch (e: any) { setUpload({ busy: false, result: null, error: e.message }); }
  };
  const [s, setS] = useState<any>(at ? { ...p.site, kind: "generated", lat: at.lat, lon: at.lon, depth: null, name: fmtLatLon(at.lat, at.lon, 1) } : { ...p.site, kind: "generated" });
  const [path, setPath] = useState("");
  const save = async (site: any) => {
    if (!(await ask("更换站点会删除已下载的气象和剖面数据并重新下载；已有的运行结果会保留。继续吗？", { ok: "更换站点" }))) return;
    await api.patch(`/projects/${p.id}`, { site });
    await api.post(`/projects/${p.id}/site/build`);
    toast("站点已更新，正在重新构建", "ok");
    refreshProject();
    onClose();
  };
  return (
    <Modal title="更换站点" icon="location" onClose={onClose} width={980} footer={<>
      <Btn onClick={onClose}>取消</Btn>
      {mode === "generated" && <Btn variant="primary" icon="cloud-download" onClick={() => save({ ...s, kind: "generated" })}>用开放数据生成</Btn>}
      {mode === "case" && <Btn variant="primary" icon="plug" onClick={() => save({ kind: "gotm_case", case: "nns_annual", name: "北海北部 PROVESS 1998（离线算例）" })}>使用离线算例</Btn>}
      {mode === "import" && !server && <Btn variant="primary" icon="folder-opened" disabled={!path} onClick={() => save({ kind: "imported", path, name: path.split("/").pop() })}>导入目录</Btn>}
      {mode === "import" && server && <Btn variant="primary" icon="folder-opened" disabled={!upload.result} onClick={() => save({ kind: "imported", path: upload.result!.path, name: upload.result!.name })}>使用上传的设置</Btn>}
    </>}>
      <div className="col" style={{ gap: 12 }}>
        <Seg value={mode} options={[["generated", "任意海域（ERA5 + WOA23 + ETOPO）", "globe"], ["case", "离线算例", "plug"], ["import", "导入 GOTM 目录", "folder"]]} onChange={setMode} />
        {mode === "generated" && (
          <div style={{ display: "grid", gridTemplateColumns: "minmax(0,1fr) 240px", gap: 22 }}>
            <SitePicker lat={s.lat ?? 56} lon={s.lon ?? 3} onChange={(lat, lon, n) => setS({ ...s, lat, lon, depth: null, name: n ?? fmtLatLon(lat, lon, 1) })} height={360} />
            <div className="col" style={{ gap: 10 }}>
              <div className="field"><label>名称</label><input className="input" value={s.name ?? ""} onChange={(e) => setS({ ...s, name: e.target.value })} /></div>
              <div className="field"><label>水深 m（留空 = ETOPO）</label><input className="input num" type="number" value={s.depth ?? ""} onChange={(e) => setS({ ...s, depth: e.target.value ? +e.target.value : null })} /></div>
              <div className="field"><label>气象年份</label>
                <div className="row"><input className="input num" style={{ width: "100%" }} type="number" value={s.forcing_years?.[0] ?? 2014} onChange={(e) => setS({ ...s, forcing_years: [+e.target.value, s.forcing_years?.[1] ?? 2014] })} />–<input className="input num" style={{ width: "100%" }} type="number" value={s.forcing_years?.[1] ?? 2014} onChange={(e) => setS({ ...s, forcing_years: [s.forcing_years?.[0] ?? 2014, +e.target.value] })} /></div>
              </div>
              <div className="soft small" style={{ lineHeight: 1.6 }}>同一年：反复使用该年的气象做到稳态；不同年：真实年份序列。ERA5 可用 1940 年至今。</div>
            </div>
          </div>
        )}
        {mode === "case" && <Notice kind="plain">使用 GOTM 官方北海北部算例（PROVESS 1998，59.33°N 1.28°E，110 m）自带的气象与剖面，不需要联网。</Notice>}
        {mode === "import" && server && (
          <div className="col">
            <div className="field"><label>上传 GOTM 设置（zip 压缩包，里面要有 gotm.yaml，不超过 200 MB）</label>
              <input className="input" type="file" accept=".zip,application/zip" disabled={upload.busy} onChange={(e) => e.target.files?.[0] && sendZip(e.target.files[0])} /></div>
            {upload.busy && <Notice kind="plain" icon="loading">正在上传并检查压缩包…</Notice>}
            {upload.result && <Notice kind="info" icon="pass">已收到“{upload.result.name}”。点“使用上传的设置”替换站点。</Notice>}
            {upload.error && <Notice kind="danger" icon="error">{upload.error}</Notice>}
            <div className="soft small">在服务器上不能直接填写目录路径：把整个 GOTM 设置文件夹压缩成 zip 再上传，文件只保存在你自己的账号下。</div>
          </div>
        )}
        {mode === "import" && !server && (
          <div className="col">
            <div className="field"><label>GOTM 设置目录（需包含 gotm.yaml）</label><input className="input mono" value={path} onChange={(e) => setPath(e.target.value)} placeholder="/Users/…/ecosmo-e2e/testcases/central_north_sea" /></div>
          </div>
        )}
      </div>
    </Modal>
  );
}
