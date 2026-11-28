"""shoal login: OAuth 2.1 with PKCE through the browser and a loopback redirect (like gcloud / gh)."""
from __future__ import annotations

import base64
import hashlib
import http.server as httpserver
import secrets
import threading
import time
import webbrowser
from typing import Callable
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

from .client import ShoalError

CLIENT_ID = "shoal-cli"

DONE_HTML = """<!doctype html><meta charset="utf-8"><title>Shoal</title>
<body style="font-family:system-ui,sans-serif;display:flex;align-items:center;justify-content:center;height:90vh;color:#14181f">
<div style="text-align:center"><h2>{title}</h2><p>{text}</p></div></body>"""


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def oauth_login(base: str, scopes: list[str], http: httpx.Client, browser: Callable[[str], object] | None = None,
                timeout: float = 300.0, echo: Callable[[str], None] = print) -> dict:
    """Run the browser flow; returns the token response. ``browser(url)`` replaces opening a browser (tests)."""
    meta_r = http.get(base + "/.well-known/oauth-authorization-server")
    if meta_r.status_code != 200:
        raise ShoalError("这个服务器没有开放命令行授权（可能是桌面版或较旧的版本）")
    meta = meta_r.json()
    result: dict = {}
    got = threading.Event()

    class Handler(httpserver.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            u = urlsplit(self.path)
            if u.path != "/callback":
                self.send_response(404)
                self.end_headers()
                return
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            result.update(q)
            ok = "code" in q
            body = DONE_HTML.format(title="授权完成" if ok else "授权已取消",
                                    text="可以关闭这个页面，回到终端继续。" if ok else "终端里的登录已停止。").encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            got.set()

        def log_message(self, *a):  # silence
            pass

    srv = httpserver.HTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        verifier, challenge = _pkce()
        state = secrets.token_urlsafe(16)
        redirect = f"http://127.0.0.1:{port}/callback"
        url = meta["authorization_endpoint"] + "?" + urlencode({
            "response_type": "code", "client_id": CLIENT_ID, "redirect_uri": redirect, "code_challenge": challenge,
            "code_challenge_method": "S256", "state": state, "resource": base + "/api/v1",
            "scope": " ".join(f"shoal:{s}" for s in scopes)})
        if browser is None:
            echo("正在打开浏览器完成授权……")
            echo(f"（如果浏览器没有自动打开，请复制这个地址到浏览器：{url}）")
            try:
                webbrowser.open(url)
            except Exception:  # noqa: BLE001
                pass
        else:
            browser(url)
        if not got.wait(timeout):
            raise ShoalError(f"等待浏览器授权超时（{int(timeout)} 秒）")
    finally:
        srv.shutdown()
        srv.server_close()
    if result.get("error"):
        raise ShoalError("授权被拒绝" if result["error"] == "access_denied" else f"授权失败：{result['error']}")
    if result.get("state") != state:
        raise ShoalError("授权回调的 state 不匹配，已中止")
    r = http.post(meta["token_endpoint"], data={"grant_type": "authorization_code", "code": result["code"],
                                                "code_verifier": verifier, "redirect_uri": redirect, "client_id": CLIENT_ID,
                                                "resource": base + "/api/v1"})
    if r.status_code != 200:
        try:
            msg = r.json().get("error_description") or r.text
        except ValueError:
            msg = r.text
        raise ShoalError(f"换取令牌失败：{msg}")
    tok = r.json()
    tok["expires_at"] = time.time() + float(tok.get("expires_in", 3600)) - 60
    return tok
