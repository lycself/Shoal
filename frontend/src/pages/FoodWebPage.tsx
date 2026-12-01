import { Term } from "../components/Term";
import { ask } from "../dialog";
import { useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { FoodWebGraph } from "../components/FoodWebGraph";
import { Btn, Empty, Icon, IconBtn, Loading, Notice, Select, Seg, Split, Switch, Tabs, useAsync, HelpLink, PanelToggle, Collapse } from "../components/ui";
import { HOST_LABEL, HTL_LABEL, useApp } from "../store";

const HTL_NAMES: Record<string, string> = { MB: "大型底栖动物 MB", F1: "鱼 1 · 浮游食性", F2: "鱼 2 · 底栖 / 鱼食性" };
const PREY_LABEL: Record<string, string> = { det: "碎屑", sed: "沉积有机物", dom: "溶解有机物", Pf: "鞭毛藻 / 小型浮游植物", Pd: "硅藻", Zs: "微型浮游动物", Zl: "中型浮游动物", MB: "大型底栖动物", F1: "鱼 1" };
const HTL_ICON: Record<string, string> = { none: "circle-large-outline", e2e: "organization", mizer: "graph-scatter" };

/** One line naming what a configuration contains. */
function composition(spec: any): string {
  const h = spec.htl, parts = [HOST_LABEL[spec.host], HTL_LABEL[h.kind]];
  if (h.kind === "e2e") parts[1] += `（${(["macrobenthos", "fish1", "fish2"] as const).filter((k) => h.e2e?.[k]).map((k) => ({ macrobenthos: "大型底栖", fish1: "鱼 1", fish2: "鱼 2" }[k])).join("、") || "未选类群"}）`;
  if (h.kind === "mizer") parts[1] += h.mizer?.feedback === false ? "（单向）" : "（双向）";
  const zf = spec.ltl?.zoo_mortality_factor;
  if (zf != null && zf !== 1) parts.push(`浮游动物死亡率 ×${zf}`);
  return parts.join(" · ");
}

export default function FoodWebPage() {
  const { project } = useApp();
  const p = project!;
  const configs = useAsync(() => api.get<any[]>(`/projects/${p.id}/configs`), [p.id]);
  const [sel, setSel] = useState<string | null>(null);
  const [open, setOpen] = useState<Record<string, boolean>>({});
  useEffect(() => { if (configs.data && (!sel || !configs.data.find((c) => c.id === sel))) setSel(configs.data[0]?.id ?? null); }, [configs.data]);
  const cur = configs.data?.find((c) => c.id === sel);
  const groups = useMemo(() => {
    const g: Record<string, any[]> = {};
    (configs.data ?? []).forEach((c) => (g[c.spec.host] ??= []).push(c));
    return g;
  }, [configs.data]);
  const add = async () => {
    if (!(await useApp.getState().confirmLeave())) return;
    const c = await api.post(`/projects/${p.id}/configs`, { name: "新配置", description: "", spec: { host: "ersem", htl: { kind: "none" } } });
    configs.reload(); setSel(c.id);
  };
  return (
    <div className="page fill">
      <Split header={
      <div className="page-header">
        <div>
          <div className="row"><PanelToggle id="foodweb" label="配置列表" /><div className="page-title">食物网配置</div><HelpLink chapter="05-hosts" title="三个宿主与高营养级模块（学习库）" /></div>
          <div className="page-hint">一个配置 = 模型里有哪些生物、怎么相互作用。改动后“另存为”一份，再到“实验与运行”和原配置组成对照。</div>
        </div>
      </div>
      } id="foodweb" label="配置列表" initial={270} side={
        <>
          <div className="tree-head">配置<span className="actions"><IconBtn icon="add" title="新配置" size="sm" onClick={add} /><IconBtn icon="refresh" title="刷新" size="sm" onClick={configs.reload} /><PanelToggle id="foodweb" label="配置列表" inPanel /></span></div>
          <div className="split-scroll">
            {configs.loading && !configs.data && <Loading />}
            {Object.entries(groups).map(([h, cs]) => (
              <div key={h}>
                <div className="tree-group" data-tip={open[h] === false ? "展开这一组" : "收起这一组"} onClick={() => setOpen({ ...open, [h]: open[h] === false })}>
                  <Icon name={open[h] === false ? "chevron-right" : "chevron-down"} />{HOST_LABEL[h]}<span className="soft" style={{ marginLeft: "auto", fontWeight: 500 }}>{cs.length}</span>
                </div>
                <Collapse open={open[h] !== false}>{cs.map((c) => (
                  <div key={c.id} className={`tree-item ${c.id === sel ? "active" : ""}`} onClick={async () => { if (c.id !== sel && await useApp.getState().confirmLeave()) setSel(c.id); }} title={c.description}>
                    <Icon name={HTL_ICON[c.spec.htl.kind]} />
                    <div className="grow">
                      <div className="ellipsis">{c.name}</div>
                      <div className="meta">{HTL_LABEL[c.spec.htl.kind]}{c.spec.htl.kind === "mizer" ? (c.spec.htl.mizer.feedback ? " · 双向" : " · 单向") : ""}{c.spec.ltl.zoo_mortality_factor !== 1 ? ` · 浮游动物死亡 ×${c.spec.ltl.zoo_mortality_factor}` : ""}</div>
                    </div>
                  </div>
                ))}</Collapse>
              </div>
            ))}
          </div>
        </>
      }>
        {cur ? <ConfigEditor key={cur.id} cfg={cur} onSaved={(c) => { configs.reload(); setSel(c.id); }} onDeleted={() => { configs.reload(); setSel(null); }} /> : <Empty icon="type-hierarchy" title="选择或新建一个配置" />}
      </Split>
    </div>
  );
}

function ConfigEditor({ cfg, onSaved, onDeleted }: { cfg: any; onSaved: (c: any) => void; onDeleted: () => void }) {
  const { project, hosts, toast, setPage } = useApp();
  const p = project!;
  const [c, setC] = useState<any>(cfg);
  const [dirty, setDirty] = useState(false);
  const markDirty = useApp((s) => s.setDirty);
  useEffect(() => { markDirty("foodweb", dirty ? `配置“${c.name}”` : null); return () => markDirty("foodweb", null); }, [dirty, c.name]);
  const [graph, setGraph] = useState<any>(null);
  const [yaml, setYaml] = useState<string | null>(null);
  const [tab, setTab] = useState<"graph" | "comp" | "params" | "yaml">("graph");
  const [nodeSel, setNodeSel] = useState<string | null>(null);
  const spec = c.spec;
  const upd = (fn: (s: any) => void) => { const s = structuredClone(c.spec); fn(s); setC({ ...c, spec: s }); setDirty(true); };
  useEffect(() => {
    let alive = true;
    api.post("/foodweb", spec).then((g) => alive && setGraph(g)).catch((e) => toast(e.message, "bad"));
    if (tab === "yaml") api.post<string>("/fabm_yaml", spec).then((y) => alive && setYaml(y));
    return () => { alive = false; };
  }, [JSON.stringify(spec), tab]);
  const engine: string = spec.htl.e2e?.engine ?? hosts?.e2e_engines?.default ?? "reimplementation";
  const defaults = hosts?.htl_defaults_by_engine?.[engine]?.[spec.host] ?? hosts?.htl_defaults?.[spec.host];
  const hostInfo = hosts?.hosts?.find((h: any) => h.id === spec.host);
  const save = async (asNew = false) => {
    try {
      const body = asNew ? { ...c, id: undefined, name: c.name + "（副本）", created: undefined } : c;
      const saved = await api.post(`/projects/${p.id}/configs`, body);
      setDirty(false); toast(asNew ? "已另存为新配置" : "配置已保存", "ok"); onSaved(saved);
    } catch (e: any) { toast(e.message, "bad"); }
  };
  const run = async () => {
    if (dirty) await save();
    // a single run belongs to no experiment: show it in the full run list, where it actually appears
    try {
      await api.post(`/projects/${p.id}/runs`, { items: [{ config_id: c.id, label: c.name }] });
      toast(`“${c.name}”已加入运行队列`, "ok", { label: "查看运行", onClick: () => { setPage("experiments"); setTimeout(() => window.dispatchEvent(new CustomEvent("experiments-select", { detail: "__all__" })), 60); } });
    }
    catch (e: any) { toast(e.message, "bad"); }
  };
  return (
    <>
      <header className="cfg-head">
        <div className="grow" style={{ minWidth: 0 }}>
          <div className="cfg-name-row">
            <input className="cfg-name" value={c.name} style={{ width: `calc(${[...c.name].reduce((w, ch) => w + (ch.charCodeAt(0) > 0x2e80 ? 1 : 0.62), 0).toFixed(1)}em + 20px)` }} aria-label="配置名称" title="点击修改名称" onChange={(e) => { setC({ ...c, name: e.target.value }); setDirty(true); }} />
            {dirty && <span className="cfg-dirty">未保存</span>}
          </div>
          <div className="cfg-sub">{composition(spec)}{c.origin ? <span className="soft"> · {c.origin}</span> : null}</div>
        </div>
        <div className="cfg-actions">
          <IconBtn icon="trash" title="删除配置" danger onClick={async () => {
            const exps = await api.get<any[]>(`/projects/${p.id}/experiments`).catch(() => []);
            const used = exps.filter((e: any) => e.items?.some((it: any) => it.config_id === c.id)).map((e: any) => `“${e.name}”`);
            if (!(await ask(used.length ? `配置“${c.name}”被实验 ${used.join("、")} 使用。删除后这些实验里会少一项（已有运行结果保留）。确定删除吗？` : `删除配置“${c.name}”？已有运行结果保留。`, { danger: true, ok: "删除" }))) return;
            try { await api.del(`/projects/${p.id}/configs/${c.id}`); setDirty(false); toast("已删除配置", "ok"); onDeleted(); } catch (e: any) { toast(`删除失败：${e.message}`, "bad"); }
          }} />
          <Btn icon="copy" onClick={() => save(true)} data-tip="把当前设置存成一个新配置，原配置不变；之后可以和原配置组成对照">另存为</Btn>
          <Btn icon="play" onClick={run}>单独运行</Btn>
          {dirty && <>
            <Btn onClick={() => { setC(cfg); setDirty(false); }}>撤销</Btn>
            <Btn variant="primary" icon="save" onClick={() => save()}>保存</Btn>
          </>}
        </div>
      </header>
      <Tabs value={tab} onChange={setTab} tabs={[
        { id: "graph", label: "食物网", icon: "type-hierarchy" },
        { id: "comp", label: "组成", icon: "settings" },
        { id: "params", label: "高营养级参数", icon: "symbol-parameter" },
        { id: "yaml", label: "配置文件", icon: "file-code", tip: "模型实际读取的 fabm.yaml，由上面的设置自动生成" },
      ]} />
      <div className="split-scroll" style={tab === "graph" ? { padding: 0 } : { padding: "22px 28px 40px" }}>
        {tab === "graph" && (graph ? (
          <div className="fw-split">
            <div className="fw-fill"><FoodWebGraph graph={graph} onSelect={setNodeSel} selected={nodeSel} /></div>
            <aside className="fw-read">
              {nodeSel ? <NodeInfo graph={graph} id={nodeSel} onClose={() => setNodeSel(null)} /> : <GraphReading graph={graph} spec={spec} />}
            </aside>
          </div>
        ) : <Loading />)}
        {tab === "comp" && (
          <div className="cfg-form">
            <section className="cfg-group">
              <h3>这个配置是做什么的</h3>
              <div className="sf"><label className="sf-label">说明</label><textarea className="input" rows={2} value={c.description ?? ""} placeholder="例如：在基准上加入两类鱼，看它们怎样压低浮游动物" onChange={(e) => { setC({ ...c, description: e.target.value }); setDirty(true); }} /></div>
              {c.origin && <div className="sf"><label className="sf-label">来源</label><div className="soft small">{c.origin}</div></div>}
            </section>

            <section className="cfg-group">
              <h3>有哪些生物</h3>
              <div className="sf">
                <label className="sf-label">低营养级模型（<Term k="宿主" />）</label>
                <div className="sf-control"><Select value={spec.host} onChange={(v) => upd((s) => { s.host = v; if (v !== "ersem" && s.htl.kind === "mizer") s.htl.kind = "none"; })}>
                  {hosts?.hosts?.map((h: any) => <option key={h.id} value={h.id}>{h.label}</option>)}
                </Select></div>
                <div className="hint">{hostInfo?.description}（{hostInfo?.reference}）</div>
              </div>
              <div className="sf">
                <label className="sf-label">鱼和底栖动物（高营养级）</label>
                <div className="sf-control"><Seg value={spec.htl.kind} onChange={(v: string) => upd((s) => { s.htl.kind = v; })} options={[["none", "不加"], ["e2e", "E2E 功能群", "organization"], ...(hostInfo?.supports_mizer ? [["mizer", "MIZER 粒径谱", "graph-scatter"]] : []) as any]} /></div>
                <div className="hint">{spec.htl.kind === "none" ? "只有营养盐和浮游生物，鱼的作用用下面的浮游动物死亡率代替。" : spec.htl.kind === "e2e" ? "按“吃什么、住哪里”把鱼和底栖分成几个功能群。" : "所有鱼按体重排成连续的粒径谱（约 100 档）。"}</div>
              </div>
              {spec.htl.kind === "e2e" && <>
                <div className="sf">
                  <label className="sf-label">接入哪些功能群</label>
                  <div className="cfg-switches">
                    {(["macrobenthos", "fish1", "fish2"] as const).map((k) => (
                      <Switch key={k} on={spec.htl.e2e[k]} onChange={(v) => upd((s) => { s.htl.e2e[k] = v; })} label={{ macrobenthos: "大型底栖动物（住在海底，吃碎屑、沉积物和浮游生物）", fish1: "鱼 1 · 浮游食性（吃浮游动物）", fish2: "鱼 2 · 底栖 / 鱼食性（吃鱼 1 和底栖动物）" }[k]} />
                    ))}
                  </div>
                </div>
                <div className="sf">
                  <label className="sf-label">计算代码</label>
                  <div className="sf-control"><Seg value={engine} onChange={(v: string) => upd((s) => { s.htl.e2e.engine = v; })}
                    options={[...(hosts?.e2e_engines?.official_available ? [["official", "官方代码", "verified"]] : []), ["reimplementation", "按论文方程重写", "beaker"]] as any} /></div>
                  <div className="hint">{engine === "official"
                    ? "ECOSMO E2E v2.0 作者发布的开源 Fortran 代码，默认参数取自其官方算例。鱼类状态量为各水层浓度，并按猎物垂向分布分配新增生物量。"
                    : hosts?.e2e_engines?.official_available
                      ? "根据论文文字方程独立编写的对照实现，仅供方法学对比（半饱和常数单位理解与官方代码不同，详见教程“模型的局限与结果检验清单”）。"
                      : "内核中未包含官方代码，仅可使用按论文方程重写的版本。重新编译内核（pnpm kernel）即可编入官方代码。"}</div>
                </div>
                {engine === "official" && <div className="sf">
                  <label className="sf-label">物质收支</label>
                  <div className="sf-control">{hosts?.e2e_engines?.corrections_available
                    ? <Seg value={spec.htl.e2e.corrected ? "fixed" : "orig"} onChange={(v: string) => upd((s) => { s.htl.e2e.corrected = v === "fixed"; })}
                        options={[["orig", "原样（论文所用代码）"], ["fixed", "修正版（收支闭合）", "check"]] as any} />
                    : <span className="soft">内核编译于修正补丁之前，重新运行 pnpm kernel 后可选修正版</span>}</div>
                  <div className="hint">{spec.htl.e2e.corrected
                    ? "修复官方代码中 5 处违反质量守恒或耗氧方向的编码错误（详见教程“E2E 功能群”一章），其余公式与参数不变。第 1 年结果与官方原代码几乎一致，长期运行后硅酸盐与硅藻不再异常流失。"
                    : "逐行运行作者发布的原始代码，在 ERSEM 宿主下可复现论文参考输出；但原始代码中水层鱼类的 DOM 排泄项丢失、呼吸碳未进入 DIC、呼吸耗氧符号写反，且硅按固定比例扣除导致长期运行后硅酸盐显著流失。分析物质循环或浮游植物群落时建议选用修正版。"}</div>
                </div>}
              </>}
              {spec.htl.kind === "mizer" && <div className="sf">
                <label className="sf-label">鱼对饵料有没有反馈</label>
                <div className="sf-control"><Seg value={spec.htl.mizer.feedback ? "two" : "one"} options={[["two", "双向（有反馈）"], ["one", "单向（无反馈 / 离线）"]]} onChange={(v) => upd((s) => { s.htl.mizer.feedback = v === "two"; })} /></div>
                <div className="hint"><Term k="单向耦合">单向</Term>：鱼类读取浮游生物生长，但不扣除被捕食的猎物，也不写回排泄与呼吸通量。<Term k="双向耦合">双向</Term>：鱼类捕食实时消耗浮游生物，排泄与呼吸通量实时返回宿主。</div>
              </div>}
            </section>

            <section className="cfg-group">
              <h3>没画出来的捕食者（<Term k="闭合项" />）</h3>
              <p className="cfg-lead">模型顶端以上还有没被模拟的捕食者，用浮游动物的额外死亡来代表它们。</p>
              <div className="sf">
                <label className="sf-label">浮游动物死亡率</label>
                <div className="sf-control"><input className="input num" style={{ maxWidth: 120 }} type="number" step="0.05" value={spec.ltl.zoo_mortality_factor} onChange={(e) => upd((s) => { s.ltl.zoo_mortality_factor = +e.target.value; })} /><span className="unit">× 宿主默认值</span></div>
                <div className="hint">“浮游动物死亡率 +20%”对照用 1.2；ECOSMO 耦合鱼类时默认 0.8（Vijayakumaran 等 2026）。</div>
              </div>
              {spec.host === "ersem" && <div className="sf">
                <label className="sf-label">ERSEM 中型浮游动物 Z4</label>
                <div className="cfg-switches">
                  <Switch on={spec.ltl.z4_cannibalism} onChange={(v) => upd((s) => { s.ltl.z4_cannibalism = v; })} label="中型浮游动物种内捕食（闭合项）" />
                  <Switch on={spec.ltl.z4_basal_mortality} onChange={(v) => upd((s) => { s.ltl.z4_basal_mortality = v; })} label="Z4 基础死亡与越冬死亡" />
                </div>
                <div className="hint">双向耦合 MIZER 时通常关闭这两项，由显式的鱼类捕食取代（Powley 等 2026）。</div>
              </div>}
            </section>

            <section className="cfg-group"><Overrides spec={spec} upd={upd} /></section>
          </div>
        )}
        {tab === "params" && (spec.htl.kind === "none" ? <Empty icon="circle-large-outline" title="没有高营养级模块">当前配置仅包含低营养级宿主，高营养级捕食由浮游动物闭合死亡率隐式代表。如需引入显式鱼类或底栖动物，请在“组成”标签页选择 E2E 功能群或 MIZER 粒径谱。</Empty>
          : spec.htl.kind === "e2e" ? <E2EParams spec={spec} defaults={defaults} upd={upd} /> : <MizerParams spec={spec} defaults={defaults} upd={upd} />)}
        {tab === "yaml" && <pre style={{ margin: 0, padding: 14, background: "var(--bg-sunk)", borderRadius: 8, border: "1px solid var(--border)", overflow: "auto" }}>{yaml ?? "生成中…"}</pre>}
      </div>
    </>
  );
}

function NodeInfo({ graph, id, onClose }: { graph: any; id: string; onClose: () => void }) {
  const n = graph.nodes.find((x: any) => x.id === id);
  const lab = (i: string) => graph.nodes.find((x: any) => x.id === i)?.label ?? i;
  const ins = graph.edges.filter((e: any) => e.to === id && e.kind !== "uptake").sort((a: any, b: any) => b.w - a.w);
  const outs = graph.edges.filter((e: any) => e.from === id && e.kind !== "uptake").sort((a: any, b: any) => (b.w ?? 0) - (a.w ?? 0));
  if (!n) return null;
  const bar = (w: number) => <span className="fw-bar"><i style={{ width: `${Math.min(1, w) * 100}%` }} /></span>;
  return (
    <div className="fw-node-info">
      <div className="fw-read-head"><div><h3>{n.label}</h3><div className="soft small mono">{n.var}</div></div><IconBtn icon="close" title="返回读图说明" size="sm" onClick={onClose} /></div>
      <h4>它吃什么</h4>
      {ins.length ? <ul>{ins.map((e: any) => <li key={e.from}><span className="grow">{lab(e.from)}</span>{e.kind !== "waste" && bar(e.w)}<span className="soft small num">{e.kind === "waste" ? "废物流" : `偏好 ${e.w}`}{e.sigma ? ` · σ ${e.sigma}` : ""}</span></li>)}</ul> : <p className="soft small">不摄食其他类群（靠光合作用或吸收营养盐）。</p>}
      <h4>谁吃它 / 它去哪里</h4>
      {outs.length ? <ul>{outs.map((e: any) => <li key={e.to}><span className="grow">{lab(e.to)}</span>{e.kind !== "waste" && bar(e.w)}<span className="soft small num">{e.kind === "waste" ? "废物流" : `偏好 ${e.w}`}</span></li>)}</ul> : <p className="soft small">没有捕食者：它是这个配置里最高的一级。</p>}
      <p className="hint" style={{ marginTop: 12 }}>偏好 a 是捕食者在几种饵料之间的分配权重（0–1）；σ 是最大摄食率（每天）。</p>
    </div>
  );
}

/** What the food web of this configuration shows, worked out from the graph itself. */
function GraphReading({ graph, spec }: { graph: any; spec: any }) {
  const living = graph.nodes.filter((n: any) => !["nutrient", "organic"].includes(n.role));
  const top = [...living].sort((a: any, b: any) => b.level - a.level)[0];
  const links = graph.edges.filter((e: any) => e.kind === "ltl" || e.kind === "htl").length;
  const kind = spec.htl.kind;
  const groups = kind === "e2e" ? (["macrobenthos", "fish1", "fish2"] as const).filter((k) => spec.htl.e2e?.[k]).map((k) => ({ macrobenthos: "大型底栖", fish1: "鱼 1", fish2: "鱼 2" }[k])) : [];
  return (
    <div className="fw-reading">
      <h3>这张图说明了什么</h3>
      <p>这个配置里有 <b>{living.length}</b> 类生物、<b>{links}</b> 条“谁吃谁”的关系，最高一级是<b>{top?.label ?? "–"}</b>。</p>
      <p>{kind === "none" ? <>没有显式的鱼和底栖动物。它们对浮游动物的捕食，用浮游动物的闭合死亡率代替（在“组成”里调整）。这是最简单的基准。</>
        : kind === "e2e" ? <>接入了 {groups.join("、") || "（未勾选类群）"}。它们按偏好吃浮游动物、碎屑和彼此，吃掉多少就从水里扣多少，排泄和死亡再回到营养盐和碎屑。</>
        : spec.htl.mizer?.feedback !== false ? <>鱼按体重排成连续的粒径谱。<b>双向耦合</b>：鱼吃掉的浮游动物从水里扣除，呼吸和排泄回到水里，鱼会反过来改变浮游生物。</>
        : <>鱼按体重排成连续的粒径谱。<b>单向耦合</b>（虚线）：鱼读取浮游生物来长大，但不扣除饵料，也不把排泄还回水里，浮游生物“感觉不到”鱼。</>}</p>
      <h3>怎么读</h3>
      <ul>
        <li>从下往上，营养级越来越高：营养盐 → 浮游植物 → 浮游动物 → 鱼和底栖。</li>
        <li>箭头从食物指向吃它的生物，线越粗，偏好越高；流动的小点表示能量往上走。</li>
        <li>颜色区分类群，和结果页的图例一致。</li>
        <li>点一个方块，看它吃什么、被谁吃。</li>
      </ul>
      <p className="hint">改动“组成”后图会立即更新；保存后再到“实验与运行”和原配置组成对照。</p>
    </div>
  );
}

function ParamInput({ value, def, onChange }: { value: number | undefined; def: number; onChange: (v: number | undefined) => void }) {
  const changed = value !== undefined && value !== def;
  return (
    <span className="row" style={{ justifyContent: "flex-end", gap: 4 }}>
      <input className="input sm num" style={{ width: 96, fontWeight: changed ? 700 : 400, borderColor: changed ? "var(--accent)" : undefined }} type="number" step="any" value={value ?? def}
        onChange={(e) => onChange(e.target.value === "" || +e.target.value === def ? undefined : +e.target.value)} />
      {changed ? <IconBtn icon="discard" title={`恢复默认 ${def}`} size="sm" onClick={() => onChange(undefined)} /> : <span style={{ width: 24 }} />}
    </span>
  );
}

function E2EParams({ spec, defaults, upd }: { spec: any; defaults: any; upd: (fn: (s: any) => void) => void }) {
  if (!defaults) return <Loading />;
  const enabled: Record<string, boolean> = { MB: spec.htl.e2e.macrobenthos, F1: spec.htl.e2e.fish1, F2: spec.htl.e2e.fish2 };
  return (
    <div className="col" style={{ gap: 22, maxWidth: 1100 }}>
      {defaults.engine === "official"
        ? <Notice kind="plain">默认值取自官方 ECOSMO E2E v2.0 发布的 {HOST_LABEL[spec.host]} 算例。半饱和常数按氮输入，代码内部乘以 79.6 换算为碳：鱼类半饱和常数与水柱积分猎物量比较，实际量纲为 mmol N m⁻²（论文表格与代码注释误标为每立方米）；大型底栖动物半饱和常数与最底层浓度比较（mmol N m⁻³）。已修改的参数以蓝框粗体标出。</Notice>
        : <Notice kind="plain">默认值按 {HOST_LABEL[spec.host]} 宿主取值。在重写对照版中，半饱和常数按体积浓度（mmol C m⁻³）与水柱平均猎物浓度比较，与官方代码的量纲约定不同。θ 与 γ<sub>MB</sub> 文献未给出，采用软件默认值；已修改的参数以蓝框粗体标出。<span className="soft">（参数来源：Vijayakumaran 等 2026，表 1–3）</span></Notice>}
      {(["MB", "F1", "F2"] as const).filter((k) => enabled[k]).map((k) => {
        const user = spec.htl.e2e.params?.[k] ?? {};
        const set = (key: string, v: number | undefined) => upd((s) => { s.htl.e2e.params ??= {}; s.htl.e2e.params[k] ??= {}; if (v === undefined) delete s.htl.e2e.params[k][key]; else s.htl.e2e.params[k][key] = v; });
        return (
          <div key={k}>
            <div className="section-header"><Icon name={k === "MB" ? "layers" : "symbol-event"} /><h3>{HTL_NAMES[k]}</h3></div>
            <div style={{ display: "grid", gridTemplateColumns: "minmax(0,1.4fr) minmax(0,1fr)", gap: 16 }}>
              <div className="fw-table">
                <table className="table">
                  <thead><tr><th>参数</th><th>含义</th><th className="num">值</th><th>单位</th></tr></thead>
                  <tbody>{defaults[k].params.map((r: any) => (
                    <tr key={r.key}><td className="mono" data-tip={r.official ? `官方代码里的参数名：${r.official}` : undefined}>{r.official ?? r.key}</td><td>{r.label}</td><td><ParamInput value={user[r.key]} def={r.value} onChange={(v) => set(r.key, v)} /></td><td className="soft small">{r.unit}</td></tr>
                  ))}</tbody>
                </table>
              </div>
              <div className="fw-table">
                <table className="table">
                  <thead><tr><th>饵料</th><th className="num">摄食率 σ (d⁻¹)</th><th className="num">偏好 a</th></tr></thead>
                  <tbody>{defaults[k].prey.map((r: any) => (
                    <tr key={r.key}><td>{PREY_LABEL[r.key] ?? r.key}</td><td className="num">{r.sigma}</td><td className="num"><span className="row" style={{ justifyContent: "flex-end" }}><span style={{ width: 50, height: 5, borderRadius: 3, background: "var(--bg-sunk)", position: "relative" }}><span style={{ position: "absolute", inset: 0, width: `${r.a * 100}%`, background: "var(--eco-fish)", borderRadius: 3 }} /></span>{r.a}</span></td></tr>
                  ))}</tbody>
                </table>
              </div>
            </div>
          </div>
        );
      })}
      <div className="hint">饵料的摄食率与偏好可在“组成 → 高级参数覆盖”中按 FABM 参数名修改，例如 {defaults.engine === "official"
        ? <><code>instances/F1/parameters/Gr2</code>、<code>pref2</code>（编号见 fabm.yaml）。</>
        : <><code>instances/F1/parameters/prey3_a</code>（编号见 fabm.yaml）。</>}</div>
    </div>
  );
}

const MIZER_DOC: Record<string, [string, string]> = {
  gamma: ["体积搜索率前因子 γ", "m³ yr⁻¹ g⁻q"], q: ["搜索率质量指数 q", "–"], beta: ["最佳捕食者/饵料质量比 β", "–"], sigma: ["饵料偏好宽度 σ", "ln 单位"],
  alpha: ["同化效率 α", "–"], alpha_eg: ["排遗比例", "–"], z0pre: ["背景死亡率前因子", "yr⁻¹"], z0exp: ["背景死亡率指数", "–"], w_s: ["衰老死亡起始质量", "g"],
  z_s: ["衰老死亡指数", "–"], z_spre: ["衰老死亡前因子", "yr⁻¹"], R_relax: ["补充量松弛速率", "d⁻¹"], F: ["捕捞死亡率 F", "yr⁻¹"], w_minF: ["可捕最小质量 w_f", "g"],
  fishing_type: ["捕捞方式（1 = 刀刃）", ""], T_ref: ["参考温度", "°C"], E_a: ["活化能", "eV"], w_min: ["卵质量", "g"], w_inf: ["最大粒径级", "g"], nclass: ["粒径级数", ""],
  h: ["最大摄食率前因子", "yr⁻¹ g⁻ⁿ"], ks: ["标准代谢前因子", "yr⁻¹"], SRR: ["补充方式（3 = 浮游生物谱外推）", ""], T_dependence: ["温度依赖（1 = Arrhenius）", ""], z0_type: ["背景死亡类型", ""],
};

function MizerParams({ spec, defaults, upd }: { spec: any; defaults: any; upd: (fn: (s: any) => void) => void }) {
  const user = spec.htl.mizer.params ?? {};
  return (
    <div className="col" style={{ gap: 14, maxWidth: 900 }}>
      <Notice kind="plain">默认值来自 Powley et al. (2026) 表 S1。γ、q 依据 Acuña et al. (2011) 重新拟合；原 Blanchard (2009) 的 γ = 640、q = 0.82 会使双向耦合时中型浮游动物崩溃。</Notice>
      <div className="fw-table">
        <table className="table">
          <thead><tr><th>参数</th><th>含义</th><th className="num">值</th><th>单位</th></tr></thead>
          <tbody>{defaults?.mizer?.params.map((r: any) => (
            <tr key={r.key}><td className="mono">{r.key}</td><td>{MIZER_DOC[r.key]?.[0] ?? ""}</td>
              <td><ParamInput value={user[r.key]} def={r.value} onChange={(v) => upd((s) => { s.htl.mizer.params ??= {}; if (v === undefined) delete s.htl.mizer.params[r.key]; else s.htl.mizer.params[r.key] = v; })} /></td>
              <td className="soft small">{MIZER_DOC[r.key]?.[1]}</td></tr>
          ))}</tbody>
        </table>
      </div>
    </div>
  );
}

function Overrides({ spec, upd }: { spec: any; upd: (fn: (s: any) => void) => void }) {
  const [path, setPath] = useState("");
  const [val, setVal] = useState("");
  const list = spec.overrides ?? [];
  return (
    <div>
      <h3>高级参数覆盖</h3>
      <p className="cfg-lead">按 YAML 路径直接覆盖 fabm.yaml 中的任意模块参数，例如 <code>instances/P1/parameters/sum</code>（硅藻最大生长率）。</p>
      <div className="fw-table">
        <table className="table">
          <thead><tr><th>路径</th><th className="num">值</th><th style={{ width: 40 }} /></tr></thead>
          <tbody>
            {list.map((o: any, i: number) => (
              <tr key={i}><td className="mono">{o.path}</td><td className="num strong">{String(o.value)}</td><td><IconBtn icon="close" title="移除" size="sm" onClick={() => upd((s) => { s.overrides.splice(i, 1); })} /></td></tr>
            ))}
            <tr>
              <td><input className="input sm mono" style={{ width: "100%" }} placeholder="instances/Z4/parameters/sd" value={path} onChange={(e) => setPath(e.target.value)} /></td>
              <td><input className="input sm num" style={{ width: 110 }} placeholder="值" value={val} onChange={(e) => setVal(e.target.value)} /></td>
              <td><IconBtn icon="add" title="添加" size="sm" disabled={!path} onClick={() => { const v = val === "true" ? true : val === "false" ? false : isNaN(+val) ? val : +val; upd((s) => { s.overrides = [...(s.overrides ?? []), { path, value: v }]; }); setPath(""); setVal(""); }} /></td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  );
}
