"""The shoal CLI against a live server-mode backend (multi-user design §12.5, §14 P7).

A real uvicorn on a free port, so the CLI's loopback OAuth redirect and HTTP Range downloads are exercised for
real; the "browser" approval is done by a signed-in web session. GOTM parts are skipped without a kernel.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(REPO / "cli"))

import httpx  # noqa: E402

from shoal import db  # noqa: E402
from shoal.auth import accounts, ratelimit  # noqa: E402
from shoal.config import gotm_executable  # noqa: E402


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def run_cli(*args: str) -> tuple[int, str]:
    """Run the CLI in-process; returns (exit code, stdout — plus stderr when it failed)."""
    from shoal_cli.main import main

    out, err = io.StringIO(), io.StringIO()
    code = 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            main(list(args))
        except SystemExit as e:
            code = int(e.code or 0)
    return code, out.getvalue() if code == 0 else out.getvalue() + err.getvalue()


class LiveServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="shoal-cli-", ignore_cleanup_errors=True)
        ws = Path(cls.tmp.name) / "ws"
        cls.port = free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.env = mock.patch.dict(os.environ, {
            "SHOAL_WORKSPACE": str(ws), "SHOAL_MODE": "server", "SHOAL_MAIL_MODE": "log",
            "SHOAL_PBKDF2_ITERATIONS": "100000", "SHOAL_CONFIG_DIR": str(Path(cls.tmp.name) / "cfg"),
            "SHOAL_NO_UPDATE_CHECK": "1"})
        cls.env.start()
        os.environ.pop("SHOAL_PUBLIC_URL", None)
        db.close_all()
        ratelimit.reset()
        import uvicorn

        from shoal import serversettings
        from shoal.server import app

        serversettings.update({"disk_floor_gb": 0, "global_slots": 2})
        cls.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=cls.port, log_level="warning"))
        cls.thread = threading.Thread(target=cls.server.run, daemon=True)
        cls.thread.start()
        for _ in range(100):
            try:
                httpx.get(cls.base + "/api/health", timeout=1)
                break
            except httpx.HTTPError:
                time.sleep(0.1)
        accounts.create_user("alice", "alice@xmu.edu.cn", "Alice", "ocean-2026")  # gets the offline demo project
        cls.web = httpx.Client(base_url=cls.base, timeout=30)
        cls.web.post("/api/auth/login", json={"identifier": "alice", "password": "ocean-2026"}).raise_for_status()
        for _ in range(200):  # the demo project's site is built in the background
            ps = cls.web.get("/api/projects").json()
            if ps and ps[0].get("site_status") == "ready":
                break
            time.sleep(0.2)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.should_exit = True
        cls.thread.join(10)
        db.close_all()
        cls.env.stop()
        cls.tmp.cleanup()

    def approve(self, url: str) -> None:
        """What the user does in the browser: open the link (signed in) and click 授权."""
        r = self.web.get(url, follow_redirects=False)
        rid = parse_qs(urlsplit(r.headers["location"]).query)["oauth_request"][0]
        redirect = self.web.post(f"/api/oauth/requests/{rid}", json={"approve": True, "scopes": ["read", "run"]},
                                 headers={"Origin": self.base}).json()["redirect"]
        threading.Thread(target=lambda: httpx.get(redirect, timeout=10), daemon=True).start()

    def test_cli_end_to_end(self):
        from shoal_cli import config, login

        # 1. login through the browser flow
        http = httpx.Client(timeout=30)
        tok = login.oauth_login(self.base, ["read", "run"], http, browser=self.approve, timeout=30)
        config.store_profile("default", {"server": self.base, "mode": "server", "access_token": tok["access_token"],
                                         "refresh_token": tok["refresh_token"], "expires_at": tok["expires_at"], "token_kind": "oauth"})
        code, text = run_cli("whoami")
        self.assertEqual(code, 0, text)
        self.assertIn("alice", text)
        code, text = run_cli("usage")
        self.assertIn("磁盘", text)

        # 2. projects and configs
        code, text = run_cli("--json", "projects", "list")
        self.assertEqual(code, 0, repr(text))
        projects = json.loads(text)
        pid = projects[0]["id"]
        code, text = run_cli("projects", "show", pid[:6])
        self.assertIn("配置", text)
        code, text = run_cli("--json", "configs", "list", pid)
        cfgs = json.loads(text)
        ltl = next(c for c in cfgs if c["htl"] == "none")

        # 3. write needs the write scope
        code, text = run_cli("runs", "delete", pid, "nothing")
        self.assertNotEqual(code, 0)

        if gotm_executable() is None:
            self.skipTest("no GOTM kernel")
        # 4. submit, wait, logs, download a subset
        code, text = run_cli("--json", "runs", "submit", pid, "--config", ltl["id"])
        self.assertEqual(code, 0, text)
        rid = json.loads(text)[0]["run_id"]
        code, text = run_cli("runs", "wait", pid, rid, "--timeout", "600")
        self.assertEqual(code, 0, text)
        self.assertIn("全部完成", text)
        code, text = run_cli("runs", "logs", pid, rid, "--tail", "5")
        self.assertEqual(code, 0)
        out = Path(self.tmp.name) / "dl"
        code, text = run_cli("runs", "download", pid, rid, "-o", str(out), "--vars", "temp")
        self.assertEqual(code, 0, text)
        files = list(out.glob("*.nc"))
        self.assertEqual(len(files), 1)
        import xarray as xr

        with xr.open_dataset(files[0]) as ds:
            self.assertIn("temp", ds.data_vars)
            self.assertLess(len(ds.data_vars), 5)
        code, text = run_cli("runs", "download", pid, rid, "-o", str(out))
        self.assertEqual(code, 0, text)

        # 5. a scan creates configs (not started)
        code, text = run_cli("--json", "scan", pid, "--config", ltl["id"], "--param", "ltl.zoo_mortality_factor", "--values", "0.9,1.1")
        self.assertEqual(code, 0, text)
        self.assertEqual(len(json.loads(text)["configs"]), 2)

        # 6. logout revokes the token
        code, text = run_cli("logout")
        self.assertEqual(code, 0)
        code, text = run_cli("whoami")
        self.assertEqual(code, 4, text)


if __name__ == "__main__":
    unittest.main()
