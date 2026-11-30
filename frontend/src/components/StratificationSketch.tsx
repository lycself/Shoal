import { useEffect, useRef, useState } from "react";
import { Seg } from "./ui";

/* A sketch of one temperate shelf water column (shapes illustrative, magnitudes like the central
   North Sea, 73 m): summer stratification versus winter mixing. Temperature and nitrate are smooth
   tanh profiles whose parameters slide between the two seasons, so the hover readout and the
   season animation share one formula. */

type Season = "summer" | "winter";
const DEPTH = 73;
const P = {
  summer: { ts: 16.8, tb: 8.0, ns: 0.2, nb: 7.5 },
  winter: { ts: 7.2, tb: 7.2, ns: 8.5, nb: 8.5 },
};
const lerp = (a: number, b: number, t: number) => a + (b - a) * t;
const temp = (z: number, t: number) => {
  const ts = lerp(P.summer.ts, P.winter.ts, t), tb = lerp(P.summer.tb, P.winter.tb, t);
  return tb + (ts - tb) * 0.5 * (1 - Math.tanh((z - 22) / 3.5));
};
const nitrate = (z: number, t: number) => {
  const ns = lerp(P.summer.ns, P.winter.ns, t), nb = lerp(P.summer.nb, P.winter.nb, t);
  return ns + (nb - ns) * 0.5 * (1 + Math.tanh((z - 26) / 4.5));
};

// plot frame in viewBox units; layer labels sit in a gutter to the right so they never cover a curve
const W = 460, H = 392, X0 = 44, X1 = 318, Y0 = 44, Y1 = 352;
const yOf = (z: number) => Y0 + (z / DEPTH) * (Y1 - Y0);
const xT = (v: number) => X0 + (v / 20) * (X1 - X0);
const xN = (v: number) => X0 + (v / 10) * (X1 - X0);
const curve = (f: (z: number) => number, x: (v: number) => number) => {
  let d = "";
  for (let z = 0; z <= DEPTH; z += 0.5) d += `${d ? "L" : "M"}${x(f(z)).toFixed(1)},${yOf(z).toFixed(1)}`;
  return d;
};

const READ = {
  summer: "夏季：阳光把表层海水晒暖，暖水轻，浮在冷水上面。中间的温跃层像一块盖子挡住上下混合：表层的营养盐被浮游植物用光，底层的营养盐上不来。",
  winter: "冬季：海面变冷、风浪变大，整根水柱从海面到海底被搅匀，水温和营养盐上下一致。营养盐重新回到有阳光的表层，为来年春季的水华备好原料。",
};

export default function StratificationSketch() {
  const [season, setSeason] = useState<Season>("summer");
  const [t, setT] = useState(0); // 0 = summer, 1 = winter
  const [hover, setHover] = useState<number | null>(null); // depth in m
  const tRef = useRef(0);
  const svg = useRef<SVGSVGElement>(null);

  useEffect(() => {
    const to = season === "summer" ? 0 : 1, from = tRef.current;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) { tRef.current = to; setT(to); return; }
    let raf = 0; const start = performance.now();
    const step = (now: number) => {
      const k = Math.min(1, (now - start) / 650), e = k < 0.5 ? 2 * k * k : 1 - (-2 * k + 2) ** 2 / 2;
      tRef.current = lerp(from, to, e); setT(tRef.current);
      if (k < 1) raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [season]);

  const onMove = (e: React.PointerEvent) => {
    const m = svg.current!.getScreenCTM();
    if (!m) return;
    const y = (e.clientY - m.f) / m.d; // screen → viewBox, correct even when the plot is letterboxed
    setHover(y >= Y0 && y <= Y1 ? ((y - Y0) / (Y1 - Y0)) * DEPTH : null);
  };

  const s = 1 - t; // summer layers fade out as winter mixing fades in
  const band = (z0: number, z1: number) => ({ x: X0, width: X1 - X0, y: yOf(z0), height: yOf(z1) - yOf(z0) });
  const label = (z0: number, z1: number, title: string, sub: string, op: number) => (
    <g opacity={op} style={{ pointerEvents: "none" }}>
      <text x={X1 + 12} y={(yOf(z0) + yOf(z1)) / 2 - 3} className="ss-layer">{title}</text>
      <text x={X1 + 12} y={(yOf(z0) + yOf(z1)) / 2 + 12} className="ss-sub">{sub}</text>
    </g>
  );

  return (
    <figure className="ss">
      <div className="ss-head">
        <div className="ss-title">海水为什么夏天分层、冬天混合</div>
        <Seg size="sm" value={season} onChange={setSeason} options={[["summer", "夏季"], ["winter", "冬季"]]} />
      </div>
      <svg ref={svg} viewBox={`0 0 ${W} ${H}`} className="ss-svg" onPointerMove={onMove} onPointerLeave={() => setHover(null)}
        role="img" aria-label="水柱剖面示意：水温和硝酸盐随深度的变化">
        {/* layers */}
        <rect {...band(0, 17)} className="ss-surface" opacity={s} />
        <rect {...band(17, 29)} className="ss-cline" opacity={s} />
        <rect {...band(29, DEPTH)} className="ss-deep" opacity={s} />
        <rect {...band(0, DEPTH)} className="ss-mixed" opacity={t} />
        <g opacity={s}>
          <line x1={X0} x2={X1} y1={yOf(17)} y2={yOf(17)} className="ss-edge" />
          <line x1={X0} x2={X1} y1={yOf(29)} y2={yOf(29)} className="ss-edge" />
        </g>
        {label(0, 17, "表层混合层", "被风浪搅匀，阳光充足", s)}
        {label(17, 29, "温跃层", "水温骤降，挡住混合", s)}
        {label(29, DEPTH, "底层", "冷而重，营养盐富集", s)}
        {label(0, DEPTH, "整柱混合", "海面到海底一样冷", t)}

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
        <path d={curve((z) => nitrate(z, t), xN)} className="ss-line" stroke="var(--eco-nut)" />
        <path d={curve((z) => temp(z, t), xT)} className="ss-line" stroke="var(--eco-phys)" />
        <text x={xT(temp(62, t)) + 7} y={yOf(62)} className="ss-curve" fill="var(--eco-phys)">水温</text>
        <text x={xN(nitrate(62, t)) - 7} y={yOf(62)} className="ss-curve" fill="var(--eco-nut)" textAnchor="end">硝酸盐</text>

        {hover !== null && (
          <g style={{ pointerEvents: "none" }}>
            <line x1={X0} x2={X1} y1={yOf(hover)} y2={yOf(hover)} className="ss-cursor" />
            <circle cx={xT(temp(hover, t))} cy={yOf(hover)} r={3.5} fill="var(--eco-phys)" />
            <circle cx={xN(nitrate(hover, t))} cy={yOf(hover)} r={3.5} fill="var(--eco-nut)" />
          </g>
        )}
      </svg>
      <div className="ss-readout">
        {hover === null
          ? <span className="soft">把鼠标移到图上，读出任一深度的水温和硝酸盐</span>
          : <><b>{hover.toFixed(0)} m</b>　<span style={{ color: "var(--eco-phys)" }}>水温 {temp(hover, t).toFixed(1)} °C</span>　<span style={{ color: "var(--eco-nut)" }}>硝酸盐 {nitrate(hover, t).toFixed(1)} mmol/m³</span></>}
      </div>
      <figcaption className="ss-read">{READ[season]}</figcaption>
      <div className="ss-note">曲线形状为示意，量级参照北海中部（水深 73 m）。Shoal 用 GOTM 水柱模型逐时算出真实的分层与混合。</div>
    </figure>
  );
}
