import { useEffect, useState } from "react";
import { ask } from "../dialog";
import { api, on } from "../api";
import { Btn, Check, Empty, Icon, IconBtn, Loading, Modal, Notice, Progress, Seg, Select, Split, StatusBadge, useAsync, HelpLink, PanelToggle } from "../components/ui";
import { HOST_LABEL, HTL_LABEL, useApp } from "../store";
import { PhaseMap } from "../components/PhaseMap";

export default function ExperimentsPage() {
  const { project, jobs, toast, setPage, setSelectedRuns, revision } = useApp();
  const p = project!;
  const exps = useAsync(() => api.get<any[]>(`/projects/${p.id}/experiments`), [p.id, revision]);
  const configs = useAsync(() => api.get<any[]>(`/projects/${p.id}/configs`), [p.id, revision]);
  const runs = useAsync(() => api.get<any[]>(`/projects/${p.id}/runs`), [p.id, revision]);
  const [sel, setSel] = useState<string>("");
  const [edit, setEdit] = useState<any | null>(null);
  const [file, setFile] = useState<{ rid: string; name: string } | null>(null);
  const [scan, setScan] = useState(false);
  const [creating, setCreating] = useState(false);
  useEffect(() => {
    const offs = [on("runs", () => runs.reload()), on("run", (e) => { if (e.project === p.id && ["done", "failed", "cancelled", "running"].includes(e.status)) runs.reload(); })];
    return () => offs.forEach((f) => f());
  }, [p.id]);
  useEffect(() => { if (exps.data && !sel) setSel(exps.data[0]?.id ?? "__all__"); }, [exps.data]);
  useEffect(() => { const h = (e: Event) => setSel((e as CustomEvent).detail); window.addEventListener("experiments-select", h); return () => window.removeEventListener("experiments-select", h); }, []);
  const jobFor = (rid: string) => Object.values(jobs).find((j) => j.run_id === rid);
  const statusOf = (r: any) => jobFor(r.id)?.status ?? r.status;
  const latest = (cid: string) => runs.data?.find((r) => r.config_id === cid);
  const analyze = (ids: string[]) => { setSelectedRuns(ids); setPage("results"); };
  const start = async (e: any, only?: string[]) => {
    try { const rs = await api.post<any[]>(`/projects/${p.id}/experiments/${e.id}/run`, only ? { only } : {}); toast(`已提交 ${rs.length} 次运行`, "ok"); runs.reload(); }
    catch (err: any) { toast(err.message, "bad"); if (/站点/.test(err.message)) setPage("site"); }
  };
  const exp = exps.data?.find((e) => e.id === sel);

  return (
    <div className="page fill">
      <Split header={
      <div className="page-header">
        <div>
          <div className="row"><PanelToggle id="exps" label="实验列表" /><div className="page-title">实验与运行</div><HelpLink chapter="13-designs" title="对照实验怎么设计、怎么读（学习库）" /></div>
          <div className="page-hint">一组实验 = 一个基准 + 若干个只改了一处的配置。同一片海、同样的天气，差别只能来自那一处改动。</div>
        </div>
        <div className="page-actions">
          {p.site_status !== "ready" && <span className="badge warn"><Icon name="warning" />站点未就绪</span>}
          <Btn icon="settings" onClick={() => setScan(true)}>参数扫描…</Btn>
          <Btn icon="add" data-guide="new-exp" onClick={() => setCreating(true)}>新实验…</Btn>
        </div>
      </div>
      } id="exps" label="实验列表" initial={300} side={
        <>
          <div className="tree-head">实验<span className="actions"><IconBtn icon="refresh" title="刷新" size="sm" onClick={() => { exps.reload(); runs.reload(); }} /><PanelToggle id="exps" label="实验列表" inPanel /></span></div>
          <div className="split-scroll">
            {(exps.data ?? []).map((e) => {
              const st = e.items.map((it: any) => { const r = latest(it.config_id); return r ? statusOf(r) : "none"; });
              const done = st.filter((s: string) => s === "done").length, active = st.filter((s: string) => s === "running" || s === "queued").length, failed = st.filter((s: string) => s === "failed").length;
              return (
                <div key={e.id} className={`tree-item flat ${sel === e.id ? "active" : ""}`} onClick={() => setSel(e.id)} style={{ alignItems: "flex-start", paddingTop: 8, paddingBottom: 8 }}>
                  <Icon name={active ? "loading" : done === e.items.length ? "pass-filled" : "beaker"} spin={active > 0} style={{ marginTop: 2, color: active ? "var(--accent)" : done === e.items.length ? "var(--ok)" : undefined }} />
                  <div className="grow">
                    <div style={{ fontWeight: 500, lineHeight: 1.35 }}>{e.name}</div>
                    <div className="meta" style={{ marginTop: 3 }}>{done}/{e.items.length} 完成{active ? ` · ${active} 进行中` : ""}{failed ? ` · ${failed} 失败` : ""}</div>
                    <div style={{ display: "flex", gap: 2, marginTop: 5 }}>
                      {st.map((s: string, i: number) => <span key={i} style={{ flex: 1, height: 3, borderRadius: 2, background: s === "done" ? "var(--ok)" : s === "failed" ? "var(--danger)" : s === "running" || s === "queued" ? "var(--accent)" : "var(--border)" }} />)}
                    </div>
                  </div>
                </div>
              );
            })}
            <div style={{ borderTop: "1px solid var(--border)", marginTop: 6 }} />
            <div className={`tree-item flat ${sel === "__all__" ? "active" : ""}`} onClick={() => setSel("__all__")}>
              <Icon name="history" /><div className="grow">全部运行记录</div><span className="meta">{runs.data?.length ?? 0}</span>
            </div>
          </div>
        </>
      }>
        {sel === "__all__" ? <AllRuns runs={runs.data ?? []} jobFor={jobFor} analyze={analyze} onFile={setFile} reload={runs.reload} pid={p.id} />
          : exp ? <ExperimentView exp={exp} configs={configs.data ?? []} latest={latest} statusOf={statusOf} jobFor={jobFor}
              onRun={(only) => start(exp, only)} onAnalyze={analyze} onEdit={() => setEdit(exp)} onFile={setFile} />
          : exps.loading ? <Loading /> : <Empty icon="beaker" title="还没有实验" action={<Btn icon="add" onClick={() => setCreating(true)}>新实验…</Btn>} />}
      </Split>
      {edit && <ExpEditor exp={edit} configs={configs.data ?? []} onClose={() => setEdit(null)} onSaved={() => { setEdit(null); exps.reload(); }} />}
      {file && <FileViewer pid={p.id} rid={file.rid} name={file.name} onClose={() => setFile(null)} />}
      {creating && <NewExperiment configs={configs.data ?? []} exps={exps.data ?? []} onScan={() => { setCreating(false); setScan(true); }} onPick={() => { setCreating(false); setEdit({ name: "新实验", description: "", items: [] }); }}
        onClose={() => setCreating(false)} onCreated={(eid) => { setCreating(false); exps.reload(); configs.reload(); runs.reload(); if (eid) setSel(eid); }} />}
      {scan && <ScanModal configs={configs.data ?? []} onClose={() => setScan(false)} onCreated={(e) => { setScan(false); exps.reload(); configs.reload(); setSel(e.id); runs.reload(); }} />}
    </div>
  );
}

