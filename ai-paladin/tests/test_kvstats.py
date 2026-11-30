"""
K/V cache compression figures: measured, calculated and estimate kept apart.

Run from ai-paladin/:  python3 -m unittest tests.test_kvstats -v
"""

import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
os.environ.setdefault("AI_PALADIN_LOG_DIR",
                      tempfile.mkdtemp(prefix="ai-paladin-test-"))

from ai_paladin import paths                                 # noqa: E402
from ai_paladin.bus import metrics                           # noqa: E402
from ai_paladin.nodes import bots, ollama_service            # noqa: E402
from ai_paladin.server import kvstats                        # noqa: E402

HW = {"cpu": {"usable_threads": 16}, "ram": {"total_gb": 64.0},
      "usable_vram_gb": 0.0, "gpus": [],
      "ollama": {"mode": "user", "service_loaded": False}}
FACTS = {"layers": 24, "kv_bytes_per_token": 100_000.0}


def ps(size, ctx=8192):
    return [{"name": "gpt-oss:20b", "size": size, "size_vram": 0,
             "context_length": ctx}]


class KvTests(unittest.TestCase):
    in_force = "f16"
    loaded = None

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ai-paladin-cfg-")
        self.sink = os.path.join(self.dir, "metrics.jsonl")
        self.patches = [
            mock.patch.object(paths, "CONFIG_DIR", self.dir),
            mock.patch.object(metrics, "SINK", self.sink),
            mock.patch.object(bots, "installed", lambda: ["gpt-oss:20b"]),
            mock.patch.object(bots, "hardware", lambda: HW),
            mock.patch.object(bots, "model_facts", lambda tag: FACTS),
            mock.patch.object(kvstats, "loaded_models", lambda: self.loaded),
            mock.patch.object(ollama_service, "kv_in_force",
                              lambda hw, proc_root="/proc": {
                                  "type": self.in_force, "source": "test"}),
        ]
        for p in self.patches:
            p.start()
        bots.forget()
        kvstats._seen = None

    def tearDown(self):
        for p in self.patches:
            p.stop()
        bots.forget()
        kvstats._seen = None
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_calculated_from_the_models_own_dimensions(self):
        self.loaded = ps(15_000_000_000)
        row = kvstats.state()["models"][0]
        self.assertEqual(row["dimensions"], "ollama")
        calc = {r["type"]: r for r in row["calculated"]}
        self.assertAlmostEqual(calc["f16"]["kv_gb"], 0.819, places=3)
        self.assertAlmostEqual(calc["q8_0"]["saved_gb"], 0.384, places=3)
        self.assertEqual(row["bots"], ["engineer"])

    def test_turboquant_is_only_ever_an_estimate(self):
        self.loaded = ps(15_000_000_000)
        st = kvstats.state()
        self.assertFalse(st["turboquant"]["runs_here"])
        self.assertIn("not running", st["turboquant"]["label"])
        self.assertGreater(st["turboquant"]["would_save_gb"], 0)
        self.assertNotIn("turbo3", [t["id"] for t in st["types"]])
        with self.assertRaises(ValueError):
            bots.set_kv_cache("turbo3")

    def test_no_measured_saving_until_both_readings_exist(self):
        self.in_force, self.loaded = "q8_0", ps(14_600_000_000)
        self.assertIsNone(kvstats.state()["models"][0]["measured_saved_gb"])

    def test_measured_saving_needs_f16_and_compressed_at_the_same_context(self):
        self.in_force, self.loaded = "f16", ps(15_000_000_000)
        kvstats.state()
        self.in_force, self.loaded = "q8_0", ps(14_600_000_000)
        self.assertEqual(kvstats.state()["models"][0]["measured_saved_gb"], 0.4)
        # a different context length is a different measurement
        self.loaded = ps(14_300_000_000, ctx=4096)
        self.assertIsNone(kvstats.state()["models"][0]["measured_saved_gb"])

    def test_readings_survive_a_restart_through_the_metrics_file(self):
        self.in_force, self.loaded = "f16", ps(15_000_000_000)
        kvstats.state()
        kvstats._seen = None                         # the router restarts
        self.in_force, self.loaded = "q4_0", ps(14_400_000_000)
        self.assertEqual(kvstats.state()["models"][0]["measured_saved_gb"], 0.6)
        with open(self.sink, encoding="utf-8") as fh:
            self.assertEqual(sum('"kind": "kv"' in line for line in fh), 2)

    def test_chosen_is_not_shown_as_in_force(self):
        bots.set_kv_cache("q8_0")
        self.in_force, self.loaded = "f16", ps(15_000_000_000)
        st = kvstats.state()
        self.assertEqual(st["chosen"], "q8_0")
        self.assertEqual(st["in_force"]["type"], "f16")
        self.assertTrue(st["pending"])
        self.assertEqual(st["saved_now_gb"], 0)      # nothing is saved yet

    def test_unknown_process_settings_claim_nothing(self):
        self.in_force, self.loaded = "unknown", ps(15_000_000_000)
        st = kvstats.state()
        self.assertIsNone(st["saved_now_gb"])
        self.assertFalse(os.path.exists(self.sink))

    def test_ollama_down(self):
        st = kvstats.state()
        self.assertFalse(st["ollama_online"])
        self.assertEqual(st["models"], [])

    def test_metrics_lists_the_files_with_full_paths(self):
        files = {f["name"]: f for f in metrics.files()}
        self.assertTrue(os.path.isabs(files["metrics.jsonl"]["path"]))
        self.assertIn("hooks.jsonl", files)


if __name__ == "__main__":
    unittest.main()
