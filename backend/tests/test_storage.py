"""Quotas, trash and the shared cache (multi-user design §8, §14 P5)."""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from shoal import db, projects, storage  # noqa: E402
import shoal.server  # noqa: E402,F401 - registers its account hooks before any test patches them
from shoal.auth import accounts  # noqa: E402
from shoal.context import as_user  # noqa: E402


class Base(unittest.TestCase):
    mode = "server"

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="shoal-store-", ignore_cleanup_errors=True)
        self.ws = Path(self.tmp.name)
        self.env = mock.patch.dict(os.environ, {"SHOAL_WORKSPACE": str(self.ws), "SHOAL_MODE": self.mode,
                                                "SHOAL_PBKDF2_ITERATIONS": "100000"})
        self.env.start()
        self.hooks = mock.patch.object(accounts, "on_user_created", [])
        self.hooks.start()
        db.close_all()
        u = accounts.create_user("alice", "alice@xmu.edu.cn", "Alice", "ocean-2026")
        self.user = accounts.context_user(u)
        from shoal import serversettings

        serversettings.update({"disk_floor_gb": 0})  # the test machine's free disk is not under test here

    def tearDown(self) -> None:
        self.hooks.stop()
        db.close_all()
        self.env.stop()
        self.tmp.cleanup()


class Quota(Base):
    def test_usage_and_quota(self):
        with as_user(self.user):
            p = projects.create_project("A", "blank")
            big = projects.project_dir(p["id"]) / "blob.bin"
            big.write_bytes(b"\0" * (3 * 2**20))
            self.assertGreater(storage.scan_user(self.user.id)["bytes"], 3 * 2**20)
            accounts.set_allocation(self.user.id, {"quota_gb": 0.001}, None)
            storage.scan_user(self.user.id)
            s = storage.usage_summary(self.user.id)
            self.assertEqual(s["level"], "full")
            with self.assertRaises(RuntimeError) as e:
                storage.check_room(0)
            self.assertIn("配额已用完", str(e.exception))

    def test_submission_that_does_not_fit(self):
        with as_user(self.user):
            accounts.set_allocation(self.user.id, {"quota_gb": 1}, None)
            with self.assertRaises(RuntimeError) as e:
                storage.check_room(2 * storage.GB, "这次提交")
            self.assertIn("超出你剩余的配额", str(e.exception))
            storage.check_room(100 * 2**20)  # fits

    def test_disk_floor(self):
        from shoal import serversettings

        serversettings.update({"disk_floor_gb": 100000})
        with as_user(self.user), self.assertRaises(RuntimeError) as e:
            storage.check_room(0)
        self.assertIn("下限", str(e.exception))

    def test_estimate_without_history(self):
        with as_user(self.user):
            p = projects.create_project("A", "blank")
            sim = {"mode": "repeat", "repeat_year": 2014, "years": 1, "spinup_years": 4, "nlev": 83}
            est = storage.estimate_run_bytes(p["id"], sim, [projects.list_configs(p["id"])[0]["id"]])
            # ERSEM low-trophic only (≈107 output variables), 5 years of daily means on 83 levels: ≈40 MB
            self.assertTrue(20 * 2**20 < est < 80 * 2**20, est)


class Trash(Base):
    def test_restore_and_purge(self):
        with as_user(self.user):
            p = projects.create_project("A", "blank")
            projects.delete_project(p["id"])
            items = storage.list_trash()
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["label"], "A")
            storage.restore_trash(items[0]["name"])
            self.assertEqual(projects.get_project(p["id"])["name"], "A")
            projects.delete_project(p["id"])
            old = time.time() - 40 * 86400
            for item in storage.list_trash():
                os.utime(self.ws / "users" / self.user.id / "trash" / item["name"], (old, old))
        self.assertEqual(storage.purge_trash(self.user, 30), 1)
        with as_user(self.user):
            self.assertEqual(storage.list_trash(), [])


class TrashDates(Base):
    def test_old_project_deleted_today_is_kept(self):
        with as_user(self.user):
            p = projects.create_project("老项目", "blank")
            d = projects.project_dir(p["id"])
            old = time.time() - 90 * 86400
            os.utime(d, (old, old))  # last edited three months ago
            projects.delete_project(p["id"])
        self.assertEqual(storage.purge_trash(self.user, 30), 0)


class TimeWindows(unittest.TestCase):
    def test_month_windows(self):
        from shoal.api_v1 import _parse_time

        self.assertEqual(_parse_time("2015-01:2015-04"), ("2015-01-01", "2015-04-30"))
        self.assertEqual(_parse_time("2016-02:2016-02"), ("2016-02-01", "2016-02-29"))
        self.assertEqual(_parse_time("2015:2017"), ("2015-01-01", "2017-12-31"))
        with self.assertRaises(ValueError):
            _parse_time("2015-13:2016-01")


class Cache(unittest.TestCase):
    def test_atomic_write(self):
        d = Path(tempfile.mkdtemp())
        storage.atomic_write_text(d / "a.json", "{}")
        self.assertEqual((d / "a.json").read_text(), "{}")
        self.assertEqual([p.name for p in d.iterdir()], ["a.json"])

    def test_single_flight(self):
        from shoal.data import sources

        calls = []

        @sources._single_flight
        def fetch(lat, lon, progress=None):
            calls.append(1)
            time.sleep(0.2)
            return len(calls)

        out = []
        ts = [threading.Thread(target=lambda: out.append(fetch(1.0, 2.0, progress=lambda *a: None))) for _ in range(3)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(sorted(out), [1, 2, 3])  # serialized: a real fetch finds the first call's cache file

    def test_trim_cache(self):
        tmp = tempfile.TemporaryDirectory()
        with mock.patch.dict(os.environ, {"SHOAL_WORKSPACE": tmp.name}):
            from shoal.config import cache_dir

            for i in range(5):
                f = cache_dir() / "era5" / f"{i}.json"
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_bytes(b"\0" * 2**20)
                os.utime(f, (time.time() - 1000 + i, time.time() - 1000 + i))
            removed = storage.trim_cache(2.5 / 1024)  # 2.5 MB
            self.assertEqual(removed, 3)
            self.assertEqual(sorted(p.name for p in (cache_dir() / "era5").iterdir()), ["3.json", "4.json"])
        tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
