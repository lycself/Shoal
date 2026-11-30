"""OAuth 2.1 for the shoal CLI and remote MCP clients (multi-user design §12.2).

Ported from Socriva (XMU_AI_Course/apps/api/app/modules/mcp/oauth.py) without course selection or per-action
approvals: public clients only, exact redirect URIs (any port on 127.0.0.1 for the CLI, RFC 8252), PKCE S256,
opaque tokens stored as sha256, access tokens for 1 hour, refresh tokens for 30 days that rotate on every use —
replaying a used refresh token revokes the whole grant. A token is bound to the resource it was issued for:
``/api/v1/mcp`` (MCP) or ``/api/v1`` (CLI). Manual tokens (generated in the web app for headless use) work for
both. Scopes: shoal:read, shoal:run, shoal:write (write implies run implies read).
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import os
import re
import secrets
import uuid
from contextvars import ContextVar
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.datastructures import Headers

from . import db
from .auth import accounts
from .auth.ratelimit import hit
from .context import User, current_user_or_none, server_mode

SCOPES = ("shoal:read", "shoal:run", "shoal:write")
DEFAULT_SCOPES = SCOPES  # an AI tool acts with its owner's full access unless the owner unticks some
ACCESS_MIN = 60
REFRESH_DAYS = 30
CLI_CLIENT_ID = "shoal-cli"
MCP_PATH = "/api/v1/mcp"
CLI_PATH = "/api/v1"


class OAuthError(ValueError):
    def __init__(self, code: str, description: str) -> None:
        super().__init__(description)
        self.code = code


def _sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


# ------------------------------------------------------------------ addresses
REQUEST_BASE: ContextVar[str | None] = ContextVar("shoal_request_base", default=None)


def base_url(scope_or_request=None) -> str:
    """The public origin: SHOAL_PUBLIC_URL, else what the current request says (development)."""
    env = os.environ.get("SHOAL_PUBLIC_URL", "").rstrip("/")
    if env:
        return env
    if scope_or_request is None:
        return REQUEST_BASE.get() or "http://127.0.0.1:8765"
    scope = scope_or_request.scope if hasattr(scope_or_request, "scope") else scope_or_request
    h = Headers(scope=scope)
    host = h.get("x-forwarded-host") or h.get("host") or "127.0.0.1:8765"
    proto = h.get("x-forwarded-proto") or ("https" if scope.get("scheme") in ("https", "wss") else "http")
    return f"{proto}://{host}"


def resource_path(path: str) -> str:
    return MCP_PATH if path.startswith(MCP_PATH) else CLI_PATH


def _check_resource(resource: str, base: str) -> str:
    """Returns 'mcp' or 'cli' for a resource URL of this server."""
    r = resource.rstrip("/")
    if r == base + MCP_PATH:
        return "mcp"
    if r == base + CLI_PATH:
        return "cli"
    raise OAuthError("invalid_target", "资源地址不匹配。")


def _scopes(raw: str) -> list[str]:
    asked = [s for s in (raw or "").split() if s in SCOPES]
    if not asked:
        asked = list(DEFAULT_SCOPES)
    if "shoal:read" not in asked:
        asked.insert(0, "shoal:read")
    return [s for s in SCOPES if s in asked]


# ------------------------------------------------------------------ clients
def ensure_cli_client() -> None:
    db.run("INSERT OR IGNORE INTO oauth_clients(client_id, name, redirect_uris, created_at) VALUES (?, ?, ?, ?)",
           (CLI_CLIENT_ID, "shoal 命令行", db.dumps(["http://127.0.0.1/callback"]), db.now()))


def register(name: str, redirects: list[str]) -> dict:
    name = (name or "").strip()
    if not name or len(name) > 120 or not isinstance(redirects, list) or not 1 <= len(redirects) <= 10 \
            or len(set(redirects)) != len(redirects):
        raise OAuthError("invalid_client_metadata", "客户端名称或回调地址无效。")
    for uri in redirects:
        p = urlsplit(str(uri))
        loopback = p.scheme == "http" and p.hostname in ("127.0.0.1", "::1", "localhost")
        if len(uri) > 2048 or p.fragment or p.username or p.password or not p.hostname or not (p.scheme == "https" or loopback):
            raise OAuthError("invalid_redirect_uri", "回调地址必须是 HTTPS 或本机回环地址，且不能带凭据或片段。")
    if name.lower().startswith("shoal"):
        name = f"{name}（第三方）"  # only the built-in client may look like Shoal's own command line
    client_id = "mcp_" + secrets.token_urlsafe(18)
    db.run("INSERT INTO oauth_clients(client_id, name, redirect_uris, created_at) VALUES (?, ?, ?, ?)",
           (client_id, name, db.dumps(redirects), db.now()))
    return {"client_id": client_id, "client_name": name, "redirect_uris": redirects, "token_endpoint_auth_method": "none",
            "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"]}


def _redirect_ok(client: dict, redirect_uri: str) -> bool:
    allowed = db.loads(client["redirect_uris"], [])
    if redirect_uri in allowed:
        return True
    p = urlsplit(redirect_uri)
    if client["client_id"] == CLI_CLIENT_ID:  # RFC 8252 §7.3: any port on the loopback interface
        return p.scheme == "http" and p.hostname in ("127.0.0.1", "::1") and p.path == "/callback" and not p.query
    # loopback redirects of registered clients may also change port
    for a in allowed:
        q = urlsplit(a)
        if q.scheme == "http" and q.hostname in ("127.0.0.1", "::1", "localhost") and (q.hostname, q.path) == (p.hostname, p.path):
            return True
    return False


# ------------------------------------------------------------------ authorization
def begin(params: dict, base: str) -> str:
    """Validate an authorization request; returns the id the consent page shows."""
    client = db.row("SELECT * FROM oauth_clients WHERE client_id = ?", (params.get("client_id", ""),))
    redirect_uri = params.get("redirect_uri", "")
    if not client or not _redirect_ok(client, redirect_uri):
        raise OAuthError("invalid_request", "客户端或回调地址不匹配。")
    _check_resource(params.get("resource") or base + MCP_PATH, base)
    challenge = params.get("code_challenge", "")
    if params.get("response_type") != "code" or params.get("code_challenge_method") != "S256" \
            or not re.fullmatch(r"[A-Za-z0-9_-]{43}", challenge):
        raise OAuthError("invalid_request", "必须使用授权码模式和 S256 PKCE。")
    state = params.get("state", "")
    if len(state) > 2048:
        raise OAuthError("invalid_request", "state 太长。")
    rid = secrets.token_urlsafe(24)
    db.run("INSERT INTO oauth_requests(id, client_id, redirect_uri, resource, scopes, state, code_challenge, created_at, expires_at) "
           "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
           (rid, client["client_id"], redirect_uri, (params.get("resource") or base + MCP_PATH).rstrip("/"),
            " ".join(_scopes(params.get("scope", ""))), state, challenge, db.now(), db.after(minutes=10)))
    return rid


def _request(rid: str) -> dict:
    r = db.row("SELECT * FROM oauth_requests WHERE id = ?", (rid,))
    if not r or db.expired(r["expires_at"]) or r["status"] != "pending":
        raise OAuthError("invalid_request", "授权请求不存在、已过期或已处理，请回到命令行或 AI 工具重新发起。")
    return r


def describe(rid: str) -> dict:
    r = _request(rid)
    c = db.row("SELECT * FROM oauth_clients WHERE client_id = ?", (r["client_id"],))
    kind = "mcp" if r["resource"].endswith(MCP_PATH) else "cli"
    return {"client_name": c["name"] if c else r["client_id"], "redirect_host": urlsplit(r["redirect_uri"]).hostname,
            "scopes": r["scopes"].split(), "kind": kind, "builtin": r["client_id"] == CLI_CLIENT_ID}


def consent(rid: str, user: User, approve: bool, scopes: list[str] | None = None, label: str = "") -> str:
    """The signed-in user approves or denies; returns where the browser goes next (the client's redirect)."""
    if user.scopes is not None:
        raise OAuthError("access_denied", "授权必须由本人在浏览器里完成。")
    with db.tx() as c:
        r = c.execute("SELECT * FROM oauth_requests WHERE id = ?", (rid,)).fetchone()
        if not r or db.expired(r["expires_at"]) or r["status"] != "pending":
            raise OAuthError("invalid_request", "授权请求不存在、已过期或已处理。")
        c.execute("UPDATE oauth_requests SET status = ? WHERE id = ?", ("approved" if approve else "denied", rid))
        params = {"state": r["state"]} if r["state"] else {}
        if approve:
            asked = r["scopes"].split()
            granted = [s for s in SCOPES if s in asked and (scopes is None or s.replace("shoal:", "") in scopes or s in scopes)]
            if "shoal:read" not in granted:
                granted.insert(0, "shoal:read")
            client = c.execute("SELECT name FROM oauth_clients WHERE client_id = ?", (r["client_id"],)).fetchone()
            gid = uuid.uuid4().hex
            name = (client["name"] if client else r["client_id"]) + (f" · {label}" if label else "")
            c.execute("INSERT INTO oauth_grants(id, user_id, client_id, client_name, scopes, resource, created_at) "
                      "VALUES (?, ?, ?, ?, ?, ?, ?)", (gid, user.id, r["client_id"], name[:200], " ".join(granted), r["resource"], db.now()))
            code = secrets.token_urlsafe(32)
            c.execute("INSERT INTO oauth_tokens(id, grant_id, kind, token_hash, expires_at, created_at, extra) VALUES (?, ?, 'code', ?, ?, ?, ?)",
                      (uuid.uuid4().hex, gid, _sha(code), db.after(minutes=2), db.now(),
                       db.dumps({"challenge": r["code_challenge"], "redirect_uri": r["redirect_uri"], "client_id": r["client_id"]})))
            params["code"] = code
        else:
            params["error"] = "access_denied"
    p = urlsplit(r["redirect_uri"])
    return urlunsplit((p.scheme, p.netloc, p.path, urlencode([*parse_qsl(p.query), *params.items()]), ""))


def _issue(c, grant: dict) -> dict:
    access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    for kind, raw, exp in (("access", access, db.after(minutes=ACCESS_MIN)), ("refresh", refresh, db.after(days=REFRESH_DAYS))):
        c.execute("INSERT INTO oauth_tokens(id, grant_id, kind, token_hash, expires_at, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                  (uuid.uuid4().hex, grant["id"], kind, _sha(raw), exp, db.now()))
    return {"access_token": access, "refresh_token": refresh, "token_type": "Bearer", "expires_in": ACCESS_MIN * 60,
            "scope": grant["scopes"]}


def _grant_ok(grant) -> bool:
    if not grant or grant["revoked_at"]:
        return False
    u = accounts.get_user(grant["user_id"])
    return bool(u and u["status"] == "active")


def exchange(form: dict, base: str) -> dict:
    gt = form.get("grant_type", "")
    if gt not in ("authorization_code", "refresh_token"):
        raise OAuthError("unsupported_grant_type", "不支持这种授权方式。")
    kind, raw = ("code", form.get("code", "")) if gt == "authorization_code" else ("refresh", form.get("refresh_token", ""))
    replay = False
    with db.tx() as c:
        t = c.execute("SELECT * FROM oauth_tokens WHERE token_hash = ? AND kind = ?", (_sha(raw), kind)).fetchone()
        if not t or db.expired(t["expires_at"]):
            raise OAuthError("invalid_grant", "凭证不存在或已过期。")
        grant = c.execute("SELECT * FROM oauth_grants WHERE id = ?", (t["grant_id"],)).fetchone()
        if not _grant_ok(grant):
            raise OAuthError("invalid_grant", "授权已吊销或账号已停用，请重新授权。")
        if form.get("client_id") and form["client_id"] != grant["client_id"]:
            raise OAuthError("invalid_grant", "客户端不匹配。")
        if form.get("resource"):
            _check_resource(form["resource"], base)
            if form["resource"].rstrip("/") != grant["resource"]:
                raise OAuthError("invalid_grant", "资源地址不匹配。")
        if kind == "code":
            extra = db.loads(t["extra"], {})
            if form.get("client_id", "") != extra.get("client_id"):
                raise OAuthError("invalid_grant", "客户端不匹配。")
            verifier = form.get("code_verifier", "")
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
            if not re.fullmatch(r"[A-Za-z0-9._~-]{43,128}", verifier) or not secrets.compare_digest(challenge, extra.get("challenge", "")) \
                    or form.get("redirect_uri", extra.get("redirect_uri")) != extra.get("redirect_uri"):
                raise OAuthError("invalid_grant", "PKCE 或回调地址不匹配。")
        used = db.parse_time(t["used_at"]) if t["used_at"] else None
        if used and kind == "refresh" and (dt.datetime.now(dt.timezone.utc) - used).total_seconds() < 60:
            # two CLI processes refreshing at the same moment: refuse the second one without revoking the grant
            # (it picks up the tokens the first one saved)
            raise OAuthError("invalid_grant", "刷新令牌刚被另一个进程使用过，请重试。")
        if t["used_at"]:
            # a used code or refresh token came back: someone else has it — revoke the whole grant
            c.execute("UPDATE oauth_grants SET revoked_at = ? WHERE id = ?", (db.now(), grant["id"]))
            c.execute("DELETE FROM oauth_tokens WHERE grant_id = ?", (grant["id"],))
            replay = True
        else:
            c.execute("UPDATE oauth_tokens SET used_at = ? WHERE id = ?", (db.now(), t["id"]))
            result = _issue(c, dict(grant))
    if replay:
        raise OAuthError("invalid_grant", "凭证已被使用过，整个授权已吊销，请重新授权。")
    return result


def revoke_token(raw: str) -> None:
    t = db.row("SELECT grant_id FROM oauth_tokens WHERE token_hash = ?", (_sha(raw or ""),))
    if t:
        with db.tx() as c:
            c.execute("UPDATE oauth_grants SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL", (db.now(), t["grant_id"]))
            c.execute("DELETE FROM oauth_tokens WHERE grant_id = ?", (t["grant_id"],))


# ------------------------------------------------------------------ bearer tokens on requests
def resolve_bearer(raw: str, path: str) -> tuple[User | None, str]:
    t = db.row("SELECT * FROM oauth_tokens WHERE token_hash = ? AND kind IN ('access', 'manual')", (_sha(raw or ""),))
    if not t or db.expired(t["expires_at"]):
        return None, "访问令牌无效或已过期"
    grant = db.row("SELECT * FROM oauth_grants WHERE id = ?", (t["grant_id"],))
    if not _grant_ok(grant):
        return None, "授权已吊销或账号已停用"
    if t["kind"] == "access":
        want = MCP_PATH if path.startswith(MCP_PATH) else CLI_PATH
        if not grant["resource"].endswith(want):
            return None, "这个令牌不能用于该接口"
    u = accounts.get_user(grant["user_id"])
    now = db.now()
    last = db.parse_time(grant["last_used_at"])
    if last is None or (db.parse_time(now) - last).total_seconds() > 60:
        db.run("UPDATE oauth_grants SET last_used_at = ? WHERE id = ?", (now, grant["id"]))
    scopes = frozenset(s.replace("shoal:", "") for s in grant["scopes"].split())
    return accounts.context_user(u, scopes=scopes, grant_id=grant["id"]), ""


async def challenge(scope, receive, send, err: str = "") -> None:
    base = base_url(scope)
    rp = resource_path(scope.get("path", ""))
    meta = f"{base}/.well-known/oauth-protected-resource{rp}"
    header = f'Bearer resource_metadata="{meta}"' + (', error="invalid_token"' if err and err != "需要访问令牌" else "")
    if scope["type"] == "websocket":
        await send({"type": "websocket.close", "code": 4401})
        return
    await JSONResponse({"error": "invalid_token", "error_description": err or "需要访问令牌"}, status_code=401,
                       headers={"WWW-Authenticate": header, "Cache-Control": "no-store"})(scope, receive, send)


# ------------------------------------------------------------------ manual tokens and grant management
def create_manual_token(user: User, name: str, scopes: list[str], days: int) -> dict:
    name = (name or "").strip()[:80]
    if not name:
        raise ValueError("请给令牌起个名字。")
    days = max(1, min(int(days or 90), 365))
    granted = [s for s in SCOPES if s.replace("shoal:", "") in (scopes or []) or s in (scopes or [])]
    if "shoal:read" not in granted:
        granted.insert(0, "shoal:read")
    raw = "shoal_pat_" + secrets.token_urlsafe(32)
    gid = uuid.uuid4().hex
    with db.tx() as c:
        c.execute("INSERT INTO oauth_grants(id, user_id, client_id, client_name, scopes, resource, created_at) VALUES (?, ?, 'manual', ?, ?, '*', ?)",
                  (gid, user.id, name, " ".join(granted), db.now()))
        c.execute("INSERT INTO oauth_tokens(id, grant_id, kind, token_hash, expires_at, created_at) VALUES (?, ?, 'manual', ?, ?, ?)",
                  (uuid.uuid4().hex, gid, _sha(raw), db.after(days=days), db.now()))
    return {"token": raw, "grant_id": gid, "expires_in_days": days, "scopes": granted}


def list_grants(user_id: str) -> list[dict]:
    out = []
    for g in db.rows("SELECT * FROM oauth_grants WHERE user_id = ? AND revoked_at IS NULL ORDER BY created_at DESC", (user_id,)):
        kind = "manual" if g["client_id"] == "manual" else "mcp" if g["resource"].endswith(MCP_PATH) else "cli"
        exp = db.row("SELECT MAX(expires_at) AS e FROM oauth_tokens WHERE grant_id = ?", (g["id"],))
        out.append({"id": g["id"], "client_name": g["client_name"], "scopes": g["scopes"], "kind": kind,
                    "resource_label": {"mcp": "AI 工具（MCP）", "cli": "shoal 命令行", "manual": "手动令牌"}[kind],
                    "created_at": g["created_at"], "last_used_at": g["last_used_at"], "expires_at": exp["e"] if exp else None})
    return out


def revoke_grant(user_id: str, grant_id: str) -> None:
    with db.tx() as c:
        g = c.execute("SELECT * FROM oauth_grants WHERE id = ? AND user_id = ?", (grant_id, user_id)).fetchone()
        if not g:
            raise KeyError("授权不存在")
        c.execute("UPDATE oauth_grants SET revoked_at = ? WHERE id = ?", (db.now(), grant_id))
        c.execute("DELETE FROM oauth_tokens WHERE grant_id = ?", (grant_id,))


def record_call(target: str, args: dict | None = None, status: str = "ok") -> None:
    """Calls made with a CLI / MCP token, for the user's own call log (and counts for the administrator)."""
    u = current_user_or_none()
    if u is None or u.grant_id is None:
        return
    summary = ""
    if args:
        try:
            summary = db.dumps({k: v for k, v in args.items() if k not in ("password", "token")})[:300]
        except Exception:  # noqa: BLE001
            summary = ""
    try:
        db.run("INSERT INTO api_calls(at, grant_id, user_id, target, args_summary, status) VALUES (?, ?, ?, ?, ?, ?)",
               (db.now(), u.grant_id, u.id, target[:120], summary, status[:40]))
    except Exception:  # noqa: BLE001
        pass


def grant_run_guard(n_runs: int, sim: dict, pid: str, config_ids: list | None = None) -> None:
    """A CLI / MCP authorization may submit at most N runs per hour (stops a runaway script or AI)."""
    u = current_user_or_none()
    if u is None or u.grant_id is None:
        return
    from . import serversettings

    limit = int(serversettings.get("grant_runs_per_hour"))
    with db.tx() as c:
        g = c.execute("SELECT runs_hour_start, runs_hour_count FROM oauth_grants WHERE id = ?", (u.grant_id,)).fetchone()
        start, count = (g["runs_hour_start"], g["runs_hour_count"]) if g else (None, 0)
        t0 = db.parse_time(start)
        if t0 is None or dt.datetime.now(dt.timezone.utc) - t0 >= dt.timedelta(hours=1):
            start, count = db.now(), 0
        if count + n_runs > limit:
            raise RuntimeError(f"这个授权每小时最多提交 {limit} 个运行（管理员设定），本小时已提交 {count} 个。请稍后再试。")
        c.execute("UPDATE oauth_grants SET runs_hour_start = ?, runs_hour_count = ? WHERE id = ?", (start, count + n_runs, u.grant_id))


# ------------------------------------------------------------------ routes
router = APIRouter()


def _oauth_error(e: OAuthError, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": e.code, "error_description": str(e)}, status_code=status, headers={"Cache-Control": "no-store"})


def _server_only() -> None:
    if not server_mode():
        raise HTTPException(404, "桌面版不需要授权：命令行和 AI 工具直接连接本机")


def _protected(request: Request, path: str) -> dict:
    _server_only()
    base = base_url(request)
    return {"resource": base + path, "authorization_servers": [base], "scopes_supported": list(SCOPES),
            "bearer_methods_supported": ["header"], "resource_name": "Shoal"}


@router.get("/.well-known/oauth-protected-resource/api/v1/mcp")
def protected_mcp(request: Request) -> dict:
    return _protected(request, MCP_PATH)


@router.get("/.well-known/oauth-protected-resource/api/v1")
def protected_cli(request: Request) -> dict:
    return _protected(request, CLI_PATH)


@router.get("/.well-known/oauth-protected-resource")
def protected_root(request: Request) -> dict:
    return _protected(request, MCP_PATH)


def _as_metadata(request: Request) -> dict:
    _server_only()
    base = base_url(request)
    return {"issuer": base, "authorization_endpoint": base + "/oauth/authorize", "token_endpoint": base + "/oauth/token",
            "registration_endpoint": base + "/oauth/register", "revocation_endpoint": base + "/oauth/revoke",
            "response_types_supported": ["code"], "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"], "token_endpoint_auth_methods_supported": ["none"],
            "scopes_supported": list(SCOPES)}


@router.get("/.well-known/oauth-authorization-server")
def as_metadata(request: Request) -> dict:
    return _as_metadata(request)


@router.get("/.well-known/oauth-authorization-server/api/v1/mcp")
def as_metadata_mcp(request: Request) -> dict:
    return _as_metadata(request)


@router.get("/.well-known/openid-configuration")
def oidc_metadata(request: Request) -> dict:
    return _as_metadata(request)


@router.post("/oauth/register")
async def oauth_register(request: Request):
    _server_only()
    from .auth.web import client_ip

    hit("oauth-register", client_ip(request), 20)
    try:
        body = await request.json()
        return JSONResponse(register(body.get("client_name", "") or "AI 工具", body.get("redirect_uris") or []), status_code=201,
                            headers={"Cache-Control": "no-store"})
    except OAuthError as e:
        return _oauth_error(e)
    except ValueError:
        return _oauth_error(OAuthError("invalid_client_metadata", "请求格式无效"))


@router.get("/oauth/authorize")
def oauth_authorize(request: Request):
    _server_only()
    params = dict(request.query_params)
    try:
        rid = begin(params, base_url(request))
    except OAuthError as e:
        return _oauth_error(e)
    return RedirectResponse(f"/?oauth_request={rid}", status_code=302)


async def _form(request: Request) -> dict:
    raw = (await request.body()).decode("utf-8", "replace")
    if request.headers.get("content-type", "").startswith("application/json"):
        try:
            return {k: str(v) for k, v in (await request.json()).items()}
        except Exception:  # noqa: BLE001
            return {}
    return dict(parse_qsl(raw))


@router.post("/oauth/token")
async def oauth_token(request: Request):
    _server_only()
    from .auth.web import client_ip

    hit("oauth-token", client_ip(request), 60)
    try:
        return JSONResponse(exchange(await _form(request), base_url(request)), headers={"Cache-Control": "no-store"})
    except OAuthError as e:
        return _oauth_error(e)


@router.post("/oauth/revoke")
async def oauth_revoke(request: Request):
    _server_only()
    revoke_token((await _form(request)).get("token", ""))
    return JSONResponse({}, headers={"Cache-Control": "no-store"})


@router.get("/api/oauth/requests/{rid}")
def oauth_request_info(rid: str) -> dict:
    _server_only()
    if current_user_or_none() is None:
        raise HTTPException(401, "请先登录。")
    try:
        return describe(rid)
    except OAuthError as e:
        raise HTTPException(400, str(e)) from None


@router.post("/api/oauth/requests/{rid}")
def oauth_request_decide(rid: str, data: dict = Body(...)) -> dict:
    _server_only()
    u = current_user_or_none()
    if u is None:
        raise HTTPException(401, "请先登录。")
    try:
        return {"redirect": consent(rid, u, bool(data.get("approve")), data.get("scopes"), str(data.get("label", ""))[:60])}
    except OAuthError as e:
        raise HTTPException(400, str(e)) from None


@router.get("/api/me/grants")
def my_grants() -> list:
    _server_only()
    u = current_user_or_none()
    if u is None or u.scopes is not None:
        raise HTTPException(401, "请先登录。")
    return list_grants(u.id)


@router.delete("/api/me/grants/{gid}")
def my_grant_revoke(gid: str) -> dict:
    _server_only()
    u = current_user_or_none()
    if u is None or u.scopes is not None:
        raise HTTPException(401, "请先登录。")
    revoke_grant(u.id, gid)
    return {"ok": True}


@router.post("/api/me/tokens")
def my_token_create(data: dict = Body(...)) -> dict:
    _server_only()
    u = current_user_or_none()
    if u is None or u.scopes is not None:
        raise HTTPException(401, "请先登录。")
    hit("pat", u.id, 10)
    return create_manual_token(u, data.get("name", ""), data.get("scopes") or ["read", "run"], data.get("days", 90))


@router.get("/api/me/calls")
def my_calls(grant: str = "") -> list:
    _server_only()
    u = current_user_or_none()
    if u is None or u.scopes is not None:
        raise HTTPException(401, "请先登录。")
    if grant:
        return db.rows("SELECT * FROM api_calls WHERE user_id = ? AND grant_id = ? ORDER BY id DESC LIMIT 200", (u.id, grant))
    return db.rows("SELECT * FROM api_calls WHERE user_id = ? ORDER BY id DESC LIMIT 200", (u.id,))
