import { Fragment, useEffect, useState } from "react";
import { api } from "../api";
import { ask } from "../dialog";
import { useApp } from "../store";
import { Btn, IconBtn, Loading, Modal, Notice, Progress, Seg, Tabs, useAsync } from "../components/ui";

type Tab = "users" | "resources" | "system";

/** Server administration (role admin): users, compute / storage allocation, system. Usage only, never content. */
export default function AdminPage() {
  const me = useApp((s) => s.me);
  const [tab, setTab] = useState<Tab>("users");
  if (me?.mode !== "server" || me.user?.role !== "admin") return <div className="page"><Notice kind="warn">只有服务器管理员可以打开这一页。</Notice></div>;
  return (
    <div className="page" style={{ maxWidth: 1400 }}>
      <div className="page-header">
        <div><div className="page-title">服务器管理</div>
          <div className="page-hint">分配算力和存储、管理账号。这里只显示用量（磁盘、运行数、CPU 时长），看不到任何人的项目内容。</div></div>
      </div>
      <Tabs value={tab} onChange={setTab} tabs={[{ id: "users", label: "用户" }, { id: "resources", label: "资源" }, { id: "system", label: "系统" }]} />
      <div style={{ paddingTop: 16 }}>
        {tab === "users" && <Users />}
        {tab === "resources" && <Resources />}
        {tab === "system" && <System />}
      </div>
    </div>
  );
}

const when = (s?: string | null) => (s ? s.replace("T", " ").slice(0, 16) : "—");

