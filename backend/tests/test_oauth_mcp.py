"""OAuth, the stable /api/v1 and the remote MCP endpoint (multi-user design §12, §14 P7)."""
from __future__ import annotations

import base64
import hashlib
import os
import secrets
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from fastapi.testclient import TestClient  # noqa: E402

from shoal import db  # noqa: E402
import shoal.server  # noqa: E402,F401 - registers its account hooks before any test patches them
from shoal.auth import accounts, ratelimit  # noqa: E402

BASE = "http://testserver"


def pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


class Server(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="shoal-oauth-", ignore_cleanup_errors=True)
        self.ws = Path(self.tmp.name)
        self.env = mock.patch.dict(os.environ, {"SHOAL_WORKSPACE": str(self.ws), "SHOAL_MODE": "server",
                                                "SHOAL_MAIL_MODE": "log", "SHOAL_PBKDF2_ITERATIONS": "100000"})
        self.env.start()
        os.environ.pop("SHOAL_PUBLIC_URL", None)
        self.hooks = mock.patch.object(accounts, "on_user_created", [])
        self.hooks.start()
        db.close_all()
        ratelimit.reset()
        from shoal.server import app

        self.app = app
        self.web = TestClient(app)
        self.web.__enter__()
        accounts.create_user("alice", "alice@xmu.edu.cn", "Alice", "ocean-2026")
        self.web.post("/api/auth/login", json={"identifier": "alice", "password": "ocean-2026"})
        self.pid = self.web.post("/api/projects", json={"name": "A", "template": "blank", "build_site": False}).json()["id"]

    def tearDown(self) -> None:
        self.web.__exit__(None, None, None)
        self.hooks.stop()
        db.close_all()
        self.env.stop()
        self.tmp.cleanup()

    # helpers
    def authorize(self, resource: str, scope: str = "shoal:read shoal:run", approve_scopes=None, client=None) -> tuple[dict, dict]:
        api = TestClient(self.app)
        if client is None:
            client = api.post("/oauth/register", json={"client_name": "Claude Code", "redirect_uris": ["http://127.0.0.1:33418/callback"]}).json()
        verifier, challenge = pkce()
        r = api.get("/oauth/authorize", params={"response_type": "code", "client_id": client["client_id"],
                                                "redirect_uri": client["redirect_uris"][0], "code_challenge": challenge,
                                                "code_challenge_method": "S256", "state": "xyz", "scope": scope,
                                                "resource": BASE + resource}, follow_redirects=False)
        self.assertEqual(r.status_code, 302, r.text)
        rid = parse_qs(urlsplit(r.headers["location"]).query)["oauth_request"][0]
        info = self.web.get(f"/api/oauth/requests/{rid}").json()
        self.assertEqual(info["client_name"], "shoal 命令行" if client["client_id"] == "shoal-cli" else "Claude Code")
        r = self.web.post(f"/api/oauth/requests/{rid}", json={"approve": True, "scopes": approve_scopes})
        q = parse_qs(urlsplit(r.json()["redirect"]).query)
        self.assertEqual(q["state"], ["xyz"])
        tok = api.post("/oauth/token", data={"grant_type": "authorization_code", "code": q["code"][0], "code_verifier": verifier,
                                             "redirect_uri": client["redirect_uris"][0], "client_id": client["client_id"],
                                             "resource": BASE + resource})
        self.assertEqual(tok.status_code, 200, tok.text)
        return tok.json(), {"code": q["code"][0], "verifier": verifier, "client": client}

    def rpc(self, token: str, method: str, params: dict | None = None, rid: int = 1):
        return TestClient(self.app).post("/api/v1/mcp", json={"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}},
                                         headers={"Authorization": f"Bearer {token}"})

    def call(self, token: str, tool: str, /, **args):
        r = self.rpc(token, "tools/call", {"name": tool, "arguments": args})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["result"]

    def ok(self, token: str, tool: str, /, **args):
        out = self.call(token, tool, **args)
        self.assertFalse(out.get("isError"), out["content"][0]["text"])
        import json

        return out["structuredContent"] if "structuredContent" in out else json.loads(out["content"][0]["text"])


class Discovery(Server):
    def test_challenge_points_to_metadata(self):
        r = TestClient(self.app).post("/api/v1/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertEqual(r.status_code, 401)
        self.assertIn('resource_metadata="http://testserver/.well-known/oauth-protected-resource/api/v1/mcp"', r.headers["www-authenticate"])
        meta = TestClient(self.app).get("/.well-known/oauth-protected-resource/api/v1/mcp").json()
        self.assertEqual(meta["resource"], BASE + "/api/v1/mcp")
        asm = TestClient(self.app).get("/.well-known/oauth-authorization-server").json()
        self.assertEqual(asm["code_challenge_methods_supported"], ["S256"])
        self.assertEqual(TestClient(self.app).get("/api/v1/info").json()["api"], 1)

    def test_cookie_session_cannot_use_v1(self):
        self.assertEqual(self.web.get("/api/v1/projects").status_code, 401)


class Flow(Server):
    def test_mcp_tools_by_scope(self):
        tok, _ = self.authorize("/api/v1/mcp")
        a = tok["access_token"]
        init = self.rpc(a, "initialize", {"protocolVersion": "2025-06-18"}).json()["result"]
        self.assertEqual(init["serverInfo"]["name"], "shoal")
        names = {t["name"] for t in self.rpc(a, "tools/list").json()["result"]["tools"]}
        self.assertIn("run_configs", names)
        self.assertNotIn("delete_project", names)
        out = self.rpc(a, "tools/call", {"name": "list_projects", "arguments": {}}).json()["result"]
        self.assertIn(self.pid, out["content"][0]["text"])
        out = self.rpc(a, "tools/call", {"name": "delete_project", "arguments": {"project_id": self.pid}}).json()["result"]
        self.assertTrue(out["isError"])
        self.assertEqual(self.web.get(f"/api/projects/{self.pid}").status_code, 200)  # not deleted
        res = self.rpc(a, "resources/list").json()["result"]["resources"]
        self.assertTrue(any(r["uri"].startswith("shoal://primer/") for r in res))
        # the call log shows up for the user
        calls = self.web.get("/api/me/calls").json()
        self.assertTrue(any(c["target"] == "mcp:list_projects" for c in calls))

    def test_token_bound_to_resource(self):
        tok, _ = self.authorize("/api/v1/mcp")
        r = TestClient(self.app).get("/api/v1/projects", headers={"Authorization": f"Bearer {tok['access_token']}"})
        self.assertEqual(r.status_code, 401)
        cli, _ = self.authorize("/api/v1")
        r = TestClient(self.app).get("/api/v1/projects", headers={"Authorization": f"Bearer {cli['access_token']}"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.rpc(cli["access_token"], "ping").status_code, 401)
        # bearer tokens never reach the web app's own API or the admin API
        r = TestClient(self.app).get("/api/projects", headers={"Authorization": f"Bearer {cli['access_token']}"})
        self.assertEqual(r.status_code, 401)

    def test_code_and_refresh_replay_revoke(self):
        tok, used = self.authorize("/api/v1")
        api = TestClient(self.app)
        again = api.post("/oauth/token", data={"grant_type": "authorization_code", "code": used["code"], "code_verifier": used["verifier"],
                                               "redirect_uri": used["client"]["redirect_uris"][0], "client_id": used["client"]["client_id"]})
        self.assertEqual(again.status_code, 400)
        r = api.get("/api/v1/projects", headers={"Authorization": f"Bearer {tok['access_token']}"})
        self.assertEqual(r.status_code, 401)  # code replay revoked the grant

        tok, used = self.authorize("/api/v1")
        new = api.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": tok["refresh_token"]}).json()
        self.assertIn("access_token", new)
        self.assertEqual(api.get("/api/v1/projects", headers={"Authorization": f"Bearer {new['access_token']}"}).status_code, 200)
        # reused within 60 s (two CLI processes refreshing at once): refused, but the grant survives
        bad = api.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": tok["refresh_token"]})
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(api.get("/api/v1/projects", headers={"Authorization": f"Bearer {new['access_token']}"}).status_code, 200)
        # reused later: treated as stolen, the whole grant is revoked
        db.run("UPDATE oauth_tokens SET used_at = ? WHERE used_at IS NOT NULL", (db.after(minutes=-5),))
        bad = api.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": tok["refresh_token"]})
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(api.get("/api/v1/projects", headers={"Authorization": f"Bearer {new['access_token']}"}).status_code, 401)

    def test_pkce_required(self):
        api = TestClient(self.app)
        client = api.post("/oauth/register", json={"client_name": "x", "redirect_uris": ["http://127.0.0.1:1/callback"]}).json()
        r = api.get("/oauth/authorize", params={"response_type": "code", "client_id": client["client_id"], "redirect_uri": "http://127.0.0.1:1/callback",
                                                "state": "s", "resource": BASE + "/api/v1/mcp"}, follow_redirects=False)
        self.assertEqual(r.status_code, 400)
        r = api.get("/oauth/authorize", params={"response_type": "code", "client_id": client["client_id"], "redirect_uri": "https://evil.example/cb",
                                                "code_challenge": pkce()[1], "code_challenge_method": "S256", "resource": BASE + "/api/v1/mcp"},
                    follow_redirects=False)
        self.assertEqual(r.status_code, 400)

    def test_cli_client_any_loopback_port(self):
        from shoal.oauth import CLI_CLIENT_ID

        tok, _ = self.authorize("/api/v1", client={"client_id": CLI_CLIENT_ID, "redirect_uris": ["http://127.0.0.1:51234/callback"]})
        self.assertEqual(tok["token_type"], "Bearer")

    def test_disable_revokes(self):
        tok, _ = self.authorize("/api/v1")
        accounts.set_status(accounts.find_user("alice")["id"], "disabled", None)
        r = TestClient(self.app).get("/api/v1/projects", headers={"Authorization": f"Bearer {tok['access_token']}"})
        self.assertEqual(r.status_code, 401)


class ManualTokens(Server):
    def test_manual_token_lifecycle(self):
        r = self.web.post("/api/me/tokens", json={"name": "lab script", "scopes": ["read"], "days": 30}).json()
        h = {"Authorization": f"Bearer {r['token']}"}
        api = TestClient(self.app)
        self.assertEqual(api.get("/api/v1/projects", headers=h).status_code, 200)
        self.assertEqual(api.post(f"/api/v1/projects/{self.pid}/runs", json={"config_ids": ["x"]}, headers=h).status_code, 403)
        self.assertEqual(self.rpc(r["token"], "ping").status_code, 200)  # manual tokens also work for MCP
        grants = self.web.get("/api/me/grants").json()
        self.assertEqual(grants[0]["kind"], "manual")
        self.web.delete(f"/api/me/grants/{grants[0]['id']}")
        self.assertEqual(api.get("/api/v1/projects", headers=h).status_code, 401)

    def test_grant_hourly_limit(self):
        from shoal import serversettings
        from shoal.context import User, as_user
        from shoal.oauth import grant_run_guard

        serversettings.update({"grant_runs_per_hour": 3})
        r = self.web.post("/api/me/tokens", json={"name": "t", "scopes": ["read", "run"]}).json()
        u = User(accounts.find_user("alice")["id"], scopes=frozenset({"read", "run"}), grant_id=r["grant_id"])
        with as_user(u):
            grant_run_guard(2, {}, self.pid)
            with self.assertRaises(RuntimeError):
                grant_run_guard(2, {}, self.pid)


class Downloads(Server):
    def test_signed_and_subset_download(self):
        import numpy as np
        import xarray as xr

        from shoal import projects
        from shoal.context import as_user

        u = accounts.context_user(accounts.find_user("alice"))
        rid = "20260101-000000-abcd"
        with as_user(u):
            projects.write_run(self.pid, {"id": rid, "label": "r", "status": "done", "spec": {}, "created": "x"})
            t = np.array(["2015-01-01", "2016-01-01", "2017-01-01", "2018-01-01"], dtype="datetime64[ns]")
            xr.Dataset({"P1_c": (("time", "z"), np.ones((4, 3))), "Z4_c": (("time", "z"), np.zeros((4, 3))),
                        "temp": (("time", "z"), np.ones((4, 3)))}, coords={"time": t, "z": [0.0, 1.0, 2.0]}).to_netcdf(
                projects.run_dir(self.pid, rid) / "result.nc")
        r = self.web.post("/api/me/tokens", json={"name": "t", "scopes": ["read", "run"]}).json()
        h = {"Authorization": f"Bearer {r['token']}"}
        api = TestClient(self.app)
        full = api.get(f"/api/v1/projects/{self.pid}/runs/{rid}/download", headers=h)
        self.assertEqual(full.status_code, 200)
        part = api.get(f"/api/v1/projects/{self.pid}/runs/{rid}/download", headers={**h, "Range": "bytes=0-9"})
        self.assertEqual(part.status_code, 206)
        sub = api.get(f"/api/v1/projects/{self.pid}/runs/{rid}/download", params={"vars": "P1_c", "time": "2016:2017"}, headers=h)
        self.assertEqual(sub.status_code, 200, sub.text)
        f = self.ws / "sub.nc"
        f.write_bytes(sub.content)
        ds = xr.open_dataset(f)
        self.assertEqual(list(ds.data_vars), ["P1_c"])
        self.assertEqual(ds.sizes["time"], 2)
        ds.close()
        link = self.rpc(r["token"], "tools/call", {"name": "download_run", "arguments": {"project_id": self.pid, "run_id": rid, "vars": ["Z4_c"]}}).json()
        url = link["result"]["structuredContent"]["url"]
        got = TestClient(self.app).get(urlsplit(url).path)  # no token needed: the link is the credential
        self.assertEqual(got.status_code, 200)
        self.assertEqual(TestClient(self.app).get(urlsplit(url).path[:-3] + "AAA").status_code, 404)

    def test_result_tools_are_thinned(self):
        import numpy as np
        import xarray as xr

        from shoal import projects
        from shoal.context import as_user

        u = accounts.context_user(accounts.find_user("alice"))
        rid = "20260101-000000-beef"
        with as_user(u):
            projects.write_run(self.pid, {"id": rid, "label": "长序列", "status": "done", "spec": {}, "created": "x"})
            t = np.arange("2015-01-01", "2017-12-31", dtype="datetime64[D]").astype("datetime64[ns]")
            z = np.array([-30.0, -20.0, -10.0, -1.0])
            xr.Dataset({"temp": (("time", "z"), np.random.rand(len(t), 4)), "h": (("time", "z"), np.full((len(t), 4), 10.0))},
                       coords={"time": t, "z": z}).to_netcdf(projects.run_dir(self.pid, rid) / "result.nc")
        tok, _ = self.authorize("/api/v1/mcp", scope="shoal:read shoal:run shoal:write")
        a = tok["access_token"]
        ts = self.ok(a, "result_timeseries", project_id=self.pid, run_ids=[rid], var="temp", mode="surface", max_points=50)
        self.assertIn("抽稀", ts["note"])
        s0 = ts["data"]["series"][0]
        lists = [v for v in s0.values() if isinstance(v, list)]
        self.assertTrue(lists and all(len(v) <= 50 for v in lists))
        self.assertEqual(len({len(v) for v in lists}), 1)  # dates and values stay aligned
        r = self.ok(a, "update_run", project_id=self.pid, run_id=rid, label="改过", starred=True)
        self.assertEqual((r["label"], r["starred"]), ("改过", True))
        self.assertEqual(self.web.get(f"/api/projects/{self.pid}/runs/{rid}").json()["label"], "改过")


class Desktop(unittest.TestCase):
    def test_desktop_needs_no_token(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        with mock.patch.dict(os.environ, {"SHOAL_WORKSPACE": tmp.name, "SHOAL_MODE": "desktop"}):
            db.close_all()
            from shoal.server import app

            c = TestClient(app)
            r = c.post("/api/v1/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
            self.assertEqual(r.status_code, 200)
            self.assertIn("delete_project", {t["name"] for t in r.json()["result"]["tools"]})
            self.assertEqual(c.get("/api/v1/info").json()["mode"], "desktop")
            self.assertEqual(c.get("/.well-known/oauth-authorization-server").status_code, 404)
            db.close_all()
        tmp.cleanup()



class FullAccess(Server):
    """An MCP authorization can do whatever its owner can do in the browser, except manage the account."""

    def test_default_offer_is_full_access(self):
        tok, _ = self.authorize("/api/v1/mcp", scope="")  # a client that names no scopes
        names = {t["name"] for t in self.rpc(tok["access_token"], "tools/list").json()["result"]["tools"]}
        for n in ("create_project", "update_project", "build_site", "create_upload_link", "save_experiment", "run_experiment",
                  "create_scan2d", "result_timeseries", "start_shelf_study", "restore_trash", "empty_trash", "update_settings"):
            self.assertIn(n, names)
        # nothing that manages the account itself
        for n in names:
            self.assertNotRegex(n, "password|email|token|grant|login|logout|api_key")

    def test_read_only_grant_sees_only_read_tools(self):
        tok, _ = self.authorize("/api/v1/mcp", scope="shoal:read")
        names = {t["name"] for t in self.rpc(tok["access_token"], "tools/list").json()["result"]["tools"]}
        self.assertIn("result_summary", names)
        self.assertNotIn("create_project", names)
        self.assertNotIn("update_project", names)

    def test_project_lifecycle(self):
        tok, _ = self.authorize("/api/v1/mcp", scope="shoal:read shoal:run shoal:write")
        a = tok["access_token"]
        t = self.ok(a, "list_templates")
        self.assertIn("topdown", [d["id"] for d in t["designs"]])
        p = self.ok(a, "create_project", name="MCP 项目", designs=["baseline"], hosts=["ersem"], build_site=False)
        pid = p["project_id"]
        self.assertEqual(self.web.get(f"/api/projects/{pid}").json()["name"], "MCP 项目")  # the browser sees it
        base = p["configs"][0]["id"]
        spec = self.ok(a, "get_config", project_id=pid, config_id=base)["spec"]
        c2 = self.ok(a, "create_config", project_id=pid, name="完整 spec", spec=spec)["config_id"]
        e = self.ok(a, "save_experiment", project_id=pid, name="对比", items=[{"config_id": base}, {"config_id": c2}])
        self.assertEqual(e["baseline"], base)
        e2 = self.ok(a, "save_experiment", project_id=pid, experiment_id=e["experiment_id"], name="改名")
        self.assertEqual(e2["name"], "改名")
        yaml = self.ok(a, "preview_fabm_yaml", project_id=pid, config_id=c2)["fabm_yaml"]
        self.assertIn("instances", yaml)
        u = self.ok(a, "update_project", project_id=pid, name="新名字", simulation={"spinup_years": 2})
        self.assertEqual((u["name"], u["simulation"]["spinup_years"]), ("新名字", 2))
        self.ok(a, "delete_experiment", project_id=pid, experiment_id=e["experiment_id"])
        self.ok(a, "delete_config", project_id=pid, config_id=c2)
        self.assertNotIn(c2, [c["id"] for c in self.web.get(f"/api/projects/{pid}/configs").json()])
        # delete → trash → restore; emptying needs an explicit confirm
        self.ok(a, "delete_project", project_id=pid)
        trash = self.ok(a, "list_trash")
        name = next(x["name"] for x in trash if x["name"].startswith(pid))
        self.ok(a, "restore_trash", name=name)
        self.assertEqual(self.web.get(f"/api/projects/{pid}").status_code, 200)
        self.assertTrue(self.call(a, "empty_trash", confirm=False)["isError"])
        self.assertEqual(self.ok(a, "empty_trash", confirm=True)["removed"], 0)
        # errors from reused web routes come back as tool errors, not 500s
        self.assertTrue(self.call(a, "run_file", project_id=pid, run_id="nope", name="gotm.log")["isError"])

    def test_editing_an_experiment_needs_write(self):
        tok, _ = self.authorize("/api/v1/mcp", scope="shoal:read shoal:run")
        a = tok["access_token"]
        cid = self.web.get(f"/api/projects/{self.pid}/configs").json()[0]["id"]
        e = self.ok(a, "save_experiment", project_id=self.pid, name="新实验", items=[{"config_id": cid}])
        out = self.call(a, "save_experiment", project_id=self.pid, experiment_id=e["experiment_id"], name="x")
        self.assertTrue(out["isError"])

    def test_settings_never_touch_the_ai_key(self):
        self.web.put("/api/settings", json={"assistant": {"api_key": "sk-test-1234567890"}})
        tok, _ = self.authorize("/api/v1/mcp", scope="shoal:read shoal:run shoal:write")
        a = tok["access_token"]
        s = self.ok(a, "get_settings")
        self.assertEqual(s["assistant"]["api_key"], "")
        self.ok(a, "update_settings", assistant_model="gpt-x", api_key="sk-evil", base_url="https://evil.example")  # extra args dropped
        from shoal.config import load_settings
        from shoal.context import as_user

        with as_user(accounts.context_user(accounts.find_user("alice"))):
            cur = load_settings()["assistant"]
        self.assertEqual((cur["model"], cur["api_key"], cur["base_url"]), ("gpt-x", "sk-test-1234567890", "https://api.openai.com/v1"))

    def test_upload_link(self):
        import io
        import zipfile

        from shoal import serversettings

        serversettings.update({"disk_floor_gb": 0})  # the test machine's free disk is not under test here
        tok, _ = self.authorize("/api/v1/mcp", scope="shoal:read shoal:run")
        link = self.ok(tok["access_token"], "create_upload_link", name="mysetup.zip")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("mysetup/gotm.yaml", "title: test\n")
        anon = TestClient(self.app)  # no cookie, no token: the link is the credential
        r = anon.post(urlsplit(link["url"]).path, content=buf.getvalue(), headers={"Content-Type": "application/zip"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["site"]["kind"], "imported")
        self.assertEqual(r.json()["path"].split("/")[-1], "mysetup")
        again = anon.post(urlsplit(link["url"]).path, content=buf.getvalue())
        self.assertEqual(again.status_code, 410)  # one use only
        # the uploaded set-up can be used as the project's site
        u = self.web.patch(f"/api/projects/{self.pid}", json={"site": r.json()["site"]})
        self.assertEqual(u.status_code, 200, u.text)
        # a download token is not an upload token
        dl = urlsplit(link["url"]).path.replace("/api/v1/ul/", "/api/v1/dl/")
        self.assertEqual(anon.get(dl).status_code, 404)


if __name__ == "__main__":
    unittest.main()
