"""HTTP client for the stable /api/v1 (internal to the CLI; not a public Python API)."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable

import httpx

from . import __version__


class ShoalError(Exception):
    def __init__(self, message: str, status: int = 0, exit_code: int = 1) -> None:
        super().__init__(message)
        self.status = status
        self.exit_code = exit_code


class NeedLogin(ShoalError):
    def __init__(self, message: str = "需要先登录：运行 shoal login") -> None:
        super().__init__(message, 401, exit_code=4)


def _message(r: httpx.Response) -> str:
    try:
        j = r.json()
    except ValueError:
        return r.text[:300] or f"HTTP {r.status_code}"
    if isinstance(j, dict):
        d = j.get("detail") or j.get("error_description") or j.get("error")
        if isinstance(d, str):
            return d
        if d is not None:
            return str(d)
    return str(j)[:300]


class Client:
    def __init__(self, prof: dict, save: Callable[[dict], None] | None = None, http: httpx.Client | None = None,
                 reload: Callable[[], dict] | None = None) -> None:
        if not prof.get("server"):
            raise NeedLogin("还没有设置服务器：运行 shoal login <服务器地址>")
        self.prof = prof
        self.base = prof["server"].rstrip("/")
        self.save = save or (lambda p: None)
        self.reload = reload
        self.http = http or httpx.Client(timeout=httpx.Timeout(60.0, read=600.0), follow_redirects=True,
                                         headers={"User-Agent": f"shoal-cli/{__version__}"})

    # --- tokens
    def _headers(self) -> dict:
        tok = self.prof.get("access_token")
        return {"Authorization": f"Bearer {tok}"} if tok and self.prof.get("mode") != "desktop" else {}

    def _refresh(self) -> bool:
        # another shoal process may already have rotated the refresh token: never send a stale one (the server
        # treats a refresh token used twice as stolen and revokes the authorization)
        if self.reload:
            fresh = self.reload()
            if fresh.get("refresh_token") and fresh.get("refresh_token") != self.prof.get("refresh_token"):
                self.prof.update({k: fresh[k] for k in ("access_token", "refresh_token", "expires_at") if k in fresh})
                if time.time() < float(self.prof.get("expires_at") or 0):
                    return True
        rt = self.prof.get("refresh_token")
        if not rt:
            return False
        r = self.http.post(self.base + "/oauth/token", data={"grant_type": "refresh_token", "refresh_token": rt,
                                                            "client_id": "shoal-cli", "resource": self.base + "/api/v1"})
        if r.status_code != 200:
            # another shoal process may have refreshed a moment ago: adopt the tokens it saved
            if self.reload:
                fresh = self.reload()
                if fresh.get("refresh_token") and fresh.get("refresh_token") != rt:
                    self.prof.update({k: fresh[k] for k in ("access_token", "refresh_token", "expires_at") if k in fresh})
                    return True
            return False
        t = r.json()
        self.prof.update({"access_token": t["access_token"], "refresh_token": t.get("refresh_token", rt),
                          "expires_at": time.time() + float(t.get("expires_in", 3600)) - 60})
        self.save(self.prof)
        return True

    def request(self, method: str, path: str, **kw) -> httpx.Response:
        if self.prof.get("expires_at") and time.time() > float(self.prof["expires_at"]):
            self._refresh()
        url = path if path.startswith("http") else self.base + "/api/v1" + path
        r = self.http.request(method, url, headers={**self._headers(), **kw.pop("headers", {})}, **kw)
        if r.status_code == 401 and self._refresh():
            r = self.http.request(method, url, headers={**self._headers(), **kw.pop("headers", {})}, **kw)
        if r.status_code == 401:
            raise NeedLogin(f"登录已失效（{_message(r)}）：重新运行 shoal login")
        if r.status_code == 403:
            raise ShoalError(_message(r), 403)
        if r.status_code >= 400:
            raise ShoalError(_message(r), r.status_code)
        return r

    def get(self, path: str, **kw) -> Any:
        return self.request("GET", path, **kw).json()

    def post(self, path: str, body: Any = None) -> Any:
        return self.request("POST", path, json=body if body is not None else {}).json()

    def patch(self, path: str, body: Any) -> Any:
        return self.request("PATCH", path, json=body).json()

    def delete(self, path: str) -> Any:
        return self.request("DELETE", path).json()

    def download(self, path: str, dest: Path, params: dict | None = None, progress: Callable[[int, int | None], None] | None = None) -> Path:
        """Stream to <dest>.part, resuming with HTTP Range when a partial file exists, then rename."""
        part = dest.with_name(dest.name + ".part")
        have = part.stat().st_size if part.exists() else 0
        headers = {"Range": f"bytes={have}-"} if have else {}
        url = self.base + "/api/v1" + path
        for attempt in (0, 1):
            with self.http.stream("GET", url, params=params, headers={**self._headers(), **headers}) as r:
                if r.status_code == 401 and attempt == 0 and self._refresh():
                    continue
                if r.status_code == 416:
                    # the partial file is not a prefix of the server's file any more: start over once
                    part.unlink(missing_ok=True)
                    if attempt == 0:
                        have, headers = 0, {}
                        continue
                    break
                if r.status_code >= 400:
                    r.read()
                    if r.status_code == 401:
                        raise NeedLogin()
                    raise ShoalError(_message(r), r.status_code)
                if r.status_code == 200:
                    have = 0  # the server sent the whole file
                total = r.headers.get("content-length")
                total_i = int(total) + have if total else None
                with open(part, "ab" if have else "wb") as f:
                    done = have
                    for chunk in r.iter_bytes(1 << 20):
                        f.write(chunk)
                        done += len(chunk)
                        if progress:
                            progress(done, total_i)
            break
        part.replace(dest)
        return dest
