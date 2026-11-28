"""Slot allocation between users (multi-user design §7, §14 P4)."""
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

from shoal import db, scheduler  # noqa: E402
from shoal.context import User  # noqa: E402
from shoal.scheduler import Demand, allocate, pick  # noqa: E402


class Allocate(unittest.TestCase):
    def test_alone_gets_everything(self):
        self.assertEqual(allocate(11, [Demand("a", 50)], "dynamic"), {"a": 11})

    def test_equal_weights_split(self):
        a = allocate(11, [Demand("a", 50, oldest=1), Demand("b", 50, oldest=2)], "dynamic")
        self.assertEqual(sorted(a.values()), [5, 6])
        self.assertEqual(a["a"], 6)  # the one who waited longer gets the odd slot

    def test_unused_share_goes_to_others(self):
        self.assertEqual(allocate(11, [Demand("a", 2), Demand("b", 50)], "dynamic"), {"a": 2, "b": 9})

    def test_weights(self):
        a = allocate(12, [Demand("a", 50, weight=2.0), Demand("b", 50, weight=1.0)], "dynamic")
        self.assertEqual(a, {"a": 8, "b": 4})

    def test_pin_first(self):
        a = allocate(10, [Demand("a", 50, pin=7, oldest=2), Demand("b", 50, oldest=1), Demand("c", 50, oldest=3)], "dynamic")
        # the pinned slots count when the rest is split, so a pinned user does not also get a fair share on top
        self.assertEqual(a, {"a": 7, "b": 2, "c": 1})

    def test_cap_in_dynamic(self):
        self.assertEqual(allocate(11, [Demand("a", 50, cap=3), Demand("b", 50)], "dynamic"), {"a": 3, "b": 8})

    def test_manual_caps(self):
        self.assertEqual(allocate(11, [Demand("a", 50, cap=4), Demand("b", 2, cap=4)], "manual"), {"a": 4, "b": 2})

    def test_no_demand(self):
        self.assertEqual(allocate(11, [], "dynamic"), {})


class Pick(unittest.TestCase):
    def test_newcomer_gets_next_free_slot(self):
        # a filled all 11 slots while alone; b arrives; one of a's runs ends
        users = [Demand("a", 30, oldest=1), Demand("b", 10, oldest=2)]
        self.assertIsNone(pick(11, users, "dynamic", {"a": 11}, {"a": 19, "b": 10}))
        self.assertEqual(pick(11, users, "dynamic", {"a": 10}, {"a": 20, "b": 10}), "b")

    def test_manual_respects_cap(self):
        users = [Demand("a", 10, cap=2)]
        self.assertEqual(pick(11, users, "manual", {"a": 1}, {"a": 9}), "a")
        self.assertIsNone(pick(11, users, "manual", {"a": 2}, {"a": 8}))

    def test_global_limit(self):
        self.assertIsNone(pick(4, [Demand("a", 9), Demand("b", 9)], "dynamic", {"a": 2, "b": 2}, {"a": 7, "b": 7}))


