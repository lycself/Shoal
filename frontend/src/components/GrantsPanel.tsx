import { useState } from "react";
import { api } from "../api";
import { ask } from "../dialog";
import { useApp } from "../store";
import { Btn, Check, Empty, IconBtn, Loading, Modal, Notice, useAsync } from "./ui";

const SCOPE_LABEL: Record<string, string> = { read: "读取", run: "提交运行", write: "修改删除" };

function scopesText(s: string) {
  return s.split(/[\s,]+/).filter(Boolean).map((x) => SCOPE_LABEL[x.replace("shoal:", "")] ?? x).join("、");
}

function when(s?: string | null) {
  return s ? s.replace("T", " ").slice(0, 16) : "—";
}

/** CLI and MCP authorizations of the signed-in user, their recent calls, and manual tokens (design §12.2). */
export default function GrantsPanel() {
  const toast = useApp((s) => s.toast);
  const grants = useAsync(() => api.get<any[]>("/me/grants"), []);
  const [calls, setCalls] = useState<{ grant: any; rows: any[] } | null>(null);
  const [newTok, setNewTok] = useState<{ name: string; scopes: string[]; days: number } | null>(null);
  const [token, setToken] = useState("");

  if (grants.loading && !grants.data) return <Loading />;
  if (grants.error) return <Notice kind="danger">{grants.error}</Notice>;
  const list = grants.data ?? [];

  return (
    <div className="col" style={{ gap: 12 }}>
      <div className="hint">
        在自己电脑上用 <code>shoal</code> 命令行，或让 Claude Code、Codex 等 AI 工具通过 MCP 访问你的计算账号时，浏览器会弹出授权页，批准后就会出现在这里。
        吊销后，那个客户端立即失去访问权限。安装和使用方法见“入门教程 → 命令行与 AI 工具”。
      </div>
      {list.length ? (
        <table className="table">
          <thead><tr><th>客户端</th><th>权限</th><th style={{ width: 120 }}>授权时间</th><th style={{ width: 120 }}>最后使用</th><th style={{ width: 64 }} /></tr></thead>
          <tbody>
            {list.map((g) => (
              <tr key={g.id}>
                <td><div style={{ color: "var(--fg-strong)" }}>{g.client_name}</div><div className="soft small">{g.kind === "manual" ? "手动令牌" : g.resource_label}</div></td>
                <td className="small">{scopesText(g.scopes)}</td>
                <td className="soft small num">{when(g.created_at)}</td>
                <td className="soft small num">{when(g.last_used_at)}</td>
                <td className="row" style={{ gap: 2 }}>
                  <IconBtn icon="history" size="sm" title="最近的调用记录" onClick={async () => setCalls({ grant: g, rows: await api.get(`/me/calls?grant=${g.id}`) })} />
                  <IconBtn icon="trash" size="sm" danger title="吊销授权" onClick={async () => {
                    if (!(await ask(`吊销“${g.client_name}”的授权？它会立即失去对你账号的访问权限。`, { danger: true, ok: "吊销" }))) return;
                    await api.del(`/me/grants/${g.id}`); toast("已吊销", "ok"); grants.reload();
                  }} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : <Empty icon="plug" title="还没有授权任何客户端" />}
      <div className="row">
        <Btn icon="key" onClick={() => setNewTok({ name: "", scopes: ["read", "run"], days: 90 })}>生成手动令牌</Btn>
        <span className="hint">给没有浏览器的环境用（例如在服务器上跑脚本）：<code>shoal login --token</code></span>
      </div>

      {calls && (
        <Modal title={`调用记录：${calls.grant.client_name}`} icon="history" onClose={() => setCalls(null)} width={720}>
          {calls.rows.length ? (
            <table className="table">
              <thead><tr><th style={{ width: 140 }}>时间</th><th>接口 / 工具</th><th>参数摘要</th><th style={{ width: 70 }}>结果</th></tr></thead>
              <tbody>{calls.rows.map((r) => (
                <tr key={r.id}><td className="soft small num">{when(r.at)}</td><td className="mono small">{r.target}</td><td className="soft small"><div className="ellipsis" style={{ maxWidth: 300 }} title={r.args_summary}>{r.args_summary}</div></td><td className="small">{r.status}</td></tr>
              ))}</tbody>
            </table>
          ) : <Empty icon="history" title="还没有调用记录" />}
        </Modal>
      )}

      {newTok && (
        <Modal title="生成手动令牌" icon="key" onClose={() => { setNewTok(null); setToken(""); }} width={520}
          footer={token ? <Btn variant="primary" onClick={() => { setNewTok(null); setToken(""); grants.reload(); }}>我已保存好令牌</Btn>
            : <Btn variant="primary" disabled={!newTok.name} onClick={async () => {
              const r = await api.post("/me/tokens", { name: newTok.name, scopes: newTok.scopes, days: newTok.days });
              setToken(r.token);
            }}>生成</Btn>}>
          {token ? (
            <div className="col">
              <Notice kind="warn" icon="warning">令牌只显示这一次，关闭后无法再查看。请复制保存好，不要发给别人。</Notice>
              <div className="row"><input className="input mono grow" readOnly value={token} onFocus={(e) => e.target.select()} />
                <Btn icon="copy" onClick={() => { navigator.clipboard?.writeText(token); toast("已复制", "ok"); }}>复制</Btn></div>
              <div className="hint">使用：运行 <code>shoal login --token</code>，按提示粘贴。</div>
            </div>
          ) : (
            <div className="form">
              <span className="label">名称</span><span className="control"><input className="input" value={newTok.name} onChange={(e) => setNewTok({ ...newTok, name: e.target.value })} placeholder="例如：实验室服务器脚本" autoFocus /></span>
              <span className="label">权限</span>
              <span className="control">{(["read", "run", "write"] as const).map((sc) => (
                <Check key={sc} checked={newTok.scopes.includes(sc)} disabled={sc === "read"}
                  onChange={(v) => setNewTok({ ...newTok, scopes: v ? [...newTok.scopes, sc] : newTok.scopes.filter((x) => x !== sc) })}>{SCOPE_LABEL[sc]}</Check>
              ))}</span>
              <span className="label">有效期</span>
              <span className="control"><input className="input num" type="number" min={1} max={365} value={newTok.days} onChange={(e) => setNewTok({ ...newTok, days: +e.target.value })} /><span className="unit">天</span></span>
            </div>
          )}
        </Modal>
      )}
    </div>
  );
}
