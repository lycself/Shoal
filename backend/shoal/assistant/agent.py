"""AI assistant: OpenAI-compatible chat completions with tools over the project store.

The assistant can read projects, configurations and results, search the primer,
start simulations, and *propose* configuration changes. Proposals are never
written by the assistant itself: the UI shows them and the user applies them
(unless auto-apply is enabled in settings). The tools live in shoal.ops, shared
with the remote MCP endpoint.
"""
from __future__ import annotations

import json
import threading
import traceback
import uuid

from .. import events, ops
from ..config import load_settings
from ..context import as_user, current_user, current_user_or_none

# conversations are kept per user: (user id, conversation id) -> messages
CONVERSATIONS: dict[tuple[str, str], list[dict]] = {}

SYSTEM = """你是 Shoal 的科研助手，帮助学生和同行理解并使用海洋端到端（end-to-end）生态模型。
软件的计算内核是 GOTM（一维水柱湍流模型）+ FABM（生态模块耦合框架），生态模块包括：
- 低营养级宿主：ERSEM、ECOSMO、ERGOM；
- 高营养级：FABM-MIZER 群落粒径谱鱼类（Powley et al. 2026, Prog. Oceanogr., 双向耦合 ERSEM–MIZER，对比单向/离线耦合）；
  ECOSMO E2E v2.0 的鱼类与大型底栖功能群（Vijayakumaran et al. 2026, EGUsphere，同一模块接入三个宿主，五组实验）。
  注意：E2E 默认用官方 ECOSMO E2E v2.0 代码（htl.e2e.engine = "official"），参数取自官方算例；"reimplementation" 是按论文方程重写的对照版本，结果与官方差别大，只用于对照。htl.e2e.corrected = true（新建配置默认）打开对官方代码 5 处物质不守恒/符号错误的修正（鱼的 DOM 部分、鱼呼吸耗氧、硅不被凭空扣除、呼吸碳回到 DIC、底栖温度项常数）；false 为原样代码，用于重现论文的图。修正对鱼和底栖动物影响 <10%，但硅酸盐约翻倍、硅藻约 +60%。ECOSMO/ERGOM 宿主是 FABM 自带的版本，不是论文用的 NECCTON 版本。
- 三维：陆架尺度“水柱集合”（每个网格点一个 GOTM 水柱，无水平输运）。
回答要求：用中文；先给结论再解释物理/生态机制；引用数值时说明来自哪个运行和时间窗口；不确定时直说。
需要修改配置时调用 propose_config_change 生成提案，由用户批准；不要声称已修改。"""


