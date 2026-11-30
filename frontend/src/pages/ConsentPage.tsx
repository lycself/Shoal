import { useEffect, useState } from "react";
import { api } from "../api";
import { Btn, Check, Loading, Logo, Notice } from "../components/ui";
import { useApp } from "../store";

const SCOPE_TEXT: Record<string, [string, string]> = {
  read: ["读取", "查看你的项目、配置、运行、结果图表数据、陆架研究和回收站，下载结果文件"],
  run: ["新建和运行", "新建项目、构建站点、上传 GOTM 设置、新建配置和实验、参数扫描、提交和取消运行、陆架研究；会占用你的算力份额和磁盘配额"],
  write: ["修改删除", "修改已有的项目、站点、配置、实验和偏好设置，批准提案，删除运行、配置、实验和项目（进回收站，可恢复），清空回收站（不可恢复）"],
};

/** OAuth consent: the shoal CLI or an AI tool (MCP) asks to use the signed-in account. */
export default function ConsentPage({ requestId }: { requestId: string }) {
  const me = useApp((s) => s.me);
  const [info, setInfo] = useState<any>(null);
  const [err, setErr] = useState("");
  const [scopes, setScopes] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api.get(`/oauth/requests/${requestId}`).then((r) => {
      setInfo(r);
      // everything the client asks for starts ticked: an AI tool acts with the account's full access unless unticked
      setScopes(r.scopes.map((s: string) => s.replace("shoal:", "")));
    }).catch((e) => setErr(e.message));
  }, [requestId]);
  const decide = async (approve: boolean) => {
    setBusy(true);
    try {
      const r = await api.post(`/oauth/requests/${requestId}`, { approve, scopes });
      window.location.href = r.redirect;
    } catch (e: any) { setErr(e.message); setBusy(false); }
  };
  return (
    <div className="auth-page">
      <div className="auth-box" style={{ width: "min(460px, 100%)" }}>
        <div className="auth-brand"><Logo size={28} /><div><div className="auth-title">授权访问你的 Shoal 账号</div><div className="soft small">当前登录：{me?.user?.display_name}（{me?.user?.username}）</div></div></div>
        {err && <Notice kind="danger" icon="error">{err}</Notice>}
        {!info && !err && <Loading />}
        {info && <>
          <div className="col" style={{ gap: 6 }}>
            <div><b style={{ color: "var(--fg-strong)", fontSize: 15 }}>{info.client_name}</b></div>
            <div className="soft small">{info.kind === "mcp" ? "AI 工具（通过 MCP 连接）" : "shoal 命令行"} · 授权后会跳回 {info.redirect_host}</div>
          </div>
          {!info.builtin && <Notice kind="warn" icon="warning">这个客户端的名称是它自己注册时填写的，Shoal 无法核实。只有在你刚刚在自己的 AI 工具里发起连接时才批准。</Notice>}
          <div className="col" style={{ gap: 10 }}>
            <div className="small muted">它申请以下权限（可以去掉不想给的）：</div>
            {info.scopes.map((raw: string) => {
              const s = raw.replace("shoal:", "");
              const [label, desc] = SCOPE_TEXT[s] ?? [s, ""];
              return (
                <div key={s} className="col" style={{ gap: 2 }}>
                  <Check checked={scopes.includes(s)} disabled={s === "read"} onChange={(v) => setScopes(v ? [...scopes, s] : scopes.filter((x) => x !== s))}>{label}</Check>
                  <span className="hint" style={{ paddingLeft: 24 }}>{desc}</span>
                </div>
              );
            })}
          </div>
          <div className="hint">账号密码、邮箱、登录会话、访问令牌和 AI 密钥不在授权范围内，只能在网页上改。只批准你自己发起的请求。授权可以随时在“账号 → 命令行与 AI 工具”里吊销。</div>
          <Btn variant="primary" disabled={busy} onClick={() => decide(true)}>授权</Btn>
          <Btn disabled={busy} onClick={() => decide(false)}>拒绝</Btn>
        </>}
      </div>
    </div>
  );
}
