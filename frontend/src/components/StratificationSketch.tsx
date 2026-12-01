import { useRef, useState } from "react";

/* A sketch of one temperate shelf water column through the year (shapes illustrative, magnitudes
   like the central North Sea, 73 m deep). Each month has a surface and bottom temperature, a
   surface and bottom nitrate and a mixed-layer depth; values in between are interpolated, so
   dragging the month slider moves the profiles continuously, as the real sea does. Temperature
   and nitrate are smooth tanh profiles of depth, so the hover readout uses the same formula. */

const DEPTH = 73;
//                 Jan   Feb   Mar   Apr   May   Jun   Jul   Aug   Sep   Oct   Nov   Dec
const TS = /* °C */ [7.2, 6.8, 6.8, 8.0, 10.5, 13.5, 15.5, 16.8, 15.5, 13.0, 10.5, 8.5];
const TB = /* °C */ [7.2, 6.8, 6.8, 7.0, 7.2, 7.4, 7.6, 8.0, 8.4, 9.0, 10.2, 8.5];
const NS = /* mmol/m³ */ [8.5, 8.6, 8.0, 3.0, 0.5, 0.2, 0.2, 0.2, 0.5, 2.5, 6.0, 8.0];
const NB = /* mmol/m³ */ [8.5, 8.6, 8.2, 7.6, 7.2, 7.0, 7.2, 7.5, 7.8, 8.0, 7.0, 8.0];
const ZC = /* m, middle of the thermocline */ [40, 40, 30, 16, 12, 16, 20, 22, 28, 40, 55, 50];

/** month m in [0, 12): 0 = mid-January; wraps from December back to January */
const at = (arr: number[], m: number) => {
  const i = Math.floor(m) % 12, k = m - Math.floor(m);
  return arr[i] + (arr[(i + 1) % 12] - arr[i]) * k;
};
const W_T = 3.5, W_N = 4.5;
const temp = (z: number, m: number) => {
  const ts = at(TS, m), tb = at(TB, m);
  return tb + (ts - tb) * 0.5 * (1 - Math.tanh((z - at(ZC, m)) / W_T));
};
const nitrate = (z: number, m: number) => {
  const ns = at(NS, m), nb = at(NB, m);
  return ns + (nb - ns) * 0.5 * (1 + Math.tanh((z - at(ZC, m) - 4) / W_N));
};

// plot frame in viewBox units; layer labels sit in a gutter to the right so they never cover a curve
const W = 460, H = 392, X0 = 44, X1 = 318, Y0 = 44, Y1 = 352;
const yOf = (z: number) => Y0 + (Math.min(Math.max(z, 0), DEPTH) / DEPTH) * (Y1 - Y0);
const xT = (v: number) => X0 + (v / 20) * (X1 - X0);
const xN = (v: number) => X0 + (v / 10) * (X1 - X0);
const curve = (f: (z: number) => number, x: (v: number) => number) => {
  let d = "";
  for (let z = 0; z <= DEPTH; z += 0.5) d += `${d ? "L" : "M"}${x(f(z)).toFixed(1)},${yOf(z).toFixed(1)}`;
  return d;
};

const PHASES: { from: number; to: number; text: string }[] = [
  { from: 11, to: 14, text: "冬季：海面变冷、风浪变大，整根水柱从海面到海底被搅匀，水温和营养盐上下一致。营养盐重新回到有阳光的表层，为来年的水华备好原料。" },
  { from: 2, to: 4, text: "春季：日照变强、风变弱，表层开始变暖、变轻，水柱开始分层。浮游植物留在阳光充足的表层迅速繁殖（春季水华），表层营养盐很快被用掉。" },
  { from: 4, to: 8, text: "夏季：阳光把表层晒暖，暖水浮在冷水上面。温跃层像一块盖子挡住上下混合：表层的营养盐被浮游植物用光，底层的营养盐上不来。" },
  { from: 8, to: 11, text: "秋季：海面降温、风暴增多，表层冷水变重下沉，混合层一点点加深、吃掉温跃层，底层的营养盐开始被翻到表层。" },
];
const phaseOf = (m: number) => PHASES.findIndex((p) => (m >= p.from && m < p.to) || (m + 12 >= p.from && m + 12 < p.to));
const MONTHS = ["1月", "2月", "3月", "4月", "5月", "6月", "7月", "8月", "9月", "10月", "11月", "12月"];

