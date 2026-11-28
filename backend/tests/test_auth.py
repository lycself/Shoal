"""Accounts in server mode: e-mail codes, sessions, resets, admin actions (multi-user design §5, §14 P2)."""
from __future__ import annotations

import os
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from fastapi.testclient import TestClient  # noqa: E402

from shoal import db  # noqa: E402
import shoal.server  # noqa: E402,F401 - registers its account hooks before any test patches them
from shoal.auth import accounts, ratelimit  # noqa: E402


class ServerCase(unittest.TestCase):
    mode = "server"

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="shoal-auth-", ignore_cleanup_errors=True)
        self.ws = Path(self.tmp.name)
        self.env = mock.patch.dict(os.environ, {
            "SHOAL_WORKSPACE": str(self.ws), "SHOAL_MODE": self.mode, "SHOAL_MAIL_MODE": "log",
            "SHOAL_PBKDF2_ITERATIONS": "100000"})
        self.env.start()
        self.cool = mock.patch.object(accounts, "CODE_COOLDOWN_S", 0)
        self.cool.start()
        # the demo project a new account gets is built in a background thread: not in these tests
        self.hooks = mock.patch.object(accounts, "on_user_created", [])
        self.hooks.start()
        db.close_all()
        ratelimit.reset()
        from shoal.server import app

        self.client = TestClient(app)
        self.client.__enter__()

    def tearDown(self) -> None:
        self.client.__exit__(None, None, None)
        self.cool.stop()
        self.hooks.stop()
        db.close_all()
        self.env.stop()
        self.tmp.cleanup()

    # helpers
    def last_code(self, email: str) -> str:
        files = sorted((self.ws / "mail-log").glob(f"*{email}*"))
        self.assertTrue(files, f"no mail to {email}")
        m = re.search(r"验证码：(\d{6})", files[-1].read_text(encoding="utf-8"))
        self.assertTrue(m)
        return m.group(1)

    def register(self, username="alice", email="alice@stu.xmu.edu.cn", password="ocean-2026", client=None):
        c = client or self.client
        r = c.post("/api/auth/register/code", json={"email": email})
        self.assertEqual(r.status_code, 200, r.text)
        r = c.post("/api/auth/register", json={"username": username, "display_name": username.title(), "email": email,
                                               "code": self.last_code(email), "password": password,
                                               "confirm_password": password})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["user"]