// ------------------------------------------------------------- one experiment
const SHORT: Record<string, string> = { macrobenthos: "大型底栖", fish1: "鱼 1", fish2: "鱼 2" };
type Change = { kind: "add" | "remove" | "change"; text: string; minor?: boolean };
const fmt = (v: any) => (typeof v === "number" ? +v.toPrecision(4) : String(v));

/** What a configuration changes relative to the baseline, in words a beginner can read.
 *  Settings the app adjusts automatically alongside a change (closure terms) are marked minor. */
export function specDiff(base: any, spec: any): Change[] {
  if (!base || !spec) return [];
  const out: Change[] = [];
  const bh = base.htl ?? {}, h = spec.htl ?? {};
  if (base.host !== spec.host) out.push({ kind: "change", text: `宿主 ${HOST_LABEL[base.host] ?? base.host} → ${HOST_LABEL[spec.host] ?? spec.host}` });
  const groups = (x: any) => (x?.kind === "e2e" ? Object.keys(SHORT).filter((g) => x.e2e?.[g]) : []);
  if (bh.kind !== h.kind && !(bh.kind !== "mizer" && h.kind !== "mizer")) out.push({ kind: "change", text: `高营养级 ${HTL_LABEL[bh.kind]} → ${HTL_LABEL[h.kind]}` });
  else {
    const a = groups(bh), b = groups(h);
    for (const g of b) if (!a.includes(g)) out.push({ kind: "add", text: SHORT[g] });
    for (const g of a) if (!b.includes(g)) out.push({ kind: "remove", text: SHORT[g] });
  }
  if (bh.kind === "mizer" && h.kind === "mizer" && (bh.mizer?.feedback !== false) !== (h.mizer?.feedback !== false))
    out.push({ kind: "change", text: h.mizer?.feedback !== false ? "单向 → 双向耦合" : "双向 → 单向耦合" });
  if (bh.kind === "e2e" && h.kind === "e2e") {
    for (const k of ["engine", "corrected"]) if (bh.e2e?.[k] !== h.e2e?.[k]) out.push({ kind: "change", text: `E2E ${k} ${fmt(bh.e2e?.[k])} → ${fmt(h.e2e?.[k])}` });
    const gs = new Set([...Object.keys(bh.e2e?.params ?? {}), ...Object.keys(h.e2e?.params ?? {})]);
    for (const g of gs) {
      const pa = bh.e2e?.params?.[g] ?? {}, pb = h.e2e?.params?.[g] ?? {};
      for (const k of new Set([...Object.keys(pa), ...Object.keys(pb)])) if (pa[k] !== pb[k]) out.push({ kind: "change", text: `${g}.${k} ${pa[k] === undefined ? "默认" : fmt(pa[k])} → ${pb[k] === undefined ? "默认" : fmt(pb[k])}` });
    }
  }
  if (bh.kind === "mizer" && h.kind === "mizer") {
    const pa = bh.mizer?.params ?? {}, pb = h.mizer?.params ?? {};
    for (const k of new Set([...Object.keys(pa), ...Object.keys(pb)])) if (pa[k] !== pb[k]) out.push({ kind: "change", text: `MIZER ${k} ${pa[k] === undefined ? "默认" : fmt(pa[k])} → ${pb[k] === undefined ? "默认" : fmt(pb[k])}` });
  }
  const structural = out.length > 0;
  const bl = base.ltl ?? {}, l = spec.ltl ?? {};
  if (bl.zoo_mortality_factor !== l.zoo_mortality_factor) out.push({ kind: "change", text: `浮游动物死亡率 ×${fmt(bl.zoo_mortality_factor)} → ×${fmt(l.zoo_mortality_factor)}`, minor: structural });
  if (bl.z4_cannibalism !== l.z4_cannibalism) out.push({ kind: l.z4_cannibalism ? "add" : "remove", text: "Z4 同类相食项", minor: structural });
  if (bl.z4_basal_mortality !== l.z4_basal_mortality) out.push({ kind: l.z4_basal_mortality ? "add" : "remove", text: "Z4 基础死亡项", minor: structural });
  const ov = (x: any) => Object.fromEntries((x.overrides ?? []).map((o: any) => [o.path, o.value]));
  const oa = ov(base), ob = ov(spec);
  for (const k of new Set([...Object.keys(oa), ...Object.keys(ob)])) if (oa[k] !== ob[k]) out.push({ kind: "change", text: `${k.split("/").slice(-1)[0]} ${oa[k] === undefined ? "默认" : fmt(oa[k])} → ${ob[k] === undefined ? "默认" : fmt(ob[k])}` });
  return out;
}

