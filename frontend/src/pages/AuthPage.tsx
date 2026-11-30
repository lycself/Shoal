import { useEffect, useState } from "react";
import { api } from "../api";
import { Btn, Logo, Notice } from "../components/ui";
import StratificationSketch from "../components/StratificationSketch";
import { Me } from "../store";

type Mode = "login" | "register" | "reset";

function useCountdown(): [number, () => void] {
  const [left, setLeft] = useState(0);
  useEffect(() => {
    if (left <= 0) return;
    const t = setTimeout(() => setLeft(left - 1), 1000);
    return () => clearTimeout(t);
  }, [left]);
  return [left, () => setLeft(60)];
}

function Field({ label, hint, focusHint, aside, children }: { label: string; hint?: React.ReactNode; focusHint?: React.ReactNode; aside?: React.ReactNode; children: React.ReactNode }) {
  return (
    <div className="signin-field">
      <div className="signin-label-row"><label className="signin-label">{label}</label>{aside}</div>
      {children}
      {hint && <span className="hint">{hint}</span>}
      {focusHint && <span className="hint signin-focus-hint">{focusHint}</span>}
    </div>
  );
}

/** Two-pane frame shared by the sign-in pages: what Shoal is on the left, the form on the right. */
export function AuthShell({ version, wide, children }: { version?: string; wide?: boolean; children: React.ReactNode }) {
  return (
    <div className="signin">
      <aside className="signin-intro">
        <div className="signin-brand"><Logo size={30} /><span>Shoal</span></div>
        <div className="signin-pitch">
          <h1>在一根水柱里，模拟一片近海</h1>
          <p>Shoal 把海水的分层与混合、营养盐和浮游生物、鱼类与食物网放进同一个模型。选一片海，只改一个条件，看整个生态系统怎样响应。</p>
        </div>
        <StratificationSketch />
      </aside>
      <main className="signin-main">
        <div className={`signin-form-wrap ${wide ? "wide" : ""}`}>
          <div className="signin-brand signin-brand-narrow"><Logo size={26} /><span>Shoal</span></div>
          {children}
        </div>
        <div className="signin-foot">Shoal {version ?? ""} · 课题组服务器</div>
      </main>
    </div>
  );
}

const TITLES: Record<Mode, [string, string]> = {
  login: ["登录", "用你的 Shoal 账号继续"],
  register: ["注册账号", "用学校邮箱注册，一分钟完成"],
  reset: ["找回密码", "验证码会发到你注册时用的邮箱"],
};

