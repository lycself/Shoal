"""User isolation in server mode: events, jobs, proposals, uploads, tool scopes (design §6, §14 P3)."""
from __future__ import annotations

import asyncio
import io
import os
import stat
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from fastapi.testclient import TestClient  # noqa: E402

from shoal import db, events, imports, ops, projects  # noqa: E402
import shoal.server  # noqa: E402,F401 - registers its account hooks before any test patches them
from shoal.auth import accounts, ratelimit  # noqa: E402
from shoal.context import User, as_user  # noqa: E402

A, B = User("u_aaaa000001", username="alice"), User("u_bbbb000002", username="bob")


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="shoal-iso-", ignore_cleanup_errors=True)
        self.ws = Path(self.tmp.name)
        self.env = mock.patch.dict(os.environ, {"SHOAL_WORKSPACE": str(self.ws), "SHOAL_MODE": "server",
                                                "SHOAL_MAIL_MODE": "log", "SHOAL_PBKDF2_ITERATIONS": "100000"})
        self.env.start()
        db.close_all()

    def tearDown(self) -> None:
        db.close_all()
        self.env.stop()
        self.tmp.cleanup()


class Events(Base):
    def test_events_reach_only_their_owner(self):
        async def main():
            events.bind_loop(asyncio.get_running_loop())
            qa, qb = events.subscribe(A.id), events.subscribe(B.id)
            with as_user(A):
                events.emit("runs", {"project": "p"})
            events.emit("job", {"id": "j"}, owner=B)
            events.emit("orphan", {})  # no user bound: dropped in server mode
            events.broadcast("restart", {})
            await asyncio.sleep(0.05)
            got_a = [qa.get_nowait()["event"] for _ in range(qa.qsize())]
            got_b = [qb.get_nowait()["event"] for _ in range(qb.qsize())]
            events.unsubscribe(qa)
            events.unsubscribe(qb)
            return got_a, got_b

        got_a, got_b = asyncio.run(main())
        self.assertEqual(got_a, ["runs", "restart"])
        self.assertEqual(got_b, ["job", "restart"])


class Proposals(Base):
    def test_proposals_are_per_user(self):
        with as_user(A):
            p = projects.create_project("A", "blank")
            cid = projects.list_configs(p["id"])[0]["id"]
            r = ops.call("propose_config_change", {"project_id": p["id"], "config_id": cid,
                                                   "spec_patch": {"ltl": {"zoo_mortality_factor": 1.1}}, "reason": "test"})
            self.assertEqual(len(ops.list_proposals()), 1)
        with as_user(B):
            self.assertEqual(ops.list_proposals(), [])
            with self.assertRaises(KeyError):
                ops.apply_proposal(r["proposal_id"])
        with as_user(A):
            self.assertEqual(ops.apply_proposal(r["proposal_id"])["status"], "applied")


class Scopes(Base):
    def test_token_scopes_limit_tools(self):
        reader = User(A.id, scopes=frozenset({"read"}))
        with as_user(reader):
            names = {t["name"] for t in ops.mcp_tools()}
            self.assertIn("list_projects", names)
            self.assertNotIn("run_configs", names)
            self.assertNotIn("delete_runs", names)
            with self.assertRaises(ops.ToolDenied):
                ops.call("run_configs", {"project_id": "x", "config_ids": []}, source="mcp")
        with as_user(User(A.id, scopes=frozenset({"read", "run"}))):
            names = {t["name"] for t in ops.mcp_tools()}
            self.assertIn("run_configs", names)
            self.assertNotIn("delete_project", names)

    def test_param_paths(self):
        self.assertEqual(ops.parse_param("htl.e2e.params.F1.m"), {"kind": "e2e", "group": "F1", "key": "m", "label": "F1.m"})
        self.assertEqual(ops.parse_param("ltl.zoo_mortality_factor")["kind"], "ltl")
        self.assertEqual(ops.parse_param("fabm:instances/N1/parameters/a")["path"], "instances/N1/parameters/a")
        with self.assertRaises(ValueError):
            ops.parse_param("../x")


def _zip(entries: list[tuple[str, bytes, int | None]]) -> Path:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data, mode in entries:
            info = zipfile.ZipInfo(name)
            if mode is not None:
                info.external_attr = mode << 16
            z.writestr(info, data)
    f = Path(tempfile.mkdtemp()) / "x.zip"
    f.write_bytes(buf.getvalue())
    return f