function ExperimentView({ exp, configs, latest, statusOf, jobFor, onRun, onAnalyze, onEdit, onFile }: {
  exp: any; configs: any[]; latest: (cid: string) => any; statusOf: (r: any) => string; jobFor: (rid: string) => any;
  onRun: (only?: string[]) => void; onAnalyze: (ids: string[]) => void; onEdit: () => void; onFile: (f: { rid: string; name: string }) => void;
}) {
  const items = baselineFirst(exp);
  // without a stated baseline the first item is the reference, as the ladder below marks it
  const baseCfg = configs.find((c) => c.id === (exp.baseline || items[0]?.config_id));
  const st = items.map((it: any) => { const r = latest(it.config_id); return r ? statusOf(r) : "none"; });
  const n = items.length, done = st.filter((s: string) => s === "done").length, active = st.filter((s: string) => s === "running" || s === "queued").length, failed = st.filter((s: string) => s === "failed").length;
  // once every item has a finished run, the next step is reading the results, not re-running
  const allDone = n > 0 && done === n, anyDone = done > 0;
  const lastRun = items.map((it: any) => latest(it.config_id)?.created).filter(Boolean).sort().pop();
  const compare = () => onAnalyze(items.map((it: any) => latest(it.config_id)).filter((r: any) => r?.status === "done").map((r: any) => r.id));
  const runAll = async () => {
    // configurations shared with other experiments may already have a finished run: start only the rest
    const todo = items.filter((it: any) => latest(it.config_id)?.status !== "done").map((it: any) => it.config_id);
    if (!allDone) onRun(todo.length < n ? todo : undefined);
    else if (await ask(`这组实验的 ${n} 个配置都已经算完。再全部运行一遍会新增一批运行记录（旧的保留），确定吗？`, { ok: "重新运行" })) onRun();
  };
  const next = allDone ? <>全部算完。点<b>对比结果</b>，看每个配置相对基准变了多少、为什么。</>
    : active ? <>正在计算 {active} 个配置，算完会自动更新。下方状态栏也能看到进度。</>
    : failed ? <>{failed} 个配置运行失败，看该行的日志找原因，修好后可以单独重跑。</>
    : anyDone ? <>还有 {n - done} 个配置没算。点<b>运行其余配置</b>，已经算过的不会重算。</>
    : <>还没有运行。点<b>全部运行</b>，所有配置会并行计算。</>;

  return (
    <div className="split-scroll">
      <div className="xp">
        <header className="xp-head">
          <div className="grow">
            <h2>{exp.name}</h2>
            {exp.description && <p>{exp.description}</p>}
            {exp.paper && <p className="xp-cite">{exp.paper}</p>}
          </div>
          <div className="xp-actions">
            <Btn icon="edit" onClick={onEdit}>编辑</Btn>
            {allDone ? <>
              <Btn icon="run-all" onClick={runAll}>重新运行</Btn>
              <Btn variant="primary" icon="graph-line" data-guide="exp-compare-ready" onClick={compare}>对比结果</Btn>
            </> : <>
              <Btn icon="graph-line" disabled={!anyDone} onClick={compare}>对比结果</Btn>
              <Btn variant="primary" icon="run-all" data-guide="exp-run" onClick={runAll}>{anyDone ? "运行其余配置" : "全部运行"}</Btn>
            </>}
          </div>
        </header>

        <div className="xp-progress">
          <div className="xp-bar">{st.map((s: string, i: number) => <i key={i} className={s} />)}</div>
          <span><b>{done}</b> / {n} 已算完{active ? ` · ${active} 进行中` : ""}{failed ? ` · ${failed} 失败` : ""}{lastRun ? ` · 最近一次 ${lastRun.slice(5, 16).replace("T", " ")}` : ""}</span>
        </div>

        <section className="xp-section">
          <h3>{n > 1 ? "只差一处" : "配置"}</h3>
          <p className="xp-lead">{n > 1 ? "每个配置和基准只差右边标出的那一处，同一片海、同样的天气，所以结果里的差别只能来自它。" : "这组实验只有一个配置，它是其他实验的参照。"}</p>
          <div className="xp-ladder" data-guide="exp-table">
            {items.map((it: any, i: number) => {
              const c = configs.find((x) => x.id === it.config_id);
              const isBase = it.config_id === exp.baseline || (!exp.baseline && i === 0);
              const r = latest(it.config_id), j = r && jobFor(r.id), s = r ? statusOf(r) : null;
              const diff = isBase ? [] : specDiff(baseCfg?.spec, c?.spec);
              return (
                <div key={it.config_id} className={`xp-row ${isBase ? "base" : ""}`}>
                  <div className="xp-mark">{isBase ? <span className="xp-pill">基准</span> : <span className="xp-num">{i}</span>}</div>
                  <div className="xp-name">
                    <div className="t">{it.label}</div>
                    {c?.description && <div className="d">{c.description}</div>}
                  </div>
                  <div className="xp-diff">
                    {!c ? <span className="danger-text">配置已删除</span>
                      : isBase ? <span className="xp-comp">{HOST_LABEL[c.spec.host]} · {HTL_LABEL[c.spec.htl.kind]}{c.spec.htl.kind === "e2e" ? `（${Object.keys(SHORT).filter((g) => c.spec.htl.e2e?.[g]).map((g) => SHORT[g]).join("、") || "无类群"}）` : c.spec.htl.kind === "mizer" ? (c.spec.htl.mizer?.feedback === false ? "（单向）" : "（双向）") : ""}</span>
                      : !diff.length ? <span className="soft">和基准相同</span>
                      : diff.map((d, k) => <span key={k} className={`xp-chg ${d.kind} ${d.minor ? "minor" : ""}`} data-tip={d.minor ? "随上面的改动自动调整，避免重复计算" : undefined}>{d.kind === "add" ? "+ " : d.kind === "remove" ? "− " : ""}{d.text}</span>)}
                  </div>
                  <div className="xp-status">
                    {!r ? <span className="soft">未运行</span> : <>
                      <div className="row"><StatusBadge status={s!} /><span className="soft small num">{(r.created || "").slice(5, 16).replace("T", " ")}{r.elapsed ? ` · ${r.elapsed}s` : ""}</span></div>
                      {(s === "running" || s === "queued") && <div className="row"><Progress value={j?.progress ?? 0} style={{ flex: 1 }} /><span className="soft small num">{Math.round((j?.progress ?? 0) * 100)}%</span></div>}
                      {s === "failed" && <div className="danger-text small ellipsis" title={r.error ?? j?.error}>{String(r.error ?? j?.error ?? "").split("\n")[0]}</div>}
                    </>}
                  </div>
                  <div className="xp-acts">
                    <IconBtn icon="play" title="只运行这个配置" onClick={() => onRun([it.config_id])} />
                    <IconBtn icon="graph-line" title="分析这次运行" disabled={r?.status !== "done"} onClick={() => onAnalyze([r.id])} />
                    <IconBtn icon="output" title="查看日志" disabled={!r} onClick={() => onFile({ rid: r.id, name: "gotm.log" })} />
                  </div>
                </div>
              );
            })}
          </div>
          <div className="xp-next"><Icon name={allDone ? "pass" : active ? "loading" : failed ? "warning" : "info"} spin={!allDone && active > 0} /><span>{next}</span></div>
        </section>

        {exp.scan2d && allDone && (
          <section className="xp-section"><PhaseMap exp={exp} runs={exp.items.map((it: any) => ({ item: it, run: latest(it.config_id) }))} /></section>
        )}
      </div>
    </div>
  );
}

