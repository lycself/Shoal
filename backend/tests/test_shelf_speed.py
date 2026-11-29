"""Shelf estimates come from a speed measured on this machine (threed/speed.py), never from a built-in number."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from shoal import db, projects  # noqa: E402
from shoal.config import gotm_executable  # noqa: E402
from shoal.sites import builder as sites  # noqa: E402
from shoal.threed import resources, shelf, speed  # noqa: E402


class SpeedTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="shoal-speed-test-", ignore_cleanup_errors=True)
        self.ws = Path(self.tmp.name)
        self.env = mock.patch.dict(os.environ, {"SHOAL_WORKSPACE": str(self.ws), "SHOAL_MODE": "desktop"})
        self.env.start()
        db.close_all()
        speed._CACHE.clear()

    def tearDown(self) -> None:
        db.close_all()
        self.env.stop()
        self.tmp.cleanup()

    def _bench(self, rows: list[tuple[int, float]]) -> None:
        doc = {"date": "2026-11-29T10:00:00", "results": [{"n": n, "seconds_per_run": s, "failed": 0} for n, s in rows]}
        (self.ws / "benchmark.json").write_text(json.dumps(doc))

    def test_slowdown_interpolates_the_throughput_test(self):
        self.assertIsNone(speed.slowdown(11))  # never measured on this machine
        self._bench([(1, 10.0), (6, 12.0), (11, 15.0)])
        self.assertEqual(speed.slowdown(1), 1.0)
        self.assertAlmostEqual(speed.slowdown(6), 1.2)
        self.assertAlmostEqual(speed.slowdown(8), 1.32)
        self.assertAlmostEqual(speed.slowdown(22), 1.5)  # beyond the largest n: the last ratio

    def test_estimate_without_measurement_has_no_times(self):
        e = resources.estimate(100, 3, 30, 1800, None)
        self.assertIsNone(e["wall_minutes"])
        self.assertIsNone(e["cpu_hours"])
        self.assertFalse(e["measured"])
        self.assertIn("吞吐量测试", e["parallel_note"])

    def test_parallel_slowdown_scales_the_measured_speed(self):
        workers = resources.system_info()
        n = max(1, min(workers["max_parallel_runs"], workers["cpu_physical"]))
        self._bench([(1, 10.0), (max(2, n), 20.0)])
        e = resources.estimate(n * 10, 1, 30, 1800, 3.0)
        factor = speed.slowdown(n)
        self.assertAlmostEqual(e["parallel_factor"], round(factor, 2))
        self.assertAlmostEqual(e["wall_minutes"], round(3.0 * factor * n * 10 / n / 60, 1))

    @unittest.skipIf(gotm_executable() is None, "GOTM kernel not built")
    def test_plan_measures_each_configuration_and_save_reuses_it(self):
        p = projects.create_project("speed", "offline_demo")
        sites.build_case_site(projects.project_dir(p["id"]) / "site", "nns_annual")
        cfgs = projects.list_configs(p["id"])[:2]
        study = {"points": [{"i": 0, "lat": 55, "lon": 3, "depth": 40}] * 5, "config_ids": [c["id"] for c in cfgs],
                 "years": 2, "nlev": 20, "dt": 1800, "tide_scale": 1.0}
        est = shelf.estimate_study(p["id"], study, measure=True)
        self.assertTrue(est["measured"])
        self.assertEqual(len(est["per_config"]), len(cfgs))
        for part in est["per_config"]:
            self.assertGreater(part["sec_per_column_year"], 0)
            self.assertIsNotNone(part["wall_minutes"])
        again = shelf.estimate_study(p["id"], study)  # saving the study: no second measurement
        self.assertEqual([x["sec_per_column_year"] for x in again["per_config"]],
                         [x["sec_per_column_year"] for x in est["per_config"]])
        changed = shelf.estimate_study(p["id"], {**study, "nlev": 25})  # a different set-up is not measured yet
        self.assertFalse(changed["measured"])
        self.assertIsNone(changed["wall_minutes"])


if __name__ == "__main__":
    unittest.main()
