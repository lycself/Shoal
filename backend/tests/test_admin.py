"""Admin API and CLI (multi-user design §9, §14 P6)."""
from __future__ import annotations

import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from fastapi.testclient import TestClient  # noqa: E402

from shoal import db  # noqa: E402
import shoal.server  # noqa: E402,F401 - registers its account hooks before any test patches them
from shoal.auth import accounts, ratelimit  # noqa: E402


class Admin(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="shoal-admin-", ignore_cleanup_errors=True)
        self.env = mock.patch.dict(os.environ, {"SHOAL_WORKSPACE": self.tmp.name, "SHOAL_MODE": "server",
                                                "SHOAL_MAIL_MODE": "log", "SHOAL_PBKDF2_ITERATIONS": "100000"})
        self.env.start()
        self.hooks = mock.patch.object(accounts, "on_user_created", [])
        self.hooks.start()
        db.close_all()
        ratelimit.reset()
        from shoal.admin.__main__ import main

        with redirect_stdout(io.StringIO()):
            main(["create-admin", "--username", "ops", "--email", "ops@example.org", "--password", "admin-pass-1"])
        accounts.create_user("alice", "alice@xmu.edu.cn", "Alice", "ocean-2026")
        from shoal.server import app

        self.admin = TestClient(app)
        self.admin.__enter__()
        self.user = TestClient(app)
        self.admin.post("/api/auth/login", json={"identifier": "ops", "password": "admin-pass-1"})
        self.user.post("/api/auth/login", json={"identifier": "alice", "password": "ocean-2026"})

    def tearDown(self) -> None:
        self.admin.__exit__(None, None, None)
        self.hooks.stop()
        db.close_all()
        self.env.stop()
        self.tmp.cleanup()

    def test_users_can_not_open_admin(self):
        for url in ("/api/admin/users", "/api/admin/resources", "/api/admin/system"):
            self.assertEqual(self.user.get(url).status_code, 403, url)
        self.assertEqual(TestClient(self.admin.app).get("/api/admin/users").status_code, 401)

    def test_usage_only(self):
        self.user.post("/api/projects", json={"name": "秘密课题", "template": "blank", "build_site": False})
        users = self.admin.get("/api/admin/users").json()
        alice = next(u for u in users if u["username"] == "alice")
        self.assertIn("used_gb", alice)
        self.assertIn("cpu_hours_30d", alice)
        self.assertNotIn("秘密课题", str(users))

    def test_allocation_and_settings(self):
        alice = next(u for u in self.admin.get("/api/admin/users").json() if u["username"] == "alice")
        r = self.admin.patch(f"/api/admin/users/{alice['id']}", json={"quota_gb": 5, "run_cap": 3, "weight": 2})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.user.get("/api/me/usage").json()["storage"]["quota_gb"], 5)
        r = self.admin.put("/api/admin/settings", json={"compute_mode": "manual", "global_slots": 1})
        self.assertEqual(r.status_code, 200, r.text)
        c = self.user.get("/api/me/usage").json()["compute"]
        self.assertEqual((c["mode"], c["cap"]), ("manual", 3))
        self.assertEqual(self.admin.put("/api/admin/settings", json={"global_slots": 10_000}).status_code, 400)
        self.assertEqual(self.admin.put("/api/admin/settings", json={"bogus": 1}).status_code, 400)

    def test_disable_and_reset(self):
        alice = next(u for u in self.admin.get("/api/admin/users").json() if u["username"] == "alice")
        self.admin.post(f"/api/admin/users/{alice['id']}/status", json={"status": "disabled"})
        self.assertEqual(self.user.get("/api/projects").status_code, 401)  # signed out at once
        r = self.user.post("/api/auth/login", json={"identifier": "alice", "password": "ocean-2026"})
        self.assertIn("停用", r.json()["detail"])
        self.admin.post(f"/api/admin/users/{alice['id']}/status", json={"status": "active"})
        self.user.post("/api/auth/login", json={"identifier": "alice", "password": "ocean-2026"})
        r = self.admin.post(f"/api/admin/users/{alice['id']}/reset-password")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn("临时密码：", r.text)  # the admin never sees it
        self.assertEqual(self.user.get("/api/projects").status_code, 401)  # sessions revoked
        me = self.admin.get("/api/me").json()["user"]
        self.assertEqual(self.admin.post(f"/api/admin/users/{me['id']}/status", json={"status": "disabled"}).status_code, 400)

    def test_resources_and_system(self):
        r = self.admin.get("/api/admin/resources").json()
        self.assertIn("max_slots", r["limits"])
        self.assertIn("cpu_logical", r["hardware"])
        s = self.admin.get("/api/admin/system").json()
        self.assertEqual(s["mail"]["mode"], "log")
        self.assertTrue(any(a["action"] == "create_admin_cli" for a in s["admin_actions"]))
        self.assertEqual(self.admin.post("/api/admin/mail-test").status_code, 200)


if __name__ == "__main__":
    unittest.main()