function Users() {
  const { toast, me } = useApp();
  const list = useAsync(() => api.get<any[]>("/admin/users"), []);
  const res = useAsync(() => api.get<any>("/admin/resources"), []);
  const [edit, setEdit] = useState<any>(null);
  const [email, setEmail] = useState<any>(null);
  const mode = res.data?.settings?.compute_mode;
  if (list.loading && !list.data) return <Loading />;
  if (list.error) return <Notice kind="danger">{list.error}</Notice>;
  const act = async (fn: () => Promise<any>, ok: string) => {
    try { const r = await fn(); toast(r?.message ?? ok, "ok"); list.reload(); } catch (e: any) { toast(e.message, "bad"); }
  };
  return (
    <>
      <table className="table">
        <thead><tr>
          <th>用户</th><th style={{ width: 56 }}>状态</th><th style={{ width: 130 }}>磁盘</th><th style={{ width: 80 }}>项目 / 运行</th>
          <th style={{ width: 90 }}>运行中 / 排队</th><th style={{ width: 76 }} data-tip="最近 30 天所有运行的 CPU 时长">30 天 CPU 时</th>
          <th style={{ width: 120 }}>{mode === "manual" ? "并行上限" : "权重 / 保证 / 封顶"}</th><th style={{ width: 70 }} data-tip="命令行 / AI 工具授权数 · 最近 30 天调用次数">授权 · 调用</th>
          <th style={{ width: 84 }}>最后登录</th><th style={{ width: 64 }} />
        </tr></thead>
        <tbody>
          {(list.data ?? []).map((u) => (
            <tr key={u.id} style={u.status !== "active" ? { opacity: 0.55 } : undefined}>
              <td><div style={{ color: "var(--fg-strong)" }}>{u.display_name} <span className="soft mono small">{u.username}</span>{u.role === "admin" && <span className="badge" style={{ marginLeft: 6 }}>管理员</span>}</div><div className="soft small">{u.email}</div></td>
              <td className="small">{u.status === "active" ? "正常" : "已停用"}</td>
              <td>
                <div className="row"><Progress value={Math.min(1, u.used_gb / Math.max(0.01, u.quota_gb))} style={{ flex: 1 }} /><span className="small num">{u.used_gb.toFixed(1)}/{u.quota_gb}</span></div>
                {u.trash_gb > 0.05 && <div className="soft small">回收站 {u.trash_gb.toFixed(1)} GB</div>}
              </td>
              <td className="small num">{u.n_projects} / {u.n_runs}</td>
              <td className="small num">{u.running} / {u.queued}{mode === "dynamic" && u.share ? <span className="soft">（份额 {u.share}）</span> : null}</td>
              <td className="small num">{u.cpu_hours_30d}</td>
              <td className="small">{mode === "manual"
                ? (u.run_cap ?? <span className="soft">默认 {res.data?.settings?.default_run_cap}</span>)
                : <>{u.weight ?? <span className="soft">{res.data?.settings?.default_weight}</span>} / {u.pinned_slots ?? 0} / {u.run_cap ?? "—"}</>}</td>
              <td className="small num">{u.grants} · {u.calls_30d}</td>
              <td className="soft small num" title={when(u.last_login_at)}>{u.last_login_at ? when(u.last_login_at).slice(5) : "—"}</td>
              <td><div className="row wrap" style={{ gap: 2 }}>
                <IconBtn icon="settings" size="sm" title="分配算力和存储" onClick={() => setEdit({ ...u })} />
                <IconBtn icon="mail" size="sm" title="修改邮箱（学生毕业后邮箱失效时）" onClick={() => setEmail({ id: u.id, email: u.email, name: u.display_name })} />
                <IconBtn icon="key" size="sm" title="重置密码：临时密码只发到用户邮箱，你看不到" onClick={async () => {
                  if (!(await ask(`重置 ${u.display_name} 的密码？临时密码会发到 ${u.email}，你看不到它；该用户所有设备上的登录和命令行 / AI 工具授权都会失效。`, { ok: "重置密码" }))) return;
                  act(() => api.post(`/admin/users/${u.id}/reset-password`), "已重置");
                }} />
                {u.id !== me?.user?.id && (u.status === "active"
                  ? <IconBtn icon="circle-slash" size="sm" danger title="停用账号" onClick={async () => {
                    if (!(await ask(`停用 ${u.display_name}？他会立即退出登录，排队中的计算会取消（正在运行的会跑完），数据保留。`, { danger: true, ok: "停用" }))) return;
                    act(() => api.post(`/admin/users/${u.id}/status`, { status: "disabled" }), "已停用");
                  }} />
                  : <IconBtn icon="pass" size="sm" title="启用账号" onClick={() => act(() => api.post(`/admin/users/${u.id}/status`, { status: "active" }), "已启用")} />)}
              </div></td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="hint" style={{ marginTop: 10 }}>新账号由用户自己用学校邮箱注册；管理员账号只能在服务器上用 <code>python -m shoal.admin create-admin</code> 创建。</div>
      {edit && <AllocationDialog u={edit} mode={mode} settings={res.data?.settings} onClose={() => setEdit(null)} onSaved={() => { setEdit(null); list.reload(); res.reload(); }} />}
      {email && (
        <Modal title={`修改邮箱：${email.name}`} icon="mail" onClose={() => setEmail(null)} width={460}
          footer={<Btn variant="primary" onClick={async () => { await act(() => api.post(`/admin/users/${email.id}/email`, { email: email.email }), "邮箱已修改"); setEmail(null); }}>保存</Btn>}>
          <div className="form"><span className="label">新邮箱</span><span className="control"><input className="input" value={email.email} onChange={(e) => setEmail({ ...email, email: e.target.value })} /></span>
            <span /><span className="hint">管理员修改邮箱不需要验证码，也不限学校邮箱：用于学生毕业后学校邮箱失效的情况。</span></div>
        </Modal>
      )}
    </>
  );
}

function AllocationDialog({ u, mode, settings, onClose, onSaved }: { u: any; mode: string; settings: any; onClose: () => void; onSaved: () => void }) {
  const [f, setF] = useState({ quota_gb: u.quota_custom ? String(u.quota_gb) : "", run_cap: u.run_cap ?? "", weight: u.weight ?? "", pinned_slots: u.pinned_slots ?? "" });
  const [err, setErr] = useState("");
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value });
  const save = async () => {
    try { await api.patch(`/admin/users/${u.id}`, f); onSaved(); } catch (e: any) { setErr(e.message); }
  };
  return (
    <Modal title={`分配：${u.display_name}`} icon="settings" onClose={onClose} width={520} footer={<Btn variant="primary" onClick={save}>保存</Btn>}>
      <div className="form">
        <span className="label">磁盘配额</span><span className="control"><input className="input num" value={f.quota_gb} onChange={set("quota_gb")} placeholder={`留空 = 默认 ${settings?.default_quota_gb} GB`} /><span className="unit">GB</span></span>
        <span className="label">并行上限</span><span className="control"><input className="input num" value={f.run_cap} onChange={set("run_cap")} placeholder={mode === "manual" ? `留空 = 默认 ${settings?.default_run_cap} 个` : "留空 = 不封顶"} /><span className="unit">个</span></span>
        <span className="label">权重</span><span className="control"><input className="input num" value={f.weight} onChange={set("weight")} placeholder={`留空 = 默认 ${settings?.default_weight}`} disabled={mode === "manual"} /><span className="unit" /></span>
        <span className="label">保证份额</span><span className="control"><input className="input num" value={f.pinned_slots} onChange={set("pinned_slots")} placeholder="留空 = 0" disabled={mode === "manual"} /><span className="unit">个</span></span>
        <span /><span className="hint">{mode === "manual"
          ? "当前是手动模式：每人最多同时运行“并行上限”个运行，其余设置不生效。"
          : "当前是动态模式：先满足“保证份额”，剩下的槽位按权重在有任务的用户之间分配；“并行上限”是可选的封顶。权重 2 的人分到的大约是权重 1 的两倍。"}</span>
        {err && <><span /><Notice kind="danger">{err}</Notice></>}
      </div>
    </Modal>
  );
}

function Resources() {
  const { toast } = useApp();
  const res = useAsync(() => api.get<any>("/admin/resources"), []);
  const [f, setF] = useState<any>(null);
  useEffect(() => { if (res.data && !f) setF({ ...res.data.settings }); }, [res.data]);
  useEffect(() => { const t = setInterval(res.reload, 5000); return () => clearInterval(t); }, []);
  if (!res.data || !f) return <Loading />;
  const d = res.data, hw = d.hardware, sc = d.scheduler, max = d.limits.max_slots;
  const dirty = JSON.stringify(f) !== JSON.stringify(d.settings);
  const num = (k: string, step = 1) => <input className="input num" type="number" step={step} value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value === "" ? "" : +e.target.value })} />;
  const save = async () => {
    try { const s = await api.put("/admin/settings", f); setF({ ...s }); toast("已保存，立即生效", "ok"); res.reload(); } catch (e: any) { toast(e.message, "bad"); }
  };
  const bench = d.benchmark?.results as any[] | undefined;
  const bestN = bench?.length ? bench.reduce((a, b) => (b.runs_per_hour > a.runs_per_hour ? b : a)).n : null;
  return (
    <div className="col" style={{ gap: 24 }}>
      <div className="section">
        <div className="section-header"><h3>算力</h3></div>
        <div className="form">
          <span className="label">分配方式</span>
          <span className="control"><Seg value={f.compute_mode} onChange={(v) => setF({ ...f, compute_mode: v })} options={[["dynamic", "动态"], ["manual", "手动"]]} /></span>
          <span /><span className="hint">{f.compute_mode === "dynamic"
            ? "动态：全站槽位在当前有任务的用户之间按权重平分；只有一个人在跑时可以用满。不会打断正在运行的模型，份额变化后，下一个空出的槽位给离自己份额最远的人。"
            : "手动：每人最多同时运行的数量固定（在“用户”页逐个设置，没设的用下面的默认值）；所有人的上限加起来超过全站槽位时排队。"}</span>
          <span className="label">全站并行运行数</span>
          <span className="control">{num("global_slots")}<span className="unit">个（1–{max}）</span></span>
          <span /><span className="hint">本机 {hw.cpu_physical} 物理核 / {hw.cpu_logical} 线程；一个运行占一个线程。{hw.cpu_logical > hw.cpu_physical
            ? `超过 ${hw.cpu_physical} 个运行时会共用物理核（超线程）：单个运行变慢，总吞吐量只略有提高。`
            : "留出的线程给网页、结果分析和系统。"}</span>
          {f.compute_mode === "manual" ? <><span className="label">新用户默认上限</span><span className="control">{num("default_run_cap")}<span className="unit">个</span></span></>
            : <><span className="label">默认权重</span><span className="control">{num("default_weight", 0.5)}<span className="unit" /></span></>}
          <span className="label">同时进行的结果分析</span><span className="control">{num("analysis_concurrency")}<span className="unit">个</span></span>
          <span /><span className="hint">打开大的结果文件（几百 MB）很占内存，限制同时进行的数量，避免拖慢整台机器。</span>
          <span className="label">每个授权每小时最多提交</span><span className="control">{num("grant_runs_per_hour")}<span className="unit">个运行</span></span>
          <span /><span className="hint">命令行和 AI 工具（MCP）每个授权的提交上限，防止脚本或 AI 失控。</span>
        </div>
        {bench?.length ? (
          <div style={{ marginTop: 14 }}>
            <div className="small muted" style={{ marginBottom: 6 }}>本机吞吐量测试（{d.benchmark.case}，{when(d.benchmark.date)}）：并行数越多，单个运行越慢；总吞吐量在物理核用满后基本不再增加。</div>
            <table className="table" style={{ maxWidth: 560 }}>
              <thead><tr><th>同时运行</th><th>单个运行耗时</th><th>每小时完成</th></tr></thead>
              <tbody>{bench.map((b) => (
                <tr key={b.n} style={b.n === bestN ? { fontWeight: 600 } : undefined}><td className="num">{b.n}</td><td className="num">{(b.seconds_per_run / 60).toFixed(1)} 分钟</td><td className="num">{b.runs_per_hour.toFixed(1)} 个{b.n === bestN ? "（最高）" : ""}</td></tr>
              ))}</tbody>
            </table>
          </div>
        ) : <div className="hint" style={{ marginTop: 10 }}>还没有吞吐量测试结果。在服务器上运行 <code>.venv/bin/python scripts/bench_parallel.py</code>，结果会显示在这里，用来决定全站并行运行数。</div>}
      </div>

      <div className="section">
        <div className="section-header"><h3>存储</h3></div>
        <div className="form">
          <span className="label">默认配额</span><span className="control">{num("default_quota_gb")}<span className="unit">GB / 人</span></span>
          <span className="label">磁盘剩余下限</span><span className="control">{num("disk_floor_gb")}<span className="unit">GB</span></span>
          <span /><span className="hint">磁盘剩余空间低于它时，所有人都不能提交新的计算（正在运行的不受影响）。</span>
          <span className="label">回收站保留</span><span className="control">{num("trash_days")}<span className="unit">天</span></span>
          <span className="label">共享缓存上限</span><span className="control">{num("cache_cap_gb", 0.5)}<span className="unit">GB（当前 {d.cache_gb} GB）</span></span>
        </div>
        {d.overcommitted && <Notice kind="warn" icon="warning" style={{ marginTop: 10 }}>所有人的配额加起来 {d.quota_total_gb} GB，超过了磁盘可分配的 {d.quota_room_gb} GB（总量减去缓存上限和剩余下限）。这只是提醒：大家不会同时用满时可以这样设。</Notice>}
      </div>

      <div className={`save-bar ${dirty ? "show" : ""}`} aria-hidden={!dirty}>
        <span className="warn-text">有未保存的修改</span><span className="grow" />
        <Btn onClick={() => setF({ ...d.settings })}>放弃修改</Btn>
        <Btn variant="primary" icon="save" onClick={save}>保存</Btn>
      </div>

      <div className="section">
        <div className="section-header"><h3>实时状态</h3></div>
        <div className="kv" style={{ maxWidth: 640 }}>
          {[["槽位", `${sc.running} / ${sc.global_slots} 在用，${sc.queued} 个排队`], ["单个运行（中位数）", `${Math.round(sc.avg_unit_s / 60)} 分钟`],
            ["CPU", `${hw.cpu_percent}%${hw.load?.length ? `，负载 ${hw.load.join(" / ")}` : ""}`], ["内存", `可用 ${hw.memory_available_gb} / ${hw.memory_total_gb} GB`],
            ["磁盘", `剩余 ${hw.disk_free_gb} / ${hw.disk_total_gb} GB`]].map(([k, v]) => <Fragment key={k}><span className="k">{k}</span><span className="v">{v}</span></Fragment>)}
        </div>
        {sc.users.length > 0 && (
          <table className="table" style={{ maxWidth: 640, marginTop: 12 }}>
            <thead><tr><th>用户</th><th>运行中</th><th>排队</th><th>目标份额</th></tr></thead>
            <tbody>{sc.users.map((u: any) => <tr key={u.user_id}><td>{u.name}</td><td className="num">{u.running}</td><td className="num">{u.queued}</td><td className="num">{u.share}</td></tr>)}</tbody>
          </table>
        )}
      </div>
    </div>
  );
}