// ------------------------------------------------------------- new experiment
type Treat = { name: string; desc: string; spec: any };
const GROUP: Record<string, string> = { macrobenthos: "大型底栖", fish1: "鱼 1（中上层，吃浮游动物）", fish2: "鱼 2（贴底，吃底栖和小鱼）" };

/** Rules the built-in templates follow when fish are added, so a hand-made comparison stays consistent. */
function withHtl(spec: any, htl: any): any {
  const s = structuredClone(spec);
  s.htl = { ...s.htl, ...htl, e2e: { ...s.htl.e2e, ...(htl.e2e ?? {}) }, mizer: { ...s.htl.mizer, ...(htl.mizer ?? {}) } };
  const fish = s.htl.kind === "e2e" ? s.htl.e2e.fish1 || s.htl.e2e.fish2 || s.htl.e2e.macrobenthos : s.htl.kind === "mizer";
  // ECOSMO's zooplankton closure is lowered when fish are coupled (as in the templates)
  if (s.host === "ecosmo") s.ltl.zoo_mortality_factor = fish && s.htl.kind === "e2e" ? 0.8 : 1.0;
  // two-way MIZER fish replace the mesozooplankton closure terms; leaving them on would count predation twice
  const twoWay = s.htl.kind === "mizer" && s.htl.mizer.feedback !== false;
  s.ltl.z4_cannibalism = !twoWay;
  s.ltl.z4_basal_mortality = !twoWay;
  return s;
}

function treatments(kind: string, base: any, hostSel: string[]): Treat[] {
  if (!base) return [];
  const sp = base.spec, h = sp.htl;
  const out: Treat[] = [];
  if (kind === "biota") {
    if (h.kind === "none") {
      out.push({ name: "加入大型底栖", desc: "只加入海底的大型底栖动物", spec: withHtl(sp, { kind: "e2e", e2e: { macrobenthos: true, fish1: false, fish2: false } }) });
      out.push({ name: "加入鱼", desc: "只加入两类鱼，没有底栖", spec: withHtl(sp, { kind: "e2e", e2e: { macrobenthos: false, fish1: true, fish2: true } }) });
      out.push({ name: "加入鱼和底栖", desc: "两类鱼和大型底栖都加入", spec: withHtl(sp, { kind: "e2e", e2e: { macrobenthos: true, fish1: true, fish2: true } }) });
    } else if (h.kind === "e2e") {
      for (const g of Object.keys(GROUP)) {
        const on = !!h.e2e[g];
        out.push({ name: `${on ? "拿掉" : "加入"}${GROUP[g].split("（")[0]}`, desc: `${on ? "拿掉" : "加入"}${GROUP[g]}，其余不变`, spec: withHtl(sp, { e2e: { [g]: !on } }) });
      }
    } else if (h.kind === "mizer") {
      out.push({ name: "拿掉鱼", desc: "去掉粒径谱鱼类群落，只剩低营养级", spec: withHtl(sp, { kind: "none" }) });
    }
  } else if (kind === "feedback" && h.kind === "mizer") {
    const fb = h.mizer.feedback !== false;
    out.push({ name: fb ? "改成单向耦合" : "改成双向耦合", desc: fb ? "鱼吃饵料长大，但吃掉的饵料不从水里扣除，呼吸排泄也不还回水里" : "鱼吃多少就从水里扣多少，呼吸排泄还回水里；同时去掉浮游动物原来代替鱼的经验死亡项", spec: withHtl(sp, { mizer: { feedback: !fb } }) });
  } else if (kind === "host") {
    for (const k of hostSel) out.push({ name: `换成 ${HOST_LABEL[k]}`, desc: `低营养级模型换成 ${HOST_LABEL[k]}，高营养级设置不变`, spec: withHtl({ ...structuredClone(sp), host: k }, {}) });
  } else if (kind === "htl") {
    if (h.kind !== "none") out.push({ name: "不要鱼和底栖", desc: "去掉高营养级，只剩低营养级", spec: withHtl(sp, { kind: "none" }) });
    if (h.kind !== "e2e") out.push({ name: "换成功能群（E2E）", desc: "按“吃什么、住哪里”分组的两类鱼和大型底栖", spec: withHtl(sp, { kind: "e2e", e2e: { macrobenthos: true, fish1: true, fish2: true } }) });
    if (h.kind !== "mizer") out.push({ name: "换成粒径谱（MIZER，双向）", desc: "所有鱼按体重排成连续的 100 档，双向耦合", spec: withHtl(sp, { kind: "mizer", mizer: { feedback: true } }) });
  }
  return out;
}

