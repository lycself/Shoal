import { useEffect, useState } from "react";
import { api } from "../api";
import { Btn, Logo, Notice, Seg } from "../components/ui";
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

function Field({ label, hint, children }: { label: string; hint?: React.ReactNode; children: React.ReactNode }) {
  return (
    <label className="auth-field">
      <span className="auth-label">{label}</span>
      {children}
      {hint && <span className="hint">{hint}</span>}
    </label>
  );
}

/** Sign in, register with an xmu e-mail code, or reset a forgotten password (server mode only). */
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
  useEffect(() => { setErr(""); setInfo(""); }, [mode]);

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
      <div className="row">
        <input className="input num grow" inputMode="numeric" maxLength={6} value={f.code} onChange={set("code")} placeholder="6 位数字" autoComplete="one-time-code" />
        <Btn type="button" disabled={busy || left > 0 || !f.email} onClick={sendCode}>{left > 0 ? `${left} 秒后可重发` : "获取验证码"}</Btn>
      </div>
    </Field>
  );

  return (
    <div className="auth-page">
      <form className="auth-box" onSubmit={submit}>
        <div className="auth-brand"><Logo size={28} /><div><div className="auth-title">Shoal</div><div className="soft small">浅海生态模拟工作台</div></div></div>
        <Seg value={mode} onChange={setMode} options={[["login", "登录"], ["register", "注册"], ["reset", "找回密码"]]} />
        {mode !== "login" && mailIssue && <Notice kind="warn" icon="warning">{mailIssue}</Notice>}

        {mode === "login" && <>
          <Field label="用户名或邮箱"><input className="input" value={f.identifier} onChange={set("identifier")} autoComplete="username" autoFocus /></Field>
          <Field label="密码"><input className="input" type="password" value={f.password} onChange={set("password")} autoComplete="current-password" /></Field>
        </>}

        {mode === "register" && <>
          <Field label="学校邮箱" hint={domains.length ? `只接受 ${domains.map((d) => "@" + d).join(" 或 ")} 的邮箱` : undefined}>
            <input className="input" type="email" value={f.email} onChange={set("email")} autoComplete="email" placeholder={domains[0] ? `name@${domains[0]}` : ""} autoFocus />
          </Field>
          {codeRow}
          <Field label="用户名" hint="3–32 个字符：小写字母、数字、_ . -；登录时使用，注册后不能修改">
            <input className="input" value={f.username} onChange={set("username")} autoComplete="username" />
          </Field>
          <Field label="显示名" hint="别人看到的名字，可以随时修改"><input className="input" value={f.display_name} onChange={set("display_name")} placeholder="例如：张三" /></Field>
          <Field label="密码" hint="至少 8 位，不能全是数字"><input className="input" type="password" value={f.password} onChange={set("password")} autoComplete="new-password" /></Field>
          <Field label="再输入一次密码"><input className="input" type="password" value={f.confirm} onChange={set("confirm")} autoComplete="new-password" /></Field>
        </>}

        {mode === "reset" && <>
          <Field label="注册时用的邮箱"><input className="input" type="email" value={f.email} onChange={set("email")} autoComplete="email" autoFocus /></Field>
          {codeRow}
          <Field label="新密码" hint="至少 8 位，不能全是数字"><input className="input" type="password" value={f.password} onChange={set("password")} autoComplete="new-password" /></Field>
          <Field label="再输入一次新密码"><input className="input" type="password" value={f.confirm} onChange={set("confirm")} autoComplete="new-password" /></Field>
          <div className="hint">管理员账号不能在这里找回密码，请联系服务器管理员。</div>
        </>}

        {err && <Notice kind="danger" icon="error">{err}</Notice>}
        {info && mode === "login" && !err && <Notice kind="info" icon="pass">{info}</Notice>}
        <Btn variant="primary" type="submit" disabled={busy} spin={busy} icon={busy ? "loading" : undefined}>
          {{ login: "登录", register: "注册并登录", reset: "重置密码" }[mode]}
        </Btn>
        <div className="soft small auth-foot">Shoal {me.version ?? ""} · 课题组服务器</div>
      </form>
    </div>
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
    <div className="auth-page">
      <form className="auth-box" onSubmit={submit}>
        <div className="auth-brand"><Logo size={28} /><div><div className="auth-title">设置新密码</div><div className="soft small">管理员重置了你的密码，请先换成只有你知道的新密码</div></div></div>
        <Field label="临时密码（邮件里收到的）"><input className="input" type="password" value={f.current} onChange={(e) => setF({ ...f, current: e.target.value })} autoComplete="current-password" autoFocus /></Field>
        <Field label="新密码" hint="至少 8 位，不能全是数字"><input className="input" type="password" value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} autoComplete="new-password" /></Field>
        <Field label="再输入一次新密码"><input className="input" type="password" value={f.confirm} onChange={(e) => setF({ ...f, confirm: e.target.value })} autoComplete="new-password" /></Field>
        {err && <Notice kind="danger" icon="error">{err}</Notice>}
        <Btn variant="primary" type="submit" disabled={busy}>保存新密码</Btn>
        <Btn type="button" onClick={async () => { await api.post("/auth/logout"); onDone(); }}>退出登录</Btn>
      </form>
    </div>
  );
}
