import { api } from "../api";
import { useApp } from "../store";
import { Plot } from "./Plot";
import { FigAside, ReadingToggle, useReadingOpen } from "./ResultReading";
import { Loading, fmt, useAsync } from "./ui";

/**
 * Phase map of a two-parameter scan: every cell is an independent fixed scenario run to steady state.
 * Colour = steady-state surface chlorophyll (or phytoplankton); the label = macrobenthos left.
 * A sharp colour step between neighbouring cells is an abrupt (threshold) response, not a gradual one.
 */
export function PhaseMap({ exp, runs }: { exp: any; runs: { item: any; run: any }[] }) {
  const { project, dark } = useApp();
  const [open, toggle] = useReadingOpen();
  const g = useAsync(async () => {
    const t: any = await api.post(`/projects/${project!.id}/results/compare`, { run_ids: runs.map((x) => x.run.id) });
    const row = (k: string) => t.rows.find((r: any) => r.key === k);
    const chl = row("chl") ?? row("phyto");
    return runs.map(({ item }, i) => ({ x: item.x, y: item.y, mb: row("MB_c")?.values[i] ?? null, chl: chl?.values[i] ?? null, units: chl?.units ?? "", label: chl?.label ?? "叶绿素" }));
  }, [project!.id, runs.map((x) => x.run.id).join()]);
  if (g.loading || !g.data) return <Loading text="汇总各情景的稳态…" />;
  const cells = g.data;
  const xs: number[] = exp.scan2d?.x?.values ?? [...new Set(cells.map((c) => c.x))];
  const ys: number[] = exp.scan2d?.y?.values ?? [...new Set(cells.map((c) => c.y))];
  const at = (x: number, y: number) => cells.find((c) => c.x === x && c.y === y);
  const mbMax = Math.max(0, ...cells.map((c) => c.mb ?? 0));
  const gone = (c: any) => mbMax > 0 && c.mb != null && c.mb < 0.01 * mbMax;
  const hasMb = cells.some((c) => c.mb != null);
  const z = ys.map((y) => xs.map((x) => at(x, y)?.chl ?? null));
  const text = ys.map((y) => xs.map((x) => { const c = at(x, y); return !c ? "" : `${fmt(c.chl, 2)}${hasMb ? `<br><span style="font-size:10px">底栖 ${gone(c) ? "归零" : fmt(c.mb, 2)}</span>` : ""}`; }));
  const lx = exp.scan2d?.x?.label ?? "参数 1", ly = exp.scan2d?.y?.label ?? "参数 2";
  // reading: how many scenarios kept their benthos, and whether chlorophyll jumps between neighbours
  const alive = cells.filter((c) => !gone(c)), dead = cells.filter(gone);
  const rng = (xs: typeof cells) => { const v = xs.map((c) => c.chl).filter((x): x is number => x != null); return v.length ? `${fmt(Math.min(...v), 2)}–${fmt(Math.max(...v), 2)}` : "–"; };
  const jump = alive.length && dead.length && Math.min(...dead.map((c) => c.chl ?? Infinity)) > 1.5 * Math.max(...alive.map((c) => c.chl ?? 0));
  const reading = (
    <div className="reading">
      <h4>这张图是什么</h4>
      <p>相图：横轴是“{lx}”，纵轴是“{ly}”。每一格是一个彼此独立的固定情景，从同一初态出发、参数保持不变一直算到分析期，颜色是稳态的{cells[0]?.label}。它不是一条随时间逐步加压的历史曲线。</p>
      <h4>这张图说明了什么</h4>
      <ul>
        {hasMb && <li>{cells.length} 个情景里，{alive.length} 个保住了大型底栖，{dead.length} 个底栖最终归零（不到最大值的 1%）。</li>}
        {hasMb && alive.length > 0 && dead.length > 0 && <li>底栖还在时{cells[0]?.label} {rng(alive)}，底栖归零后 {rng(dead)} {cells[0]?.units}。</li>}
        {hasMb && alive.length > 0 && dead.length > 0 && <li>{jump ? "相邻两格之间颜色直接跳变，而不是逐格渐变：系统跨过某个门槛后突然换到另一种状态。" : "颜色基本逐格渐变，在这组参数范围内没有看到明显的突变。"}</li>}
      </ul>
      <h4>为什么</h4>
      <p>底栖动物滤食浮游植物和碎屑，是浅海里压住藻类的一股力量。摄食能力变弱或损耗变大到某一点，底栖的收入抵不过支出，种群会一路衰减到零；失去滤食以后，表层藻类不再受压，叶绿素可能跳升一个量级。门槛两侧往往是两种自我维持的状态。</p>
      <h4>怎么读</h4>
      <p>先找颜色突然变深的边界，再看边界两侧格子里底栖的数值。注意积分年数：崩溃可能发生在几十年之后，积分太短会把还在衰减的情景误读成稳态（用“验证与稳态”检查）。</p>
    </div>
  );
  return (
    <div style={{ height: 460, display: "flex", flexDirection: "column", minHeight: 0 }}>
      <div className="row" style={{ padding: "0 4px 6px" }}><b style={{ color: "var(--fg-strong)" }}>二维扫描相图</b><span className="soft small">颜色：稳态{cells[0]?.label}；格内：底栖还剩多少</span><span className="grow" /><ReadingToggle open={open} toggle={toggle} /></div>
      <FigAside open={open} toggle={toggle} reading={reading} figure={
        <Plot height={400} data={[{ type: "heatmap", x: xs.map((x) => `${x}`), y: ys.map((y) => `${y}`), z, text, texttemplate: "%{text}", colorscale: dark ? "Viridis" : "YlGn", colorbar: { title: { text: cells[0]?.units, side: "right" }, thickness: 12 }, hovertemplate: `${lx} %{x}<br>${ly} %{y}<br>%{z:.3g}<extra></extra>` }]}
          layout={{ xaxis: { title: { text: lx }, type: "category" }, yaxis: { title: { text: ly }, type: "category" }, margin: { t: 10, b: 56, l: 76, r: 10 } }} />
      } />
    </div>
  );
}