export default function StratificationSketch() {
  const [m, setM] = useState(7); // mid-August
  const [hover, setHover] = useState<number | null>(null); // depth in m
  const svg = useRef<SVGSVGElement>(null);

  const onMove = (e: React.PointerEvent) => {
    const ctm = svg.current!.getScreenCTM();
    if (!ctm) return;
    const y = (e.clientY - ctm.f) / ctm.d; // screen → viewBox, correct even when the plot is letterboxed
    setHover(y >= Y0 && y <= Y1 ? ((y - Y0) / (Y1 - Y0)) * DEPTH : null);
  };

  // layers come from the profile itself: they fade in as the surface–bottom difference grows
  const zc = at(ZC, m), dT = at(TS, m) - at(TB, m);
  const strat = Math.min(1, Math.max(0, (dT - 0.8) / 2.5));
  const top = Math.max(0, zc - 1.6 * W_T), bot = Math.min(DEPTH, zc + 1.6 * W_T);
  const band = (z0: number, z1: number) => ({ x: X0, width: X1 - X0, y: yOf(z0), height: Math.max(0, yOf(z1) - yOf(z0)) });
  // label centres, pushed apart so the three never overlap
  const ly = [(yOf(0) + yOf(top)) / 2, (yOf(top) + yOf(bot)) / 2, (yOf(bot) + yOf(DEPTH)) / 2];
  for (let i = 1; i < 3; i++) ly[i] = Math.max(ly[i], ly[i - 1] + 32);
  for (let i = 1; i >= 0; i--) ly[i] = Math.min(ly[i], ly[i + 1] - 32);
  const label = (y: number, title: string, sub: string, op: number) => (
    <g opacity={op} style={{ pointerEvents: "none" }}>
      <text x={X1 + 12} y={y - 3} className="ss-layer">{title}</text>
      <text x={X1 + 12} y={y + 12} className="ss-sub">{sub}</text>
    </g>
  );
  const phase = phaseOf(m);

  return (
    <figure className="ss">
      <div className="ss-title">海水为什么夏天分层、冬天混合</div>
      <svg ref={svg} viewBox={`0 0 ${W} ${H}`} className="ss-svg" onPointerMove={onMove} onPointerLeave={() => setHover(null)}
        role="img" aria-label={`水柱剖面示意（${MONTHS[Math.round(m) % 12]}）：水温和硝酸盐随深度的变化`}>
        {/* layers */}
        <rect {...band(0, DEPTH)} className="ss-mixed" />
        <g opacity={strat}>
          <rect {...band(0, top)} className="ss-surface" />
          <rect {...band(top, bot)} className="ss-cline" />
          <rect {...band(bot, DEPTH)} className="ss-deep" />
          <line x1={X0} x2={X1} y1={yOf(top)} y2={yOf(top)} className="ss-edge" />
          <line x1={X0} x2={X1} y1={yOf(bot)} y2={yOf(bot)} className="ss-edge" />
        </g>
        {label(ly[0], "表层混合层", "被风浪搅匀，阳光充足", strat)}
        {label(ly[1], "温跃层", "水温骤降，挡住混合", strat)}
        {label(ly[2], "底层", "冷而重，营养盐富集", strat)}
        {label((Y0 + Y1) / 2, "整柱混合", "海面到海底一样冷", 1 - strat)}

        {/* temperature axis (top) */}
        {[0, 5, 10, 15, 20].map((v) => (
          <g key={v}>
            <line x1={xT(v)} x2={xT(v)} y1={Y0} y2={Y0 - 4} className="ss-tick" />
            <text x={xT(v)} y={Y0 - 8} className="ss-num" textAnchor="middle" fill="var(--eco-phys)">{v}</text>
          </g>
        ))}
        <text x={X0} y={14} className="ss-axis" fill="var(--eco-phys)">水温 °C</text>
        {/* nitrate axis (bottom) */}
        {[0, 2, 4, 6, 8, 10].map((v) => (
          <g key={v}>
            <line x1={xN(v)} x2={xN(v)} y1={Y1} y2={Y1 + 4} className="ss-tick" />
            <text x={xN(v)} y={Y1 + 16} className="ss-num" textAnchor="middle" fill="var(--eco-nut)">{v}</text>
          </g>
        ))}
        <text x={X0} y={Y1 + 34} className="ss-axis" fill="var(--eco-nut)">硝酸盐 mmol/m³（浮游植物需要的营养盐）</text>
        {/* depth axis */}
        {[0, 20, 40, 60].map((z) => (
          <g key={z}>
            <line x1={X0 - 4} x2={X0} y1={yOf(z)} y2={yOf(z)} className="ss-tick" />
            <text x={X0 - 7} y={yOf(z) + 3.5} className="ss-num" textAnchor="end">{z ? `${z} m` : "海面"}</text>
          </g>
        ))}
        <rect x={X0} y={Y0} width={X1 - X0} height={Y1 - Y0} className="ss-frame" />
        <text x={X0 + 6} y={Y1 - 7} className="ss-sub">海底 73 m</text>

        {/* profiles */}
        <path d={curve((z) => nitrate(z, m), xN)} className="ss-line" stroke="var(--eco-nut)" />
        <path d={curve((z) => temp(z, m), xT)} className="ss-line" stroke="var(--eco-phys)" />
        <text x={xT(temp(62, m)) + 7} y={yOf(62)} className="ss-curve" fill="var(--eco-phys)">水温</text>
        <text x={xN(nitrate(62, m)) - 7} y={yOf(62)} className="ss-curve" fill="var(--eco-nut)" textAnchor="end">硝酸盐</text>

        {hover !== null && (
          <g style={{ pointerEvents: "none" }}>
            <line x1={X0} x2={X1} y1={yOf(hover)} y2={yOf(hover)} className="ss-cursor" />
            <circle cx={xT(temp(hover, m))} cy={yOf(hover)} r={3.5} fill="var(--eco-phys)" />
            <circle cx={xN(nitrate(hover, m))} cy={yOf(hover)} r={3.5} fill="var(--eco-nut)" />
          </g>
        )}
      </svg>

      <div className="ss-month">
        <input type="range" min={0} max={11.95} step={0.05} value={m} onChange={(e) => setM(+e.target.value)} aria-label="月份" />
        <div className="ss-month-ticks">
          {MONTHS.map((t, i) => <button key={t} type="button" className={Math.round(m) % 12 === i ? "on" : ""} onClick={() => setM(i)}>{t}</button>)}
        </div>
      </div>
      <div className="ss-readout">
        {hover === null
          ? <span className="soft">拖动月份看分层怎样形成和消失，鼠标移到图上可读数</span>
          : <><b>{MONTHS[Math.round(m) % 12]} · {hover.toFixed(0)} m</b>　<span style={{ color: "var(--eco-phys)" }}>水温 {temp(hover, m).toFixed(1)} °C</span>　<span style={{ color: "var(--eco-nut)" }}>硝酸盐 {nitrate(hover, m).toFixed(1)} mmol/m³</span></>}
      </div>
      {/* every phase's text sits in the same grid cell, so the block keeps the height of the longest one */}
      <figcaption className="ss-read">
        {PHASES.map((p, i) => <span key={i} className={i === phase ? "on" : ""} aria-hidden={i !== phase}>{p.text}</span>)}
      </figcaption>
      <div className="ss-note">曲线形状为示意，量级参照北海中部（水深 73 m）。Shoal 用 GOTM 水柱模型逐时算出真实的分层与混合。</div>
    </figure>
  );
}
