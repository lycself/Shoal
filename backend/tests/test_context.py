"""Run mode, current user and per-user paths (multi-user design §4.3, §6.1).

Run:  node scripts/venv.mjs -m unittest discover -s backend/tests -t backend -v
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from shoal import config, context, db, projects  # noqa: E402
from shoal.context import NoUserError, User, as_user, check_id  # noqa: E402


class WorkspaceCase(unittest.TestCase):
    """Each test gets a fresh workspace; SHOAL_MODE is set per test."""

    mode = "desktop"

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="shoal-ws-")
        self.ws = Path(self.tmp.name)
        self.env = mock.patch.dict(os.environ, {"SHOAL_WORKSPACE": str(self.ws), "SHOAL_MODE": self.mode})
        self.env.start()
        db.close_all()

    def tearDown(self) -> None:
        db.close_all()
        self.env.stop()
        self.tmp.cleanup()


class DesktopMode(WorkspaceCase):
    def test_local_user_root_is_workspace(self):
        self.assertEqual(context.current_user().id, context.LOCAL_USER_ID)
        self.assertEqual(context.user_root(), self.ws)
        self.assertEqual(config.projects_dir(), self.ws / "projects")
        self.assertEqual(config.trash_dir(), self.ws / "trash")

    def test_settings_file_stays_in_workspace(self):
        config.save_settings({"language": "en"})
        self.assertTrue((self.ws / "settings.json").exists())
        self.assertEqual(config.load_settings()["language"], "en")


class ServerMode(WorkspaceCase):
    mode = "server"

    def test_no_user_fails_closed(self):
        with self.assertRaises(NoUserError):
            config.projects_dir()
        with self.assertRaises(NoUserError):
            projects.list_projects()
        with self.assertRaises(NoUserError):
            config.load_settings()

    def test_users_have_separate_roots(self):
        a, b = User("u_aaaa1111"), User("u_bbbb2222")
        with as_user(a):
            self.assertEqual(config.projects_dir(), self.ws / "users" / a.id / "projects")
            p = projects.create_project("A 的项目", "blank")
            self.assertEqual(len(projects.list_projects()), 1)
        with as_user(b):
            self.assertEqual(projects.list_projects(), [])
            with self.assertRaises(KeyError):
                projects.get_project(p["id"])

    def test_env_api_key_not_shared(self):
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "sk-shared"}), as_user(User("u_aaaa1111")):
            self.assertEqual(config.load_settings()["assistant"]["api_key"], "")

    def test_background_thread_runs_as_owner(self):
        from shoal.runner import Job, Runner

        seen = {}
        with as_user(User("u_cccc3333")):
            job = Job("run", "p", "x")

        def work(j):
            seen["root"] = context.user_root()

        t = threading.Thread(target=Runner._as_owner, args=(work, job))
        t.start()
        t.join()
        self.assertEqual(seen["root"], self.ws / "users" / "u_cccc3333")


class Identifiers(unittest.TestCase):
    def test_rejects_paths(self):
        for bad in ["../x", "a/b", "..", ".", "", "a\\b", "x" * 200, "a b"]:
            with self.assertRaises(KeyError, msg=bad):
                check_id(bad)
        self.assertEqual(check_id("20261128-101502-a1b2"), "20261128-101502-a1b2")

    def test_inside(self):
        root = Path(tempfile.mkdtemp())
        (root / "a").mkdir()
        context.inside(root / "a", root)
        with self.assertRaises(KeyError):
            context.inside(root / ".." / "etc", root)

    def test_scopes(self):
        u = User("u", scopes=frozenset({"read", "run"}))
        self.assertTrue(u.has_scope("read"))
        self.assertTrue(u.has_scope("run"))
        self.assertFalse(u.has_scope("write"))
        self.assertTrue(User("u", scopes=frozenset({"write"})).has_scope("read"))
        self.assertTrue(User("u").has_scope("write"))  # browser session


class RelativePaths(unittest.TestCase):
    def test_forcing_paths_relative_to_run_dir(self):
        from shoal.sites.builder import _relativize_files

        root = Path(tempfile.mkdtemp())
        run = root / "runs" / "r1"
        g = {"surface": {"u10": {"file": str(run / "meteo.dat")}},
             "temperature": {"file": str(root / "site" / "t.dat")},
             "salinity": {"file": "sprof.dat"}}
        _relativize_files(g, run)
        self.assertEqual(g["surface"]["u10"]["file"], "meteo.dat")
        self.assertEqual(g["temperature"]["file"], "../../site/t.dat")
        self.assertEqual(g["salinity"]["file"], "sprof.dat")


if __name__ == "__main__":
    unittest.main()