function System() {
  const { toast } = useApp();
  const sys = useAsync(() => api.get<any>("/admin/system"), []);
  if (sys.loading && !sys.data) return <Loading />;
  if (sys.error) return <Notice kind="danger">{sys.error}</Notice>;
  const d = sys.data;
  const run = async (fn: () => Promise<any>) => { try { const r = await fn(); toast(r?.message ?? "完成", "ok"); sys.reload(); } catch (e: any) { toast(e.message, "bad"); } };
  return (
    <div className="col" style={{ gap: 24 }}>
      <div className="section">
        <div className="section-header"><h3>服务</h3></div>
        <div className="kv" style={{ maxWidth: 760 }}>
          {[["Shoal", d.version], ["访问地址", d.public_url || "（未设置 SHOAL_PUBLIC_URL）"], ["GOTM", `${d.kernel.gotm ?? "?"}${d.kernel.gotm_available ? "" : "（找不到可执行文件）"}`],
            ["FABM", d.kernel.fabm ?? "?"], ["pyfabm", d.kernel.pyfabm_available ? "可用" : "不可用"], ["内核编译时间", d.kernel.built ?? "—"],
            ["磁盘", `剩余 ${d.disk.free_gb} / ${d.disk.total_gb} GB`]].map(([k, v]) => <Fragment key={k}><span className="k">{k}</span><span className="v mono">{v}</span></Fragment>)}
        </div>
      </div>
      <div className="section">
        <div className="section-header"><h3>邮件</h3></div>
        <div className="form">
          <span className="label">状态</span><span className="control">{d.mail.issue ? <span className="danger-text">{d.mail.issue}</span> : d.mail.mode === "log" ? "日志模式（邮件只写进 workspace/mail-log，不真正发送）" : `已配置：${d.mail.host}，发件人 ${d.mail.from}`}</span>
          <span /><span className="control"><Btn icon="mail" disabled={!!d.mail.issue} onClick={() => run(() => api.post("/admin/mail-test"))}>给自己发一封测试邮件</Btn></span>
        </div>
      </div>
      <div className="section">
        <div className="section-header"><h3>共享缓存与维护</h3></div>
        <div className="form">
          <span className="label">缓存</span><span className="control">{d.cache_gb} GB（ERA5、WOA、ETOPO 等公共数据，所有用户共用，不计入配额）
            <Btn icon="trash" onClick={async () => { if (await ask("清空共享缓存？之后用到这些数据时会重新下载。", { ok: "清空" })) run(() => api.post("/admin/cache/clear")); }}>清空</Btn></span>
          <span className="label">每日维护</span><span className="control">清理过期回收站、重新统计用量、裁剪缓存
            <Btn icon="run-all" onClick={() => run(() => api.post("/admin/maintenance"))}>立即执行</Btn></span>
          {d.cli && <><span className="label">命令行程序包</span><span className="control">{d.cli.latest ? `推荐版本 ${d.cli.latest}；可下载：${d.cli.versions.join("、") || "无"}` : "服务器上还没有命令行程序包（见部署文档 §11.7）"}</span></>}
        </div>
      </div>
      <div className="section">
        <div className="section-header"><h3>登录记录（最近 500 条）</h3></div>
        <div style={{ maxHeight: 320, overflow: "auto" }}>
          <table className="table"><thead><tr><th style={{ width: 140 }}>时间</th><th>账号</th><th style={{ width: 90 }}>结果</th><th style={{ width: 130 }}>IP</th><th>浏览器</th></tr></thead>
            <tbody>{d.login_audit.map((a: any) => (
              <tr key={a.id}><td className="soft small num">{when(a.at)}</td><td className="small">{a.username || a.identifier}</td>
                <td className={`small ${a.outcome === "failed" ? "danger-text" : ""}`}>{({ success: "登录", failed: "失败", register: "注册", reset: "找回密码", disabled: "已停用" } as any)[a.outcome] ?? a.outcome}</td>
                <td className="soft small mono">{a.ip}</td><td className="soft small"><div className="ellipsis" style={{ maxWidth: 360 }} title={a.user_agent}>{a.user_agent}</div></td></tr>
            ))}</tbody></table>
        </div>
      </div>
      <div className="section">
        <div className="section-header"><h3>管理操作记录</h3></div>
        <div style={{ maxHeight: 280, overflow: "auto" }}>
          <table className="table"><thead><tr><th style={{ width: 140 }}>时间</th><th style={{ width: 110 }}>操作人</th><th style={{ width: 140 }}>操作</th><th style={{ width: 110 }}>对象</th><th>内容</th></tr></thead>
            <tbody>{d.admin_actions.map((a: any) => (
              <tr key={a.id}><td className="soft small num">{when(a.at)}</td><td className="small">{a.admin}</td><td className="small">{a.action}</td><td className="small">{a.target}</td><td className="soft small mono"><div className="ellipsis" style={{ maxWidth: 420 }} title={a.detail}>{a.detail}</div></td></tr>
            ))}</tbody></table>
        </div>
      </div>
    </div>
  );
}