function NewExperiment({ configs, exps, onClose, onCreated, onScan, onPick }: { configs: any[]; exps: any[]; onClose: () => void; onCreated: (eid?: string) => void; onScan: () => void; onPick: () => void }) {
  const { project, toast } = useApp();
  const [mode, setMode] = useState<"one" | "template">("one");
  const [bid, setBid] = useState(configs[0]?.id ?? "");
  const base = configs.find((c) => c.id === bid);
  const [kind, setKind] = useState("biota");
  const [hostSel, setHostSel] = useState<string[]>([]);
  const all = treatments(kind, base, hostSel);
  const [off, setOff] = useState<string[]>([]);
  const chosen = all.filter((t) => !off.includes(t.name));
  const t = useAsync(() => api.get<any>("/templates"), []);
  const have = new Set(exps.map((e) => e.design).filter(Boolean));
  const [tpl, setTpl] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const KINDS: [string, string][] = [["biota", "加入或拿掉某类生物"], ["feedback", "鱼对饵料的反馈（单向 / 双向）"], ["host", "换低营养级模型（宿主）"], ["htl", "换鱼类模型（功能群 / 粒径谱）"]];
  const create = async () => {
    setBusy(true);
    try {
      if (mode === "template") {
        // the host-comparison templates need all three lower-trophic models; the others use the project's
        const multi: string[] = tpl.filter((d) => d === "benthos" || d === "hosts"), rest = tpl.filter((d) => !multi.includes(d));
        const made = [
          ...(rest.length ? await api.post<any[]>(`/projects/${project!.id}/designs`, { designs: rest, start: false }) : []),
          ...(multi.length ? await api.post<any[]>(`/projects/${project!.id}/designs`, { designs: multi, hosts: ["ersem", "ecosmo", "ergom"], start: false }) : []),
        ];
        toast(`已添加 ${made.length} 组实验`, "ok");
        onCreated(made[0]?.id);
      } else {
        const ids: string[] = [];
        for (const tr of chosen) {
          const c = await api.post<any>(`/projects/${project!.id}/configs`, { name: `${base.name}：${tr.name}`, description: `${tr.desc}（相对“${base.name}”只改这一处）`, spec: tr.spec, origin: `由“${base.name}”只改一处生成` });
          ids.push(c.id);
        }
        const kl = KINDS.find(([k]) => k === kind)![1];
        const e = await api.post<any>(`/projects/${project!.id}/experiments`, {
          name: `${base.name} · ${kl.split("（")[0]}`, description: `基准是“${base.name}”。其余每个配置只改一处：${chosen.map((x) => x.name).join("、")}。`,
          paper: "", design: "custom", host: base.spec.host, baseline: base.id,
          items: [{ config_id: base.id, label: base.name }, ...chosen.map((x, i) => ({ config_id: ids[i], label: `${base.name}：${x.name}` }))],
        });
        toast("实验已创建", "ok");
        onCreated(e.id);
      }
    } catch (err: any) { toast(String(err.message), "bad"); } finally { setBusy(false); }
  };
  return (
    <Modal title="新实验" icon="beaker" onClose={onClose} width={720} footer={<>
      <a className="link small" onClick={onPick}>直接挑选已有配置组成实验…</a>
      <span className="grow" />
      <Btn onClick={onClose}>取消</Btn>
      <Btn variant="primary" icon={busy ? "loading" : "check"} spin={busy} disabled={busy || (mode === "one" ? !base || !chosen.length : !tpl.length)} onClick={create}>
        {mode === "one" ? `创建实验（${chosen.length + 1} 个配置）` : `添加 ${tpl.length} 组实验`}
      </Btn>
    </>}>
      <div className="col" style={{ gap: 12 }} data-guide="new-exp-modal">
        <Seg value={mode} onChange={setMode} options={[["one", "基准 + 只改一处"], ["template", "从模板开始"]]} />
        {mode === "one" ? (
          <div className="form" style={{ gridTemplateColumns: "110px minmax(0,1fr)" }}>
            <span className="label">基准</span>
            <span className="control"><Select value={bid} onChange={(v) => { setBid(v); setOff([]); }}>{configs.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</Select></span>
            <span /><span className="hint">其余配置都和它比较，所有百分比都相对它计算。{base && <>当前：{HOST_LABEL[base.spec.host]} · {HTL_LABEL[base.spec.htl.kind]}{base.spec.htl.kind === "mizer" ? (base.spec.htl.mizer.feedback === false ? "（单向）" : "（双向）") : ""}</>}</span>
            <span className="label">只改哪一处</span>
            <span className="control"><Select value={kind} onChange={(v) => { setKind(v); setOff([]); }}>{KINDS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</Select></span>
            {kind === "host" && <><span className="label">换成</span><span className="control row" style={{ gap: 14 }}>{Object.keys(HOST_LABEL).filter((h) => h !== base?.spec.host).map((h) => <Check key={h} checked={hostSel.includes(h)} onChange={(v) => setHostSel(v ? [...hostSel, h] : hostSel.filter((x) => x !== h))}>{HOST_LABEL[h]}</Check>)}</span></>}
            <span className="label">生成的对照</span>
            <span className="control col" style={{ gap: 4, alignItems: "stretch" }}>
              {!all.length ? <span className="soft small">{kind === "feedback" ? "基准里没有粒径谱鱼类，没有反馈可改。先选一个含 MIZER 的基准。" : kind === "host" ? "勾选要换成的模型。" : "这个基准没有可改的项。"}</span>
                : all.map((tr) => <Check key={tr.name} checked={!off.includes(tr.name)} onChange={(v) => setOff(v ? off.filter((x) => x !== tr.name) : [...off, tr.name])}><b>{tr.name}</b><span className="soft small">　{tr.desc}</span></Check>)}
            </span>
            <span /><span className="hint">要把某个参数取几档（例如死亡率 ×0.5…×1.5），或两个参数组合成相图，用<a className="link" onClick={onScan}>参数扫描…</a>。</span>
          </div>
        ) : (
          <div className="options">
            {((t.data as any)?.designs ?? []).map((d: any) => (
              <label key={d.id} className={`option ${tpl.includes(d.id) ? "on" : ""}`} style={have.has(d.id) ? { opacity: 0.55 } : undefined}>
                <input type="checkbox" disabled={have.has(d.id)} checked={tpl.includes(d.id)} onChange={() => setTpl(tpl.includes(d.id) ? tpl.filter((x) => x !== d.id) : [...tpl, d.id])} />
                <span><span className="t">{d.label}{have.has(d.id) ? "（已在项目里）" : ""}</span><span className="d">{d.question}　{d.description}</span></span>
              </label>
            ))}
          </div>
        )}
      </div>
    </Modal>
  );
}

/** The experiment's items with its baseline first: the order every comparison uses. */
export function baselineFirst(exp: any): any[] {
  const b = exp.items.find((i: any) => i.config_id === exp.baseline);
  return b ? [b, ...exp.items.filter((i: any) => i !== b)] : exp.items;
}

function ScanModal({ configs, onClose, onCreated }: { configs: any[]; onClose: () => void; onCreated: (e: any) => void }) {
  const { project, hosts, toast } = useApp();
  const [cid, setCid] = useState(configs.find((c) => c.spec.htl.kind !== "none")?.id ?? configs[0]?.id ?? "");
  const cfg = configs.find((c) => c.id === cid);
  const [pkey, setPkey] = useState("");
  const [path, setPath] = useState("");
  const [vals, setVals] = useState("");
  const [start, setStart] = useState(true);
  const [busy, setBusy] = useState(false);
  const opts: { id: string; label: string; param: any; def?: number }[] = [];
  if (cfg) {
    opts.push({ id: "ltl.zoo", label: "浮游动物死亡率倍数（闭合项）", param: { kind: "ltl", key: "zoo_mortality_factor", label: "浮游动物死亡率倍数" }, def: cfg.spec.ltl.zoo_mortality_factor });
    const d = hosts?.htl_defaults?.[cfg.spec.host];
    if (cfg.spec.htl.kind === "e2e" && d) {
      const on: Record<string, boolean> = { MB: cfg.spec.htl.e2e.macrobenthos, F1: cfg.spec.htl.e2e.fish1, F2: cfg.spec.htl.e2e.fish2 };
      if (on.MB) opts.push({ id: "e2e.MB.grazing_factor", label: "MB · 摄食能力倍数（全部饵料的摄食率一起缩放）", param: { kind: "e2e", group: "MB", key: "grazing_factor", label: "MB摄食×" }, def: cfg.spec.htl.e2e.params?.MB?.grazing_factor ?? 1 });
      for (const g of ["MB", "F1", "F2"]) if (on[g]) for (const r of d[g].params) opts.push({ id: `e2e.${g}.${r.key}`, label: `${g} · ${r.label}（${r.key}）`, param: { kind: "e2e", group: g, key: r.key, label: `${g}.${r.key}` }, def: cfg.spec.htl.e2e.params?.[g]?.[r.key] ?? r.value });
    }
    if (cfg.spec.htl.kind === "mizer" && d) {
      for (const k of ["F", "w_minF", "gamma", "q", "alpha", "beta", "sigma", "R_relax", "z0pre"]) {
        const r = d.mizer.params.find((x: any) => x.key === k);
        if (r) opts.push({ id: `mizer.${k}`, label: `MIZER · ${k}`, param: { kind: "mizer", key: k, label: `MIZER.${k}` }, def: cfg.spec.htl.mizer.params?.[k] ?? r.value });
      }
    }
    opts.push({ id: "override", label: "任意 FABM 参数（路径）", param: { kind: "override", path, label: path.split("/").slice(-1)[0] || "参数" } });
  }
  const sel = opts.find((o) => o.id === pkey) ?? opts[0];
  const values = vals.split(/[,，\s]+/).map(Number).filter((x) => isFinite(x) && vals.trim() !== "");
  // optional second parameter: every combination of the two lists (a phase diagram)
  const [pkey2, setPkey2] = useState("");
  const [vals2, setVals2] = useState("");
  const sel2 = opts.find((o) => o.id === pkey2 && o.id !== "override");
  const values2 = sel2 ? vals2.split(/[,，\s]+/).map(Number).filter((x) => isFinite(x) && vals2.trim() !== "") : [];
  const total = sel2 ? values.length * values2.length : values.length;
  const suggest = (def?: number) => def === undefined ? "" : [0.5, 0.75, 1, 1.25, 1.5].map((f) => +(def * f).toPrecision(3)).join(", ");
  // pre-fill a sensible ±50 % sweep around the current value whenever the parameter changes
  useEffect(() => { setVals(suggest(sel?.def)); }, [cid, sel?.id]); // eslint-disable-line react-hooks/exhaustive-deps
  const create = async () => {
    if (!sel || !values.length) return;
    setBusy(true);
    try {
      const param = sel.id === "override" ? { kind: "override", path, label: path.split("/").slice(-1)[0] } : sel.param;
      const e = sel2 && values2.length
        ? await api.post(`/projects/${project!.id}/scan2d`, { config_id: cid, x: { param, values, label: param.label }, y: { param: sel2.param, values: values2, label: sel2.param.label }, start })
        : await api.post(`/projects/${project!.id}/scan`, { config_id: cid, param, values, start });
      toast(start ? `已创建扫描并提交 ${total} 次运行` : "已创建扫描实验", "ok");
      onCreated(e);
    } catch (err: any) { toast(err.message, "bad"); } finally { setBusy(false); }
  };
  return (
    <Modal title={sel2 ? "参数扫描（二维）" : "参数扫描"} icon="settings" onClose={onClose} width={640} footer={<>
      <Btn onClick={onClose}>取消</Btn>
      <Btn variant="primary" icon={busy ? "loading" : "play"} spin={busy} disabled={busy || !values.length || (sel?.id === "override" && !path)} onClick={create}>{start ? `创建并运行 ${total} 次` : "创建"}</Btn>
    </>}>
      <div className="form" style={{ gridTemplateColumns: "100px minmax(0,1fr)" }}>
        <span className="label">基础配置</span>
        <span className="control"><Select value={cid} onChange={(v) => { setCid(v); setPkey(""); }}>{configs.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</Select></span>
        <span className="label">参数</span>
        <span className="control"><Select value={sel?.id ?? ""} onChange={(v) => { setPkey(v); setVals(""); }}>{opts.map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}</Select></span>
        {sel?.id === "override" && <><span className="label">FABM 路径</span><span className="control"><input className="input mono" value={path} onChange={(e) => setPath(e.target.value)} placeholder="instances/Z4/parameters/sd" /></span></>}
        {sel?.def !== undefined && <><span className="label">当前值</span><span className="control mono">{sel.def}</span></>}
        <span className="label">取值</span>
        <span className="control"><input className="input mono" value={vals} onChange={(e) => setVals(e.target.value)} placeholder={suggest(sel?.def) || "例如 0.2, 0.4, 0.6, 0.8"} />{sel?.def !== undefined && <Btn size="sm" onClick={() => setVals(suggest(sel.def))}>×0.5…1.5</Btn>}</span>
        <span className="label">第二个参数</span>
        <span className="control"><Select value={pkey2} onChange={(v) => { setPkey2(v); const o = opts.find((x) => x.id === v); setVals2(o ? suggest(o.def) : ""); }}><option value="">不用（一维扫描）</option>{opts.filter((o) => o.id !== "override" && o.id !== sel?.id).map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}</Select></span>
        {sel2 && <><span className="label">取值</span><span className="control"><input className="input mono" value={vals2} onChange={(e) => setVals2(e.target.value)} /></span></>}
        <span /><span className="hint">{sel2 ? `两个参数的所有组合各生成一个配置（共 ${total} 个），彼此独立地算到稳态，拼成一张相图。` : "每个取值生成一个配置并放进同一组实验；运行后在“自由分析 → 图版 → 参数扫描响应”查看指标随参数的变化。"}</span>
        <span /><span className="control"><Check checked={start} onChange={setStart}>创建后立即运行</Check></span>
      </div>
    </Modal>
  );
}

function AllRuns({ runs, jobFor, analyze, onFile, reload, pid }: { runs: any[]; jobFor: (id: string) => any; analyze: (ids: string[]) => void; onFile: (f: { rid: string; name: string }) => void; reload: () => void; pid: string }) {
  const [checked, setChecked] = useState<string[]>([]);
  return (
    <>
      <div className="toolbar">
        <b style={{ color: "var(--fg-strong)", fontSize: 14 }}>全部运行记录</b>
        <span className="soft small">{runs.length} 次</span>
        <span className="grow" />
        <Btn size="sm" icon="graph-line" disabled={!checked.length} onClick={() => analyze(checked)}>对比所选（{checked.length}）</Btn>
      </div>
      <div className="split-scroll">
        <table className="table">
          <thead><tr><th style={{ width: 34 }} /><th>标签</th><th>宿主 · 高营养级</th><th>状态</th><th>模拟时段</th><th className="num">耗时</th><th style={{ width: 210 }} /></tr></thead>
          <tbody>
            {runs.map((r) => {
              const j = jobFor(r.id);
              const st = j?.status ?? r.status;
              return (
                <tr key={r.id} className={checked.includes(r.id) ? "selected" : ""}>
                  <td><Check checked={checked.includes(r.id)} disabled={st !== "done"} onChange={(v) => setChecked(v ? [...checked, r.id] : checked.filter((x) => x !== r.id))} /></td>
                  <td><div className="strong" style={{ fontWeight: 500 }}>{r.label}</div><div className="sub mono">{r.id}</div></td>
                  <td className="small">{HOST_LABEL[r.spec?.host]} · {HTL_LABEL[r.spec?.htl?.kind]}</td>
                  <td><StatusBadge status={st} />{st === "running" && <Progress value={j?.progress ?? 0} style={{ marginTop: 4, width: 110 }} />}</td>
                  <td className="small num">{r.timing ? `${r.timing.start.slice(0, 4)}–${+r.timing.stop.slice(0, 4) - 1}` : "–"}{r.timing && <div className="sub">分析自 {r.timing.analysis_start.slice(0, 4)}</div>}</td>
                  <td className="num">{r.elapsed ? `${r.elapsed}s` : ""}</td>
                  <td className="actions">
                    <IconBtn icon="graph-line" title="分析" disabled={st !== "done"} onClick={() => analyze([r.id])} />
                    <IconBtn icon="output" title="GOTM 日志" onClick={() => onFile({ rid: r.id, name: "gotm.log" })} />
                    <IconBtn icon="file-code" title="fabm.yaml" onClick={() => onFile({ rid: r.id, name: "fabm.yaml" })} />
                    <IconBtn icon="settings" title="gotm.yaml" onClick={() => onFile({ rid: r.id, name: "gotm.yaml" })} />
                    <a className="icon-btn" title="下载 NetCDF" href={st === "done" ? `/api/projects/${pid}/runs/${r.id}/file/result.nc` : undefined} style={st === "done" ? undefined : { opacity: 0.35, pointerEvents: "none" }}><Icon name="cloud-download" /></a>
                    {(st === "running" || st === "queued") && j ? <IconBtn icon="debug-stop" title="停止" danger onClick={() => api.post(`/jobs/${j.id}/cancel`)} />
                      : <IconBtn icon="trash" title="删除" danger onClick={async () => { if (!(await ask("删除该运行及其输出文件？", { danger: true, ok: "删除" }))) return; try { await api.del(`/projects/${pid}/runs/${r.id}`); useApp.getState().toast("已删除运行", "ok"); } catch (e: any) { useApp.getState().toast(`删除失败：${e.message}`, "bad"); } reload(); }} />}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        {!runs.length && <Empty icon="history" title="还没有运行记录" />}
      </div>
    </>
  );
}

function ExpEditor({ exp, configs, onClose, onSaved }: { exp: any; configs: any[]; onClose: () => void; onSaved: () => void }) {
  const { project, toast } = useApp();
  const [e, setE] = useState<any>(() => ({ ...structuredClone(exp), items: baselineFirst(structuredClone(exp)) }));
  const idx = (id: string) => e.items.findIndex((i: any) => i.config_id === id);
  return (
    <Modal title={exp.id ? "编辑实验" : "新实验"} icon="beaker" onClose={onClose} width={640} footer={<>
      {exp.id && <Btn className="danger-text" icon="trash" onClick={async () => { if (await ask("删除该实验？运行记录会保留。", { danger: true, ok: "删除" })) { await api.del(`/projects/${project!.id}/experiments/${exp.id}`); onSaved(); } }}>删除</Btn>}
      <span className="grow" />
      <Btn onClick={onClose}>取消</Btn>
      <Btn variant="primary" icon="check" onClick={async () => { await api.post(`/projects/${project!.id}/experiments`, { ...e, baseline: e.items[0]?.config_id ?? null }); toast("实验已保存", "ok"); onSaved(); }}>保存</Btn>
    </>}>
      <div className="col" style={{ gap: 12 }}>
        <div className="field"><label>名称</label><input className="input" value={e.name} onChange={(x) => setE({ ...e, name: x.target.value })} /></div>
        <div className="field"><label>说明</label><textarea className="input" rows={2} value={e.description} onChange={(x) => setE({ ...e, description: x.target.value })} /></div>
        <Notice kind="plain">勾选参与对比的配置。勾选顺序即对比顺序，第一个作为差值和百分比变化的基准。</Notice>
        <div className="panel" style={{ maxHeight: 320, overflow: "auto" }}>
          {configs.map((c) => (
            <div key={c.id} className="row" style={{ padding: "7px 12px", borderBottom: "1px solid var(--border)" }}>
              <Check checked={idx(c.id) >= 0} onChange={(v) => setE({ ...e, items: v ? [...e.items, { config_id: c.id, label: c.name }] : e.items.filter((i: any) => i.config_id !== c.id) })}>{c.name}</Check>
              <span className="grow" />
              <span className="soft small">{HOST_LABEL[c.spec.host]} · {HTL_LABEL[c.spec.htl.kind]}</span>
              {idx(c.id) >= 0 && <span className="badge solid">{idx(c.id) + 1}</span>}
            </div>
          ))}
        </div>
      </div>
    </Modal>
  );
}

function FileViewer({ pid, rid, name, onClose }: { pid: string; rid: string; name: string; onClose: () => void }) {
  const f = useAsync(() => api.get<string>(`/projects/${pid}/runs/${rid}/file/${name}`), [pid, rid, name]);
  return (
    <Modal title={`${name}`} icon="file-code" onClose={onClose} width={1040}>
      <div className="soft small mono" style={{ marginBottom: 8 }}>{rid}</div>
      <pre style={{ maxHeight: "68vh", overflow: "auto", background: "var(--bg-sunk)", border: "1px solid var(--border)", padding: 12, borderRadius: 8, whiteSpace: "pre-wrap", margin: 0 }}>{f.loading ? "读取中…" : f.error ?? f.data}</pre>
    </Modal>
  );
}