class Dispatch(unittest.TestCase):
    """The real dispatcher with fake units: shares hold while both users have work."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="shoal-sched-", ignore_cleanup_errors=True)
        self.env = mock.patch.dict(os.environ, {"SHOAL_WORKSPACE": self.tmp.name, "SHOAL_MODE": "server"})
        self.env.start()
        db.close_all()

    def tearDown(self) -> None:
        db.close_all()
        self.env.stop()
        self.tmp.cleanup()

    def test_fair_share_and_cancel(self):
        from shoal import serversettings

        serversettings.update({"global_slots": 4, "compute_mode": "dynamic"})
        s = scheduler.Scheduler()
        gate = threading.Event()
        peak = {"a": 0, "b": 0}
        lock = threading.Lock()

        def work(uid):
            with lock:
                n = len(s.running.get(uid) or ())
                peak[uid] = max(peak[uid], n)
            gate.wait(5)

        a, b = User("a"), User("b")
        fa = [s.submit(a, lambda: work("a"), "ja") for _ in range(8)]
        time.sleep(0.2)
        self.assertEqual(len(s.running["a"]), 4)  # alone: every slot
        fb = [s.submit(b, lambda: work("b"), "jb") for _ in range(8)]
        time.sleep(0.1)
        self.assertEqual(len(s.running.get("b") or ()), 0)  # no pre-emption
        st = s.user_status("b")
        self.assertEqual(st["share"], 2)
        self.assertEqual(s.cancel_queued("ja"), 4)
        gate.set()
        for f in fb:
            f.result(timeout=10)
        self.assertTrue(all(f.cancelled() or f.done() for f in fa))
        self.assertLessEqual(peak["b"], 4)

    def test_manual_cap_per_user(self):
        from shoal import serversettings

        serversettings.update({"global_slots": 6, "compute_mode": "manual", "default_run_cap": 2})
        s = scheduler.Scheduler()
        gate = threading.Event()
        u = User("c")
        futs = [s.submit(u, lambda: gate.wait(5), "jc") for _ in range(5)]
        time.sleep(0.2)
        self.assertEqual(len(s.running["c"]), 2)
        gate.set()
        for f in futs:
            f.result(timeout=10)


class CancelAndPriority(Dispatch):
    def test_cancel_wakes_as_completed(self):
        from concurrent.futures import as_completed

        from shoal import serversettings

        serversettings.update({"global_slots": 1, "compute_mode": "dynamic"})
        s = scheduler.Scheduler()
        gate = threading.Event()
        u = User("d")
        blocker = s.submit(u, lambda: gate.wait(5), "other")
        queued = [s.submit(u, lambda: None, "study") for _ in range(3)]
        time.sleep(0.1)
        done = []
        t = threading.Thread(target=lambda: done.extend(as_completed(queued)))
        t.start()
        s.cancel_queued("study")
        t.join(2)
        self.assertFalse(t.is_alive(), "as_completed still waiting after cancel")
        self.assertEqual(len(done), 3)
        gate.set()
        blocker.result(5)

    def test_runs_before_shelf_columns(self):
        from shoal import serversettings

        serversettings.update({"global_slots": 1, "compute_mode": "dynamic"})
        s = scheduler.Scheduler()
        gate = threading.Event()
        order = []
        u = User("e")
        s.submit(u, lambda: gate.wait(5), "first")
        for i in range(3):
            s.submit(u, lambda i=i: order.append(f"col{i}"), "study", priority=1)
        s.submit(u, lambda: order.append("run"), "run1", priority=0)
        time.sleep(0.1)
        gate.set()
        for _ in range(50):
            if len(order) == 4:
                break
            time.sleep(0.05)
        self.assertEqual(order[0], "run")


class Recovery(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="shoal-rec-", ignore_cleanup_errors=True)
        self.env = mock.patch.dict(os.environ, {"SHOAL_WORKSPACE": self.tmp.name, "SHOAL_MODE": "desktop"})
        self.env.start()
        db.close_all()

    def tearDown(self) -> None:
        db.close_all()
        self.env.stop()
        self.tmp.cleanup()

    def test_running_marked_interrupted_queued_requeued(self):
        from shoal import projects, runner

        p = projects.create_project("R", "blank")
        projects.write_run(p["id"], {"id": "20260101-000000-aaaa", "label": "q", "status": "queued", "job_id": "jq",
                                     "spec": {}, "created": "x"})
        db.run("INSERT INTO jobs(id, user_id, kind, project, label, status, created, spec, meta) VALUES "
               "('jq', 'local', 'run', ?, 'q', 'queued', 'x', ?, ?)", (p["id"], db.dumps({"sim": {}}), db.dumps({"run_id": "20260101-000000-aaaa"})))
        db.run("INSERT INTO jobs(id, user_id, kind, project, label, status, created) VALUES "
               "('jr', 'local', 'run', ?, 'r', 'running', 'x')", (p["id"],))
        r = runner.Runner()
        with mock.patch.object(r.scheduler, "submit") as submit:
            r.recover()
        self.assertEqual(submit.call_count, 1)
        self.assertIn("jq", r.jobs)
        self.assertEqual(db.row("SELECT status FROM jobs WHERE id = 'jr'")["status"], "interrupted")


if __name__ == "__main__":
    unittest.main()
