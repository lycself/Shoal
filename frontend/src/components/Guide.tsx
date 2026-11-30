import { useEffect, useState } from "react";
import { api } from "../api";
import { Btn } from "./ui";
import { Page, useApp } from "../store";

/**
 * Guided lessons: a ring around a real control of the app and a short note beside it. A step either
 * waits for the learner to do something (its `done` test turns true) or has a "下一步" button.
 */
interface Step {
  target?: string;             // data-guide="…" of the element to ring
  page?: Page;                 // where the step happens ("带我去" when the learner is elsewhere)
  title: string;
  text: string;
  done?: () => boolean;        // the step waits for this; without it the step has a next button
  waiting?: string;            // shown while waiting
}

const has = (g: string) => !!document.querySelector(`[data-guide="${g}"]`);
const projectJobs = () => { const s = useApp.getState(); return Object.values(s.jobs).filter((j) => j.project === s.projectId && j.kind === "run"); };

const busyRuns = () => projectJobs().some((j) => j.status === "running" || j.status === "queued");

const LESSONS: Record<string, { name: string; steps: Step[]; next?: string }> = {
  first: {
    name: "第一课：走一遍研究流程",
    next: "second",
    steps: [
      { target: "hub-site", page: "home", title: "这是你的第一片海", text: "北海北部，水深约 110 米，用的是软件自带的离线数据，不用联网。右边是站点位置和这片海的简要说明；新建真实海区的项目时，这里还会画出实测的冬季和夏季水温剖面。一个项目就是一片海。" },
      { target: "hub-step-1", page: "home", title: "研究流程", text: "左边从上到下就是一次研究的顺序：站点与物理 → 食物网配置 → 实验与运行 → 结果分析 → 验证与稳态。每一步下面有一句话说明它是干什么的。点第 1 步的“查看”。", done: () => useApp.getState().page === "site" },
      { target: "site-hint", page: "site", title: "站点与物理", text: "这一页是这片海的物理环境。右侧的标签页展示站点位置、天气强迫、实测剖面（真实海区才有）和垂向网格。左边是模拟设置，每一项下面都有一句白话说明它对模拟有什么影响。离线算例只预热 2 年，做正式研究时要加到 15–20 年。" },
      { target: "exp-run", page: "experiments", title: "运行一组实验", text: "项目里已经有一组“低营养级基线”实验：只有营养盐和浮游生物，没有鱼和底栖。点“全部运行”。", done: () => busyRuns() || has("exp-compare-ready") },
      { target: "exp-table", page: "experiments", title: "等它算完", text: "运行在这里排队和计算，离线算例一两分钟就好。下方状态栏也能看到进度。算完以后，“对比结果”会变成蓝色主按钮。", done: () => has("exp-compare-ready"), waiting: "正在运行……算完会自动进入下一步" },
      { target: "exp-compare-ready", page: "experiments", title: "看结果", text: "点“对比结果”。", done: () => useApp.getState().page === "results" },
      { target: "results-main", page: "results", title: "读结果", text: "点上方的“时间–深度”标签：横轴是一年，纵轴从海面到海底，颜色是数值，点线是混合层底。冬天风浪把水搅到很深，夏天只剩表层几十米。每张图右上角的书本按钮打开读图说明，解释这张图说明了什么、为什么。" },
      { title: "第一课完成", text: "你已经走完一圈：站点 → 实验 → 结果。下一课自己设计一组对照实验：选一个基准，每个对照只改一处。" },
    ],
  },
  second: {
    name: "第二课：自己设计一组对照",
    steps: [
      { target: "new-exp", page: "experiments", title: "新建实验", text: "点右上角的“新实验…”。", done: () => has("new-exp-modal") },
      { target: "new-exp-modal", page: "experiments", title: "基准 + 只改一处", text: "“基准”选只有低营养级的那个配置，“只改哪一处”选“加入或拿掉某类生物”。软件会生成三个对照：只加底栖、只加鱼、两者都加，每个只比基准多改了一处。点“创建实验”。", done: () => !has("new-exp-modal") },
      { target: "exp-run", page: "experiments", title: "运行", text: "新实验已经选中。基准在第一课已经算过，不用重算：点“运行其余配置”，另外三个会并行计算。", done: () => busyRuns() || has("exp-compare-ready") },
      { target: "exp-table", page: "experiments", title: "等它算完", text: "表格第一行标着“基准”，其余每行都和它比较。", done: () => has("exp-compare-ready"), waiting: "正在运行……算完会自动进入下一步" },
      { target: "exp-compare-ready", page: "experiments", title: "对比结果", text: "点“对比结果”。", done: () => useApp.getState().page === "results" },
      { target: "results-main", page: "results", title: "读对比", text: "“指标对比”里每个指标都写着相对基准变了多少，基准写在左侧运行列表上方。往下看读图说明：它列出变化最大的指标，并给出可能的机制，比如鱼吃掉浮游动物、浮游植物反而增加。结论由你来下。" },
      { title: "第二课完成", text: "接下来可以在“食物网配置”里改任何参数后另存一份，再组成对照；要把一个参数取几档，或两个参数组合成相图，用实验页右上角的“参数扫描…”。" },
    ],
  },
};