class Uploads(Base):
    def test_safe_extract(self):
        with as_user(A):
            ok = imports.extract(_zip([("case/gotm.yaml", b"title: x\n", None), ("case/meteo.dat", b"1", None)]),
                                 imports.imports_dir() / "i1", "case.zip")
            self.assertEqual(ok["path"], "i1/case")
            self.assertEqual(imports.resolve(ok["path"]), (self.ws / "users" / A.id / "imports" / "i1" / "case").resolve())
            for bad in ([("../evil.txt", b"x", None), ("gotm.yaml", b"", None)],
                        [("/abs/gotm.yaml", b"", None)],
                        [("gotm.yaml", b"", None), ("link", b"/etc/passwd", stat.S_IFLNK | 0o777)],
                        [("readme.txt", b"no setup", None)]):
                with self.assertRaises(ValueError):
                    imports.extract(_zip(bad), imports.imports_dir() / "bad", "bad.zip")
            with self.assertRaises(KeyError):
                imports.resolve("../../" + B.id + "/imports/x")


class Api(Base):
    def setUp(self) -> None:
        super().setUp()
        ratelimit.reset()
        self.hooks = mock.patch.object(accounts, "on_user_created", [])
        self.hooks.start()
        from shoal import serversettings
        from shoal.server import app

        serversettings.update({"disk_floor_gb": 0})  # the test machine's free disk is not under test here
        self.app = app
        self.a = TestClient(app)
        self.a.__enter__()
        self.b = TestClient(app)
        accounts.create_user("alice", "alice@xmu.edu.cn", "Alice", "ocean-2026")
        accounts.create_user("bob", "bob@xmu.edu.cn", "Bob", "ocean-2026")
        self.a.post("/api/auth/login", json={"identifier": "alice", "password": "ocean-2026"})
        self.b.post("/api/auth/login", json={"identifier": "bob", "password": "ocean-2026"})

    def tearDown(self) -> None:
        self.a.__exit__(None, None, None)
        self.hooks.stop()
        super().tearDown()

    def test_other_users_ids_are_404(self):
        p = self.a.post("/api/projects", json={"name": "A", "template": "blank", "build_site": False}).json()
        pid = p["id"]
        cid = self.a.get(f"/api/projects/{pid}/configs").json()[0]["id"]
        # a fake run record owned by A
        u = accounts.find_user("alice")
        with as_user(accounts.context_user(u)):
            projects.write_run(pid, {"id": "20260101-000000-abcd", "label": "r", "status": "done", "spec": {}, "created": "x"})
        rid = "20260101-000000-abcd"
        for method, url in [("get", f"/api/projects/{pid}"), ("patch", f"/api/projects/{pid}"), ("delete", f"/api/projects/{pid}"),
                            ("get", f"/api/projects/{pid}/configs"), ("delete", f"/api/projects/{pid}/configs/{cid}"),
                            ("get", f"/api/projects/{pid}/runs"), ("get", f"/api/projects/{pid}/runs/{rid}"),
                            ("get", f"/api/projects/{pid}/runs/{rid}/file/gotm.log"), ("delete", f"/api/projects/{pid}/runs/{rid}"),
                            ("post", f"/api/projects/{pid}/site/build"), ("get", f"/api/projects/{pid}/experiments"),
                            ("get", f"/api/projects/{pid}/shelf"), ("post", "/api/jobs/somejob/cancel")]:
            kw = {"json": {}} if method in ("post", "patch") else {}
            r = getattr(self.b, method)(url, **kw)
            self.assertEqual(r.status_code, 404, f"{method} {url} -> {r.status_code} {r.text[:120]}")
        # A still has everything
        self.assertEqual(self.a.get(f"/api/projects/{pid}/runs/{rid}").status_code, 200)

    def test_system_details_admin_only(self):
        info = self.b.get("/api/system").json()
        self.assertNotIn("memory_total_gb", info)
        self.assertIn("max_parallel_runs", info)

    def test_settings_hide_server_parallelism(self):
        self.b.put("/api/settings", json={"max_parallel_runs": 99, "assistant": {"model": "m"}})
        s = self.b.get("/api/settings").json()
        self.assertNotIn("max_parallel_runs", s)
        self.assertEqual(s["assistant"]["model"], "m")

    def test_upload_zip(self):
        data = _zip([("setup/gotm.yaml", b"title: x\n", None)]).read_bytes()
        r = self.a.post("/api/imports?name=setup.zip", content=data, headers={"Content-Type": "application/zip"})
        self.assertEqual(r.status_code, 200, r.text)
        p = self.a.post("/api/projects", json={"name": "A", "template": "blank", "build_site": False}).json()
        r = self.b.post("/api/projects", json={"name": "B", "template": "blank", "build_site": False}).json()
        bad = self.b.patch(f"/api/projects/{r['id']}", json={"site": {"kind": "imported", "path": "../../" + accounts.find_user("alice")["id"] + "/imports/" + r["id"]}})
        self.assertEqual(bad.status_code, 404)
        bad = self.b.patch(f"/api/projects/{r['id']}", json={"site": {"kind": "imported", "path": "/etc"}})
        self.assertIn(bad.status_code, (400, 404))
        del p


if __name__ == "__main__":
    unittest.main()