class Registration(ServerCase):
    def test_full_flow(self):
        r = self.client.get("/api/projects")
        self.assertEqual(r.status_code, 401)
        u = self.register()
        self.assertEqual(u["username"], "alice")
        me = self.client.get("/api/me").json()
        self.assertEqual(me["user"]["email"], "alice@stu.xmu.edu.cn")
        self.assertEqual(self.client.get("/api/projects").status_code, 200)
        self.client.post("/api/auth/logout")
        self.assertEqual(self.client.get("/api/projects").status_code, 401)
        r = self.client.post("/api/auth/login", json={"identifier": "alice", "password": "wrong-pass"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("账号或密码错误", r.json()["detail"])
        r = self.client.post("/api/auth/login", json={"identifier": "ALICE@stu.xmu.edu.cn", "password": "ocean-2026"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.client.get("/api/projects").status_code, 200)

    def test_domain_restricted(self):
        r = self.client.post("/api/auth/register/code", json={"email": "bob@gmail.com"})
        self.assertEqual(r.status_code, 400)
        r = self.client.post("/api/auth/register/code", json={"email": "bob@mail.xmu.edu.cn"})
        self.assertEqual(r.status_code, 400)
        r = self.client.post("/api/auth/register/code", json={"email": "bob@XMU.edu.cn"})
        self.assertEqual(r.status_code, 200)

    def test_code_void_after_five_wrong(self):
        email = "carol@xmu.edu.cn"
        self.client.post("/api/auth/register/code", json={"email": email})
        code = self.last_code(email)
        wrong = "000000" if code != "000000" else "111111"
        body = {"username": "carol", "email": email, "password": "ocean-2026"}
        for i in range(5):
            r = self.client.post("/api/auth/register", json={**body, "code": wrong})
            self.assertEqual(r.status_code, 400)
        self.assertIn("作废", r.json()["detail"])
        r = self.client.post("/api/auth/register", json={**body, "code": code})
        self.assertEqual(r.status_code, 400)  # the right code no longer works

    def test_cooldown(self):
        with mock.patch.object(accounts, "CODE_COOLDOWN_S", 60):
            email = "dave@xmu.edu.cn"
            self.assertEqual(self.client.post("/api/auth/register/code", json={"email": email}).status_code, 200)
            r = self.client.post("/api/auth/register/code", json={"email": email})
            self.assertEqual(r.status_code, 400)
            self.assertIn("秒后", r.json()["detail"])

    def test_duplicate_email(self):
        self.register()
        r = self.client.post("/api/auth/register/code", json={"email": "alice@stu.xmu.edu.cn"})
        self.assertEqual(r.status_code, 400)


class Sessions(ServerCase):
    def test_disable_takes_effect_immediately(self):
        u = self.register()
        accounts.set_status(u["id"], "disabled", None)
        self.assertEqual(self.client.get("/api/projects").status_code, 401)
        r = self.client.post("/api/auth/login", json={"identifier": "alice", "password": "ocean-2026"})
        self.assertIn("停用", r.json()["detail"])

    def test_foreign_origin_rejected(self):
        self.register()
        r = self.client.post("/api/projects", json={"name": "x", "build_site": False},
                             headers={"Origin": "https://evil.example"})
        self.assertEqual(r.status_code, 403)
        r = self.client.post("/api/projects", json={"name": "x", "template": "blank", "build_site": False},
                             headers={"Origin": "http://testserver"})
        self.assertEqual(r.status_code, 200, r.text)

    def test_password_change_signs_out_other_sessions(self):
        self.register()
        other = TestClient(self.client.app)
        other.post("/api/auth/login", json={"identifier": "alice", "password": "ocean-2026"})
        self.assertEqual(other.get("/api/projects").status_code, 200)
        r = self.client.post("/api/auth/password", json={"current_password": "ocean-2026", "password": "reef-2027x"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.client.get("/api/projects").status_code, 200)
        self.assertEqual(other.get("/api/projects").status_code, 401)


class Reset(ServerCase):
    def test_self_service_reset(self):
        self.register()
        self.client.post("/api/auth/logout")
        r = self.client.post("/api/auth/reset/code", json={"email": "nobody@xmu.edu.cn"})
        self.assertEqual(r.status_code, 200)  # same answer for unknown addresses
        self.client.post("/api/auth/reset/code", json={"email": "alice@stu.xmu.edu.cn"})
        r = self.client.post("/api/auth/reset", json={"email": "alice@stu.xmu.edu.cn",
                                                      "code": self.last_code("alice@stu.xmu.edu.cn"), "password": "tide-2028x"})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.client.post("/api/auth/login", json={"identifier": "alice", "password": "tide-2028x"})
        self.assertEqual(r.status_code, 200)

    def test_admin_reset_forces_change(self):
        u = self.register()
        self.client.post("/api/auth/logout")
        accounts.admin_reset_password(u["id"], None)
        text = sorted((self.ws / "mail-log").glob("*alice*"))[-1].read_text(encoding="utf-8")
        temp = re.search(r"临时密码：(\S+)", text).group(1)
        r = self.client.post("/api/auth/login", json={"identifier": "alice", "password": temp})
        self.assertEqual(r.status_code, 200)
        r = self.client.get("/api/projects")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["code"], "must_change_password")
        r = self.client.post("/api/auth/password", json={"current_password": temp, "password": "kelp-2029x"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.client.get("/api/projects").status_code, 200)

    def test_admin_cannot_self_reset(self):
        accounts.create_user("ops", "ops@example.org", "运维", "admin-pass-1", role="admin", check_domain=False)
        self.client.post("/api/auth/reset/code", json={"email": "ops@example.org"})
        self.assertFalse(list((self.ws / "mail-log").glob("*ops@example.org*")) if (self.ws / "mail-log").exists() else [])


class Isolation(ServerCase):
    def test_users_see_only_their_projects(self):
        self.register()
        pa = self.client.post("/api/projects", json={"name": "A", "template": "blank", "build_site": False}).json()
        bob = TestClient(self.client.app)
        self.register("bob", "bob@xmu.edu.cn", client=bob)
        ids = [p["id"] for p in bob.get("/api/projects").json()]
        self.assertNotIn(pa["id"], ids)
        self.assertEqual(bob.get(f"/api/projects/{pa['id']}").status_code, 404)
        self.assertEqual(bob.delete(f"/api/projects/{pa['id']}").status_code, 404)
        self.assertEqual(bob.get("/api/projects/..%2F..%2Fsettings").status_code, 404)


class Desktop(ServerCase):
    mode = "desktop"

    def test_no_accounts_in_desktop_mode(self):
        self.assertEqual(self.client.post("/api/auth/login", json={}).status_code, 404)
        me = self.client.get("/api/me").json()
        self.assertEqual(me["mode"], "desktop")
        self.assertEqual(me["user"]["id"], "local")
        self.assertEqual(self.client.get("/api/projects").status_code, 200)


if __name__ == "__main__":
    unittest.main()
