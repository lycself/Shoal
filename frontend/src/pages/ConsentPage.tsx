import { useEffect, useState } from "react";
import { api } from "../api";
import { Btn, Check, Icon, Loading, Notice } from "../components/ui";
import { AuthShell } from "./AuthPage";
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
  const kindText = info?.kind === "mcp" ? "AI 工具（通过 MCP 连接）" : "shoal 命令行";
  return (
    <AuthShell version={me?.version} wide>
      <div className="signin-form">
        <header className="signin-head">
          <h2>授权访问你的 Shoal 账号</h2>
          <p>当前登录：{me?.user?.display_name}（{me?.user?.username}）</p>
        </header>
        {err && <Notice kind="danger" icon="error">{err}</Notice>}
        {!info && !err && <Loading />}
        {info && <>
          <div className="consent-client">
            <Icon name={info.kind === "mcp" ? "sparkle" : "terminal"} />
            <div>
              <div className="consent-client-name">{info.client_name}</div>
              <div className="hint">{kindText} · 授权后会跳回 {info.redirect_host}</div>
            </div>
          </div>
          {!info.builtin && <Notice kind="warn" icon="warning">这个客户端的名称是它自己注册时填写的，Shoal 无法核实。只有在你刚刚在自己的 AI 工具里发起连接时才批准。</Notice>}
          <div className="consent-scopes">
            <div className="signin-label">它申请以下权限（可以去掉不想给的）</div>
            {info.scopes.map((raw: string) => {
              const s = raw.replace("shoal:", "");
              const [label, desc] = SCOPE_TEXT[s] ?? [s, ""];
              return (
                <div key={s} className="consent-scope">
                  <Check checked={scopes.includes(s)} disabled={s === "read"} onChange={(v) => setScopes(v ? [...scopes, s] : scopes.filter((x) => x !== s))}>{label}</Check>
                  {desc && <span className="hint">{desc}</span>}
                </div>
              );
            })}
          </div>
          <div className="hint">账号密码、邮箱、登录会话、访问令牌和 AI 密钥不在授权范围内，只能在网页上改。只批准你自己发起的请求。授权可以随时在“账号 → 命令行与 AI 工具”里吊销。</div>
          <div className="consent-actions">
            <Btn disabled={busy} onClick={() => decide(false)}>拒绝</Btn>
            <Btn variant="primary" disabled={busy} spin={busy} icon={busy ? "loading" : undefined} onClick={() => decide(true)}>授权</Btn>
          </div>
        </>}
      </div>
    </AuthShell>
  );
}
