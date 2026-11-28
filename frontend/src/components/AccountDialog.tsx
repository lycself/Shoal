import { useState } from "react";
import { api, disconnectEvents } from "../api";
import { useApp } from "../store";
import { Btn, Modal, Notice, Tabs } from "./ui";
import GrantsPanel from "./GrantsPanel";

type Tab = "profile" | "password" | "email" | "grants";

/** Server mode: the signed-in user's own account — name, password, e-mail, CLI / AI-tool authorizations. */
export default function AccountDialog({ onClose }: { onClose: () => void }) {
  const me = useApp((s) => s.me);
  const toast = useApp((s) => s.toast);
  const [tab, setTab] = useState<Tab>("profile");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [name, setName] = useState(me?.user?.display_name ?? "");
  const [pw, setPw] = useState({ current: "", password: "", confirm: "" });
  const [em, setEm] = useState({ password: "", email: "", code: "", sent: false });
  const u = me?.user;
  if (!u) return null;

  const run = async (fn: () => Promise<void>) => {
    setBusy(true); setErr("");
    try { await fn(); } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  const refreshMe = async () => useApp.setState({ me: await api.get("/me") });
  const signOut = async (all: boolean) => {
    await api.post(all ? "/auth/logout-all" : "/auth/logout");
    disconnectEvents();
    window.location.reload();
  };

  return (
    <Modal title="账号" icon="account" onClose={onClose} width={620}>
      <Tabs value={tab} onChange={(t) => { setTab(t); setErr(""); }} tabs={[
        { id: "profile", label: "个人信息" }, { id: "password", label: "修改密码" }, { id: "email", label: "修改邮箱" },
        { id: "grants", label: "命令行与 AI 工具", tip: "已授权访问你账号的 shoal 命令行和 AI 工具（MCP）" },
      ]} />
      <div style={{ paddingTop: 14 }}>
        {tab === "profile" && (
          <div className="form">
            <span className="label">用户名</span><span className="control mono">{u.username}</span>
            <span className="label">邮箱</span><span className="control">{u.email}</span>
            <span className="label">显示名</span>
            <span className="control">
              <input className="input" value={name} onChange={(e) => setName(e.target.value)} />
              <Btn disabled={busy || name === u.display_name} onClick={() => run(async () => { await api.patch("/me", { display_name: name }); await refreshMe(); toast("显示名已保存", "ok"); })}>保存</Btn>
            </span>
            <span className="label">注册时间</span><span className="control soft">{u.created_at?.replace("T", " ").slice(0, 16)}</span>
            <span />
            <span className="control" style={{ marginTop: 10 }}>
              <Btn icon="sign-out" onClick={() => signOut(false)}>退出登录</Btn>
              <Btn onClick={() => signOut(true)} data-tip="退出这个账号在所有电脑和浏览器上的登录">退出所有设备</Btn>
            </span>
          </div>
        )}
        {tab === "password" && (
          <div className="form">
            <span className="label">当前密码</span><span className="control"><input className="input" type="password" value={pw.current} onChange={(e) => setPw({ ...pw, current: e.target.value })} autoComplete="current-password" /></span>
            <span className="label">新密码</span><span className="control"><input className="input" type="password" value={pw.password} onChange={(e) => setPw({ ...pw, password: e.target.value })} autoComplete="new-password" /></span>
            <span className="label">再输入一次</span><span className="control"><input className="input" type="password" value={pw.confirm} onChange={(e) => setPw({ ...pw, confirm: e.target.value })} autoComplete="new-password" /></span>
            <span /><span className="hint">至少 8 位，不能全是数字。修改后，其他设备上的登录会退出，这台电脑保持登录。</span>
            <span />
            <span className="control"><Btn variant="primary" disabled={busy || !pw.current || !pw.password} onClick={() => run(async () => {
              if (pw.password !== pw.confirm) throw new Error("两次输入的密码不一致。");
              await api.post("/auth/password", { current_password: pw.current, password: pw.password });
              setPw({ current: "", password: "", confirm: "" }); toast("密码已修改", "ok");
            })}>修改密码</Btn></span>
          </div>
        )}
        {tab === "email" && (
          <div className="form">
            <span className="label">当前邮箱</span><span className="control">{u.email}</span>
            <span className="label">当前密码</span><span className="control"><input className="input" type="password" value={em.password} onChange={(e) => setEm({ ...em, password: e.target.value })} autoComplete="current-password" /></span>
            <span className="label">新邮箱</span>
            <span className="control">
              <input className="input" type="email" value={em.email} onChange={(e) => setEm({ ...em, email: e.target.value })} />
              <Btn disabled={busy || !em.password || !em.email} onClick={() => run(async () => { await api.post("/auth/email/code", { password: em.password, email: em.email }); setEm({ ...em, sent: true }); })}>发送验证码</Btn>
            </span>
            {em.sent && <>
              <span className="label">验证码</span>
              <span className="control"><input className="input num" maxLength={6} value={em.code} onChange={(e) => setEm({ ...em, code: e.target.value })} placeholder="新邮箱收到的 6 位数字" /></span>
              <span /><span className="control"><Btn variant="primary" disabled={busy || em.code.length < 6} onClick={() => run(async () => {
                await api.post("/auth/email", { email: em.email, code: em.code }); await refreshMe();
                setEm({ password: "", email: "", code: "", sent: false }); toast("邮箱已修改，旧邮箱会收到一封通知", "ok");
              })}>确认修改</Btn></span>
            </>}
            <span /><span className="hint">新邮箱同样要是学校邮箱。验证码发到新邮箱，确认后旧邮箱会收到一封通知。</span>
          </div>
        )}
        {tab === "grants" && <GrantsPanel />}
        {err && <Notice kind="danger" icon="error" style={{ marginTop: 12 }}>{err}</Notice>}
      </div>
    </Modal>
  );
}
