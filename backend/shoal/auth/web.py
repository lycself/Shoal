"""HTTP side of accounts: the middleware that binds the signed-in user, and the /api/auth + /api/me routes.

Browser requests authenticate with the ``shoal_session`` cookie (HttpOnly, SameSite=Lax); state-changing
cookie requests and WebSocket handshakes must come from our own origin. CLI and MCP requests carry an OAuth
bearer token instead (shoal.oauth) and may only use /api/v1. In desktop mode none of this applies: every request
runs as the local user.
"""
from __future__ import annotations

import os
from http.cookies import SimpleCookie

from fastapi import APIRouter, Body, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers

from ..context import current_user_or_none, reset_user, server_mode, set_user
from ..version import __version__
from . import accounts
from .ratelimit import RateLimited, hit  # noqa: F401 - RateLimited is re-exported for the server

COOKIE = "shoal_session"

# reachable without signing in (server mode)
PUBLIC_EXACT = {"/api/health", "/api/me", "/api/app", "/install.sh", "/install.ps1", "/favicon.ico", "/api/v1/info"}
PUBLIC_PREFIX = ("/api/auth/", "/.well-known/", "/oauth/", "/downloads/", "/api/v1/dl/", "/api/v1/ul/")
# allowed while the account must change its temporary password
CHANGE_PASSWORD_ALLOWED = {"/api/me", "/api/auth/password", "/api/auth/logout", "/api/auth/logout-all"}


def public_url() -> str:
    return os.environ.get("SHOAL_PUBLIC_URL", "").rstrip("/")


def client_ip(scope_or_request) -> str:
    scope = scope_or_request.scope if hasattr(scope_or_request, "scope") else scope_or_request
    client = scope.get("client") or ("", 0)
    ip = client[0] or ""
    # behind Caddy on the same machine: trust its X-Forwarded-For
    if ip in ("127.0.0.1", "::1"):
        xff = Headers(scope=scope).get("x-forwarded-for")
        if xff:
            ip = xff.split(",")[0].strip()
    return ip


def _origin_ok(scope) -> bool:
    h = Headers(scope=scope)
    origin = h.get("origin")
    if not origin:
        return True  # browsers always send Origin on cross-site POSTs and WebSocket handshakes
    allowed = {public_url()} if public_url() else set()
    host = h.get("x-forwarded-host") or h.get("host")
    if host:
        proto = h.get("x-forwarded-proto") or ("https" if scope.get("scheme") in ("https", "wss") else "http")
        allowed.add(f"{proto}://{host}")
    return origin.rstrip("/") in allowed


def _is_public(path: str) -> bool:
    if not path.startswith("/api/") and not path.startswith("/oauth/") and not path.startswith("/.well-known/"):
        return True  # the web app's static files
    return path in PUBLIC_EXACT or path.startswith(PUBLIC_PREFIX)


def _cookie_token(scope) -> str:
    raw = Headers(scope=scope).get("cookie")
    if not raw:
        return ""
    c = SimpleCookie()
    try:
        c.load(raw)
    except Exception:  # noqa: BLE001
        return ""
    m = c.get(COOKIE)
    return m.value if m else ""


async def _deny(scope, receive, send, status: int, detail: str, code: str = "") -> None:
    if scope["type"] == "websocket":
        await send({"type": "websocket.close", "code": 4000 + status})
        return
    body = {"detail": detail}
    if code:
        body["code"] = code
    await JSONResponse(body, status_code=status)(scope, receive, send)


def _no_framing(send):
    """No page of ours may be shown inside another site's frame (the OAuth consent page could be clickjacked)."""
    async def wrapped(message):
        if message["type"] == "http.response.start":
            headers = list(message.get("headers") or [])
            headers.append((b"x-frame-options", b"DENY"))
            headers.append((b"content-security-policy", b"frame-ancestors 'none'"))
            headers.append((b"x-content-type-options", b"nosniff"))
            message = {**message, "headers": headers}
        await send(message)
    return wrapped


LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "[::1]", "::1", "testserver"}


def _hostname(scope) -> str:
    """Host header without the port ('[::1]:8765' → '[::1]')."""
    h = Headers(scope=scope).get("host") or ""
    if h.startswith("["):
        return h.split("]")[0] + "]"
    return h.rsplit(":", 1)[0]


class AuthMiddleware:
    """Pure ASGI, so the ContextVar it sets is seen by the endpoint (and the threads it hands work to)."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            send = _no_framing(send)
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        if not server_mode():
            # desktop mode has no login at all: only this computer may talk to it (a mistyped SHOAL_MODE behind
            # a reverse proxy must not put every project on the network)
            host = _hostname(scope)
            if host and host not in LOOPBACK_HOSTS:
                return await _deny(scope, receive, send, 403, "桌面模式只接受本机访问；多人使用请以服务器模式（SHOAL_MODE=server）运行。")
            return await self.app(scope, receive, send)
        path = scope.get("path", "")
        state = scope.setdefault("state", {})
        user = None
        h = Headers(scope=scope)
        auth = h.get("authorization", "")
        if auth.lower().startswith("bearer "):
            from .. import oauth

            if not path.startswith("/api/v1/"):
                return await _deny(scope, receive, send, 401, "访问令牌只能用于 /api/v1 接口。")
            user, err = await run_in_threadpool(oauth.resolve_bearer, auth[7:].strip(), path)
            if user is None:
                return await oauth.challenge(scope, receive, send, err)
            try:
                hit("token", user.grant_id or "", 120)  # per authorization: a runaway script or AI
            except RateLimited as e:
                return await JSONResponse({"detail": str(e)}, status_code=429,
                                          headers={"Retry-After": str(e.retry_after)})(scope, receive, send)
        else:
            token = _cookie_token(scope)
            if token:
                found = await run_in_threadpool(accounts.session_user, token)
                if found:
                    u, sid = found
                    unsafe = scope["type"] == "websocket" or scope.get("method") not in ("GET", "HEAD", "OPTIONS")
                    if unsafe and not _origin_ok(scope):
                        return await _deny(scope, receive, send, 403, "请求来源不受信任。")
                    if u["must_change_password"] and path not in CHANGE_PASSWORD_ALLOWED and path.startswith("/api/"):
                        return await _deny(scope, receive, send, 403, "请先修改临时密码。", "must_change_password")
                    user = accounts.context_user(u)
                    state["shoal_session_id"] = sid
                    state["shoal_session_token"] = token
            if path.startswith("/api/v1/") and not path.startswith(("/api/v1/dl/", "/api/v1/ul/")) and path != "/api/v1/info":
                from .. import oauth

                return await oauth.challenge(scope, receive, send, "需要访问令牌")
        if user is None and not _is_public(path):
            return await _deny(scope, receive, send, 401, "请先登录。", "login_required")
        from ..oauth import REQUEST_BASE, base_url

        tok = set_user(user)
        btok = REQUEST_BASE.set(base_url(scope))  # links made inside the request (signed downloads) use this origin
        try:
            await self.app(scope, receive, send)
        finally:
            REQUEST_BASE.reset(btok)
            reset_user(tok)


# ------------------------------------------------------------------ routes
router = APIRouter()


def _server_only() -> None:
    if not server_mode():
        raise HTTPException(404, "桌面版没有账号功能")


def _secure_cookie(request: Request) -> bool:
    return public_url().startswith("https://") or request.headers.get("x-forwarded-proto") == "https"


def _set_session(response: Response, request: Request, token: str) -> None:
    response.set_cookie(COOKIE, token, max_age=accounts.SESSION_DAYS * 86400, httponly=True, samesite="lax",
                        secure=_secure_cookie(request), path="/")


def _ua(request: Request) -> str:
    return request.headers.get("user-agent", "")


def _require_user():
    u = current_user_or_none()
    if u is None or not server_mode():
        raise HTTPException(401, "请先登录。")
    return u


def rate_limited_response(exc: RateLimited) -> JSONResponse:
    return JSONResponse({"detail": str(exc)}, status_code=429, headers={"Retry-After": str(exc.retry_after)})


@router.get("/api/me")
def me() -> dict:
    out = {"mode": "server" if server_mode() else "desktop", "version": __version__}
    u = current_user_or_none()
    if not server_mode():
        out["user"] = {"id": u.id, "username": u.username, "display_name": u.display_name, "role": "admin",
                       "must_change_password": False}
        return out
    out["user"] = accounts.public(accounts.get_user(u.id)) if u else None
    from .mail import delivery_issue
    from .passwords import email_domains

    out["signup"] = {"email_domains": list(email_domains()), "mail_issue": delivery_issue()}
    return out


@router.patch("/api/me")
def patch_me(data: dict = Body(...)) -> dict:
    _server_only()
    return accounts.update_profile(_require_user().id, data)


@router.post("/api/auth/register/code")
def register_code(request: Request, data: dict = Body(...)) -> dict:
    _server_only()
    hit("register", client_ip(request), 12)
    return accounts.request_register_code(data.get("email", ""))


@router.post("/api/auth/register")
def register(request: Request, response: Response, data: dict = Body(...)) -> dict:
    _server_only()
    hit("register", client_ip(request), 12)
    u, token = accounts.register(data, client_ip(request), _ua(request))
    _set_session(response, request, token)
    return {"user": accounts.public(u)}


@router.post("/api/auth/login")
def login(request: Request, response: Response, data: dict = Body(...)) -> dict:
    _server_only()
    hit("login", client_ip(request), 20)
    hit("login-account", str(data.get("identifier", "")).strip().lower()[:200], 10, 300)  # guessing one account
    u, token = accounts.login(data.get("identifier", ""), data.get("password", ""), client_ip(request), _ua(request))
    _set_session(response, request, token)
    return {"user": accounts.public(u)}


@router.post("/api/auth/logout")
def logout(request: Request, response: Response) -> dict:
    _server_only()
    token = request.scope.get("state", {}).get("shoal_session_token") or request.cookies.get(COOKIE, "")
    if token:
        accounts.delete_session(token)
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.post("/api/auth/logout-all")
def logout_all(response: Response) -> dict:
    _server_only()
    accounts.delete_user_sessions(_require_user().id)
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.post("/api/auth/reset/code")
def reset_code(request: Request, data: dict = Body(...)) -> dict:
    _server_only()
    hit("reset", client_ip(request), 12)
    return accounts.request_reset_code(data.get("email", ""))


@router.post("/api/auth/reset")
def reset(request: Request, data: dict = Body(...)) -> dict:
    _server_only()
    hit("reset", client_ip(request), 12)
    return accounts.reset_password(data.get("email", ""), data.get("code", ""), data.get("password", ""),
                                   client_ip(request), _ua(request))


@router.post("/api/auth/password")
def change_password(request: Request, data: dict = Body(...)) -> dict:
    _server_only()
    u = _require_user()
    hit("password", u.id, 10)
    sid = request.scope.get("state", {}).get("shoal_session_id")
    return {"user": accounts.change_password(u.id, data.get("current_password", ""), data.get("password", ""), sid)}


@router.post("/api/auth/email/code")
def email_code(data: dict = Body(...)) -> dict:
    _server_only()
    u = _require_user()
    hit("email", u.id, 10)
    return accounts.request_email_change_code(u.id, data.get("password", ""), data.get("email", ""))


@router.post("/api/auth/email")
def email_confirm(data: dict = Body(...)) -> dict:
    _server_only()
    u = _require_user()
    hit("email", u.id, 10)
    return {"user": accounts.confirm_email_change(u.id, data.get("email", ""), data.get("code", ""))}

