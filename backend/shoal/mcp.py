"""Remote MCP endpoint: Streamable HTTP, stateless JSON-RPC at POST /api/v1/mcp (multi-user design §12.3).

Same shape as Socriva's: no server-sent events (GET answers 405), a bearer token on every request (checked by
the auth middleware; a missing or bad token gets a 401 whose WWW-Authenticate header points the client at our
OAuth metadata). Tools come from shoal.ops filtered by the token's scopes; the primer chapters are resources.
"""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from . import oauth, ops
from .context import current_user
from .version import __version__

router = APIRouter()

PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
MAX_TEXT = 16000  # ≈ 4k tokens: tool results are summaries for a language model

INSTRUCTIONS = """Shoal 是浅海端到端生态模拟工作台（GOTM 水柱物理 + FABM 生态模块：ERSEM / ECOSMO / ERGOM 低营养级，E2E 功能群或 MIZER 粒径谱鱼类）。
你通过这个连接操作用户自己的计算账号，能做用户登录网页后能做的一切（账号密码、邮箱、令牌和 AI 密钥除外）：
- 了解现状：whoami（配额、排队）、list_projects / get_project / get_config、list_jobs、list_trash。
- 新建：list_templates 看可选的实验设计、宿主和站点预设，create_project 建项目（默认自动构建站点）；本地 GOTM 设置用 create_upload_link 上传 zip。
- 配置与实验：create_config / update_config / replace_config，save_experiment，add_designs，create_scan / create_scan2d。
- 运行：run_configs 或 run_experiment 提交；服务器 CPU 较慢，一次运行几分钟到十几分钟，用 wait_runs 等待（到时间返回进度，可再次调用）。
- 结果：result_summary、compare_runs、variable_stats、result_timeseries / annual_cycle / profiles / hovmoller / difference、run_validation、run_spinup；长序列会抽稀，原始数据用 download_run 生成链接再 curl 下载。
- 陆架研究：shelf_plan 估算 → create_shelf_study → start_shelf_study → shelf_results / shelf_region_stats。
- 删除默认进回收站（restore_trash 可恢复）；empty_trash 和 delete_shelf_study 不能恢复，只在用户明确要求时调用。
- 回答用中文，引用数值时说明来自哪个运行和时间段。"""


def _err(rid, code: int, msg: str, status: int = 200) -> JSONResponse:
    return JSONResponse({"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": msg}}, status_code=status)


def _primer() -> list[dict]:
    out = []
    for f in sorted(ops.PRIMER_DIR.glob("*.md")):
        title = f.stem
        for line in f.read_text(encoding="utf-8").splitlines():
            if line.startswith("# "):
                title = line[2:].strip()
                break
        out.append({"uri": f"shoal://primer/{f.stem}", "name": title, "mimeType": "text/markdown",
                    "description": "Shoal 入门教程章节"})
    return out


def _text(result) -> list[dict]:
    text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, indent=1, default=str)
    if len(text) > MAX_TEXT:
        text = text[:MAX_TEXT] + f"\n…（结果太长，已截断；共 {len(text)} 个字符，请缩小查询范围）"
    return [{"type": "text", "text": text}]


def handle(payload: dict):
    rid = payload.get("id")
    if payload.get("jsonrpc") != "2.0" or not isinstance(payload.get("method"), str) or isinstance(rid, (dict, list, bool)):
        return _err(None, -32600, "Invalid Request", 400)
    method, params = payload["method"], payload.get("params") or {}
    if not isinstance(params, dict):
        return _err(rid, -32602, "Invalid params")
    if "id" not in payload:  # a notification (e.g. notifications/initialized)
        return Response(status_code=202)
    if method == "initialize":
        asked = params.get("protocolVersion")
        result = {"protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[0],
                  "capabilities": {"tools": {"listChanged": False}, "resources": {"listChanged": False}},
                  "serverInfo": {"name": "shoal", "title": "Shoal", "version": __version__}, "instructions": INSTRUCTIONS}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": ops.mcp_tools()}
    elif method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        if not isinstance(name, str) or not isinstance(args, dict):
            return _err(rid, -32602, "Invalid params")
        try:
            out = ops.call(name, args, source="mcp")
            result = {"content": _text(out)}
            if isinstance(out, dict):
                result["structuredContent"] = out
            status = "ok"
        except HTTPException as e:  # tools that reuse a web route get its 4xx answers
            result = {"isError": True, "content": _text(str(e.detail))}
            status = "error"
        except (ValueError, KeyError, PermissionError, RuntimeError, FileNotFoundError) as e:
            result = {"isError": True, "content": _text(str(e).strip("'\""))}
            status = "error"
        oauth.record_call(f"mcp:{name}", args, status)
    elif method == "resources/list":
        result = {"resources": _primer()}
    elif method == "resources/read":
        uri = str(params.get("uri", ""))
        stem = uri.removeprefix("shoal://primer/")
        f = ops.PRIMER_DIR / f"{stem}.md"
        if not uri.startswith("shoal://primer/") or "/" in stem or not f.exists():
            return _err(rid, -32602, "没有这个资源")
        result = {"contents": [{"uri": uri, "mimeType": "text/markdown", "text": f.read_text(encoding="utf-8")}]}
    elif method in ("prompts/list",):
        result = {"prompts": []}
    else:
        return _err(rid, -32601, "Method not found")
    return JSONResponse({"jsonrpc": "2.0", "id": rid, "result": result}, headers={"Cache-Control": "no-store"})


@router.post("/api/v1/mcp")
async def mcp_post(request: Request) -> Response:
    current_user()  # the middleware bound the token's user (server) or the local user (desktop)
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > 256 * 1024:
            return JSONResponse({"error": "request_too_large"}, status_code=413)
    try:
        payload = json.loads(body)
    except (ValueError, UnicodeError):
        return _err(None, -32700, "Parse error", 400)
    if isinstance(payload, list):  # JSON-RPC batch (older clients)
        if len(payload) > 20:
            return _err(None, -32600, "一次最多 20 个请求", 400)
        out = []
        for p in payload:
            r = await run_in_threadpool(handle, p) if isinstance(p, dict) else _err(None, -32600, "Invalid Request")
            if isinstance(r, JSONResponse):
                out.append(json.loads(r.body))
        return JSONResponse(out)
    if not isinstance(payload, dict):
        return _err(None, -32600, "Invalid Request", 400)
    return await run_in_threadpool(handle, payload)


@router.get("/api/v1/mcp")
def mcp_get() -> Response:
    current_user()
    return Response(status_code=405, headers={"Allow": "POST"})