/** Sign in, register with a school e-mail code, or reset a forgotten password (server mode only). */
export default function AuthPage({ me, onDone }: { me: Me; onDone: () => void }) {
  const [mode, setMode] = useState<Mode>("login");
  const [f, setF] = useState({ identifier: "", password: "", confirm: "", username: "", display_name: "", email: "", code: "" });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [info, setInfo] = useState("");
  const [left, startCountdown] = useCountdown();
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value });
  const domains = me.signup?.email_domains ?? [];
  const mailIssue = me.signup?.mail_issue ?? "";
  const go = (m: Mode) => { setMode(m); setErr(""); setInfo(""); };

  const run = async (fn: () => Promise<void>) => {
    setBusy(true); setErr(""); setInfo("");
    try { await fn(); } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  const sendCode = () => run(async () => {
    const r = await api.post(mode === "register" ? "/auth/register/code" : "/auth/reset/code", { email: f.email });
    setInfo(r.message); startCountdown();
  });
  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (mode === "login") return run(async () => { await api.post("/auth/login", { identifier: f.identifier, password: f.password }); onDone(); });
    if (f.password !== f.confirm) { setErr("两次输入的密码不一致。"); return; }
    if (mode === "register") return run(async () => {
      await api.post("/auth/register", { username: f.username, display_name: f.display_name || f.username, email: f.email, code: f.code, password: f.password, confirm_password: f.confirm });
      onDone();
    });
    return run(async () => {
      const r = await api.post("/auth/reset", { email: f.email, code: f.code, password: f.password });
      setMode("login"); setF({ ...f, identifier: f.email, password: "", confirm: "", code: "" }); setInfo(r.message);
    });
  };

  const codeRow = (
    <Field label="邮箱验证码" hint={info && !err ? info : undefined}>
      <div className="signin-code">
        <input className="num" inputMode="numeric" maxLength={6} value={f.code} onChange={set("code")} placeholder="6 位数字" autoComplete="one-time-code" />
        <button type="button" disabled={busy || left > 0 || !f.email} onClick={sendCode}
          data-tip={!f.email ? "先填写上面的邮箱" : undefined}>{left > 0 ? `${left} 秒后可重发` : "获取验证码"}</button>
      </div>
    </Field>
  );
  const newPassword = (lead: string) => <>
    <Field label={lead} focusHint="至少 8 位，不能全是数字"><input className="input" type="password" value={f.password} onChange={set("password")} autoComplete="new-password" /></Field>
    <Field label={`再输入一次${lead}`}><input className="input" type="password" value={f.confirm} onChange={set("confirm")} autoComplete="new-password" /></Field>
  </>;

  return (
    <AuthShell version={me.version}>
      <form className="signin-form" onSubmit={submit} key={mode}>
        <header className="signin-head"><h2>{TITLES[mode][0]}</h2><p>{TITLES[mode][1]}</p></header>
        {mode !== "login" && mailIssue && <Notice kind="warn" icon="warning">{mailIssue}</Notice>}

        {mode === "login" && <>
          <Field label="用户名或邮箱"><input className="input" value={f.identifier} onChange={set("identifier")} autoComplete="username" autoFocus /></Field>
          <Field label="密码" aside={<button type="button" className="signin-link" onClick={() => go("reset")}>忘记密码？</button>}>
            <input className="input" type="password" value={f.password} onChange={set("password")} autoComplete="current-password" />
          </Field>
        </>}

        {mode === "register" && <>
          <Field label="学校邮箱" hint={domains.length ? `只接受 ${domains.map((d) => "@" + d).join(" 或 ")} 的邮箱` : undefined}>
            <input className="input" type="email" value={f.email} onChange={set("email")} autoComplete="email" placeholder={domains[0] ? `name@${domains[0]}` : ""} autoFocus />
          </Field>
          {codeRow}
          <div className="signin-pair">
            <Field label="用户名" focusHint="3–32 位小写字母、数字或 _ . -，登录用，注册后不能改">
              <input className="input" value={f.username} onChange={set("username")} autoComplete="username" />
            </Field>
            <Field label="显示名" focusHint="别人看到的名字，随时可改"><input className="input" value={f.display_name} onChange={set("display_name")} placeholder="例如：张三" /></Field>
          </div>
          {newPassword("密码")}
        </>}

        {mode === "reset" && <>
          <Field label="注册时用的邮箱"><input className="input" type="email" value={f.email} onChange={set("email")} autoComplete="email" autoFocus /></Field>
          {codeRow}
          {newPassword("新密码")}
          <div className="hint">管理员账号不能在这里找回密码，请联系服务器管理员。</div>
        </>}

        {err && <Notice kind="danger" icon="error">{err}</Notice>}
        {info && mode === "login" && !err && <Notice kind="info" icon="pass">{info}</Notice>}
        <Btn variant="primary" type="submit" disabled={busy} spin={busy} icon={busy ? "loading" : undefined}>
          {{ login: "登录", register: "注册并登录", reset: "重置密码" }[mode]}
        </Btn>
        <div className="signin-switch">
          {mode === "login"
            ? <>还没有账号？<button type="button" className="signin-link" onClick={() => go("register")}>用学校邮箱注册</button></>
            : <>{mode === "register" ? "已有账号？" : "想起来了？"}<button type="button" className="signin-link" onClick={() => go("login")}>返回登录</button></>}
        </div>
      </form>
    </AuthShell>
  );
}

/** After an administrator reset: the temporary password must be replaced before anything else. */
export function ForcePasswordPage({ onDone }: { onDone: () => void }) {
  const [f, setF] = useState({ current: "", password: "", confirm: "" });
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (f.password !== f.confirm) { setErr("两次输入的密码不一致。"); return; }
    setBusy(true); setErr("");
    try { await api.post("/auth/password", { current_password: f.current, password: f.password }); onDone(); }
    catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  return (
    <AuthShell>
      <form className="signin-form" onSubmit={submit}>
        <header className="signin-head"><h2>设置新密码</h2><p>管理员重置了你的密码，请先换成只有你知道的新密码。</p></header>
        <Field label="临时密码（邮件里收到的）"><input className="input" type="password" value={f.current} onChange={(e) => setF({ ...f, current: e.target.value })} autoComplete="current-password" autoFocus /></Field>
        <Field label="新密码" focusHint="至少 8 位，不能全是数字"><input className="input" type="password" value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} autoComplete="new-password" /></Field>
        <Field label="再输入一次新密码"><input className="input" type="password" value={f.confirm} onChange={(e) => setF({ ...f, confirm: e.target.value })} autoComplete="new-password" /></Field>
        {err && <Notice kind="danger" icon="error">{err}</Notice>}
        <Btn variant="primary" type="submit" disabled={busy} spin={busy} icon={busy ? "loading" : undefined}>保存新密码</Btn>
        <div className="signin-switch"><button type="button" className="signin-link" onClick={async () => { await api.post("/auth/logout"); onDone(); }}>退出登录</button></div>
      </form>
    </AuthShell>
  );
}