def check_base_url(url: str) -> None:
    """Server mode: the server itself calls this address, so a user must not point it at the server's own
    network (localhost services, the campus LAN, link-local metadata endpoints). Hosts the administrator lists in
    SHOAL_ASSISTANT_ALLOWED_HOSTS (e.g. a group's own Ollama box) are allowed."""
    import ipaddress
    import os
    import socket
    from urllib.parse import urlsplit

    from ..context import server_mode

    if not server_mode() or not url:
        return
    p = urlsplit(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise ValueError("接口地址必须以 http:// 或 https:// 开头")
    allowed = {h.strip().lower() for h in os.environ.get("SHOAL_ASSISTANT_ALLOWED_HOSTS", "").split(",") if h.strip()}
    if p.hostname.lower() in allowed:
        return
    try:
        addrs = {ai[4][0] for ai in socket.getaddrinfo(p.hostname, p.port or (443 if p.scheme == "https" else 80))}
    except OSError:
        raise ValueError(f"无法解析接口地址的主机名：{p.hostname}") from None
    for a in addrs:
        ip = ipaddress.ip_address(a.split("%")[0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            raise ValueError("服务器上的 AI 助手不能使用内网或本机地址；需要用课题组自己的模型服务时，请管理员把它加入 SHOAL_ASSISTANT_ALLOWED_HOSTS。")


def _client(cfg: dict):
    from openai import OpenAI

    check_base_url(cfg.get("base_url") or "")
    return OpenAI(base_url=cfg.get("base_url") or None, api_key=cfg.get("api_key") or "none", timeout=120)


def test_connection(data: dict) -> dict:
    cfg = dict(load_settings()["assistant"])
    cfg.update({k: v for k, v in data.items() if v})
    try:
        r = _client(cfg).chat.completions.create(model=cfg["model"], messages=[{"role": "user", "content": "回复 OK"}], max_tokens=5)
        return {"ok": True, "reply": r.choices[0].message.content}
    except Exception as e:
        return {"ok": False, "error": str(e)[:300]}


def _configured(cfg: dict) -> bool:
    base = cfg.get("base_url") or ""
    return bool(cfg.get("api_key")) or "localhost" in base or "127.0.0.1" in base


NOT_CONFIGURED = "尚未配置 AI 服务：请在“设置 → AI 助手”中填写接口地址、模型和 API Key（本地模型可不填 Key）。"


def start_chat(data: dict) -> dict:
    conv = data.get("conv") or uuid.uuid4().hex[:10]
    # answer a missing configuration in the HTTP reply itself: an event sent from the worker thread can
    # arrive before the client knows which conversation it belongs to, and the user would wait forever
    if not _configured(load_settings()["assistant"]):
        return {"conv": conv, "error": NOT_CONFIGURED}
    key = (current_user().id, conv)
    msgs = CONVERSATIONS.setdefault(key, [{"role": "system", "content": SYSTEM}])
    ctx = data.get("context") or {}
    text = data["message"]
    if ctx:
        text += "\n\n[界面上下文] " + json.dumps(ctx, ensure_ascii=False)
    msgs.append({"role": "user", "content": text})
    owner = current_user_or_none()

    def run() -> None:
        with as_user(owner):
            _loop(key, conv)

    threading.Thread(target=run, daemon=True).start()
    return {"conv": conv}


def _loop(key: tuple[str, str], conv: str) -> None:
    cfg = load_settings()["assistant"]
    msgs = CONVERSATIONS[key]
    tools = ops.openai_tools()
    if not _configured(cfg):
        events.emit("assistant", {"conv": conv, "type": "error", "text": NOT_CONFIGURED})
        return
    try:
        client = _client(cfg)
        for _ in range(12):
            r = client.chat.completions.create(model=cfg["model"], messages=msgs, tools=tools, temperature=0.3)
            m = r.choices[0].message
            entry = {"role": "assistant", "content": m.content or ""}
            if m.tool_calls:
                entry["tool_calls"] = [{"id": t.id, "type": "function", "function": {"name": t.function.name, "arguments": t.function.arguments}} for t in m.tool_calls]
            msgs.append(entry)
            if m.content:
                events.emit("assistant", {"conv": conv, "type": "text", "text": m.content, "final": not m.tool_calls})
            if not m.tool_calls:
                break
            for t in m.tool_calls:
                try:
                    args = json.loads(t.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
                events.emit("assistant", {"conv": conv, "type": "tool", "name": t.function.name, "args": args})
                try:
                    res = ops.call(t.function.name, args, source="assistant", conv=conv)
                except Exception as e:
                    res = {"error": str(e)}
                content = json.dumps(res, ensure_ascii=False, default=str)
                if len(content) > 12000:
                    content = content[:12000] + "…(截断)"
                msgs.append({"role": "tool", "tool_call_id": t.id, "content": content})
        events.emit("assistant", {"conv": conv, "type": "done"})
    except Exception as e:
        traceback.print_exc()
        events.emit("assistant", {"conv": conv, "type": "error", "text": f"AI 服务调用失败：{e}"})


def apply_proposal(data: dict) -> dict:
    return ops.apply_proposal(data["id"], bool(data.get("reject")))


def primer_search(query: str, k: int = 5) -> list[dict]:
    return ops.primer_search(query, k)