export async function startLesson(id: string) {
  const s = useApp.getState();
  if (id === "first") {
    // the first lesson runs on the built-in offline case: no download, a few minutes of computing
    const found = s.projects.find((p) => p.name.startsWith("第一课"));
    let pid = found?.id;
    if (!pid) {
      try {
        const p = await api.post<any>("/projects", { name: "第一课：北海北部（离线算例）", designs: ["baseline"], hosts: ["ersem"], offline: true });
        pid = p.id;
        await s.refreshProjects();
      } catch (e: any) { s.toast(String(e.message), "bad"); return; }
    }
    await s.openProject(pid!);
    s.setPage("home");
  }
  s.setGuide({ lesson: id, step: 0 });
}

export function GuideLayer() {
  const { guide, setGuide, page, setPage } = useApp();
  const [rect, setRect] = useState<DOMRect | null>(null);
  const [, tick] = useState(0);
  const lesson = guide ? LESSONS[guide.lesson] : null;
  const step = lesson?.steps[guide!.step];
  // follow the target as the page lays out, and advance when a waiting step's condition comes true
  useEffect(() => {
    if (!step) return;
    const t = setInterval(() => {
      const el = step.target ? document.querySelector(`[data-guide="${step.target}"]`) : null;
      const r = el?.getBoundingClientRect() ?? null;
      setRect((old) => (r && old && r.x === old.x && r.y === old.y && r.width === old.width && r.height === old.height ? old : r && r.width ? r : null));
      if (step.done?.()) { const g = useApp.getState().guide; if (g) setGuide({ ...g, step: g.step + 1 }); }
      tick((n) => n + 1);
    }, 300);
    return () => clearInterval(t);
  }, [guide?.lesson, guide?.step]);
  useEffect(() => {
    if (!step?.target) return;
    document.querySelector(`[data-guide="${step.target}"]`)?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [guide?.step, rect == null]);
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "Escape" && useApp.getState().guide) setGuide(null); };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, []);
  if (!guide || !lesson || !step) return null;
  const last = guide.step === lesson.steps.length - 1;
  const elsewhere = !!step.page && step.page !== page;
  const go = () => step.page && setPage(step.page);
  // the note sits beside the ring: right of it when there is room, otherwise below or above
  const W = 340, vw = window.innerWidth, vh = window.innerHeight;
  let pos: React.CSSProperties = { left: vw / 2 - W / 2, top: vh / 2 - 90 };
  if (rect && rect.height > vh * 0.6) pos = { left: vw - W - 24, top: vh - 280 };  // a whole pane: the corner, not over its tabs
  else if (rect) {
    if (rect.right + W + 20 < vw) pos = { left: rect.right + 14, top: Math.max(12, Math.min(vh - 220, rect.top)) };
    // a wide target (a header, a table): put the note below it on the right, clear of tab bars on the left
    else if (rect.bottom + 200 < vh) pos = { left: rect.width > vw / 2 ? vw - W - 24 : Math.max(12, Math.min(vw - W - 12, rect.left)), top: rect.bottom + (rect.width > vw / 2 ? 44 : 12) };
    else pos = { left: Math.max(12, Math.min(vw - W - 12, rect.left)), top: Math.max(12, rect.top - 210) };
  }
  return (
    <>
      {rect && <div className="guide-ring" style={{ left: rect.left - 4, top: rect.top - 4, width: rect.width + 8, height: rect.height + 8 }} />}
      <div className="guide-card" style={pos} role="dialog" aria-label={lesson.name}>
        <div className="g-kicker">{lesson.name} · {guide.step + 1}/{lesson.steps.length}</div>
        <div className="g-title">{step.title}</div>
        <div>{step.text}</div>
        <div className="g-actions">
          {elsewhere ? <Btn size="sm" variant="primary" onClick={go}>带我去</Btn>
            : last ? (lesson.next ? <Btn size="sm" variant="primary" onClick={() => startLesson(lesson.next!)}>开始下一课</Btn> : <Btn size="sm" variant="primary" onClick={() => setGuide(null)}>完成</Btn>)
            : step.done ? <span className="g-wait">{step.waiting ?? "等你操作……"}</span>
            : <Btn size="sm" variant="primary" onClick={() => setGuide({ ...guide, step: guide.step + 1 })}>下一步</Btn>}
          <span className="grow" />
          {guide.step > 0 && !last && <Btn size="sm" variant="ghost" onClick={() => setGuide({ ...guide, step: guide.step - 1 })}>上一步</Btn>}
          {step.done && !elsewhere && <Btn size="sm" variant="ghost" onClick={() => setGuide({ ...guide, step: guide.step + 1 })}>跳过</Btn>}
          <Btn size="sm" variant="ghost" onClick={() => setGuide(null)}>{last ? "关闭" : "退出"}</Btn>
        </div>
      </div>
    </>
  );
}

export const LESSON_LIST = Object.entries(LESSONS).map(([id, l]) => ({ id, name: l.name }));
