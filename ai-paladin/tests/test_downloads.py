"""
Model downloads: only on a confirmed request, never when sealed.

Run from ai-paladin/:  python3 -m unittest tests.test_downloads -v

No network: Ollama's pull stream is stood in for.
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
from ai_paladin.nodes import bots                            # noqa: E402
from ai_paladin.security import egress_guard                 # noqa: E402
from ai_paladin.server import api_guard, downloads           # noqa: E402

HW = {"cpu": {"usable_threads": 16}, "ram": {"total_gb": 64.0},
      "usable_vram_gb": 0.0, "gpus": [],
      "disk": {"free_gb": 500.0, "path": "/models"},
      "ollama": {"mode": "user", "answering": True}}


class DownloadTests(unittest.TestCase):
    installed = ["gpt-oss:20b", "all-minilm:latest"]
    hw = HW

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ai-paladin-cfg-")
        self.patches = [
            mock.patch.object(paths, "CONFIG_DIR", self.dir),
            mock.patch.object(bots, "installed", lambda: self.installed),
            mock.patch.object(bots, "hardware", lambda: self.hw),
            mock.patch.object(bots, "model_facts", lambda tag: {}),
        ]
        for p in self.patches:
            p.start()
        bots.forget()
        downloads._pulls.clear()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        bots.forget()
        shutil.rmtree(self.dir, ignore_errors=True)

    def confirmed(self, tag):
        with self.assertRaises(api_guard.ConfirmationRequired) as ctx:
            downloads.request({"model": tag}, "test", start=False)
        return downloads.request({"model": tag,
                                  "confirm": ctx.exception.challenge},
                                 "test", start=False)

    def test_nothing_starts_without_the_servers_own_confirmation(self):
        for attempt in ({"model": "granite4:350m"},
                        {"model": "granite4:350m", "confirm": True},
                        {"model": "granite4:350m", "confirm": "guess"}):
            with self.assertRaises(api_guard.ConfirmationRequired) as ctx:
                downloads.request(attempt, "test", start=False)
            self.assertIn("0.7 GB", str(ctx.exception))
            self.assertIn("registry", str(ctx.exception))
        self.assertEqual(downloads.state(), [])

    def test_a_confirmation_is_for_one_model_and_one_use(self):
        with self.assertRaises(api_guard.ConfirmationRequired) as ctx:
            downloads.request({"model": "granite4:350m"}, "test", start=False)
        with self.assertRaises(api_guard.ConfirmationRequired):
            downloads.request({"model": "flint:40b",
                               "confirm": ctx.exception.challenge},
                              "test", start=False)

    def test_confirmed_request_starts_a_pull(self):
        pull = self.confirmed("granite4:350m")
        self.assertEqual(pull["model"], "granite4:350m")
        self.assertFalse(pull["done"])
        with self.assertRaises(ValueError):       # not twice at once
            downloads.request({"model": "granite4:350m"}, "test", start=False)

    def test_refused_while_off_grid_even_with_a_confirmation(self):
        with mock.patch.object(egress_guard, "is_sealed", lambda: True):
            with self.assertRaises(PermissionError) as ctx:
                downloads.request({"model": "granite4:350m"}, "test",
                                  start=False)
        self.assertIn("off-grid", str(ctx.exception))
        self.assertEqual(downloads.state(), [])

    def test_sovereign_armed_still_downloads_after_a_confirmation(self):
        # Sovereign: the guard is armed with the allowlist scope, so it is
        # armed but not sealed. Decision (Rob, 2026-11-30): setup and model
        # downloads are not blocked by sovereign. The confirmation still is
        # required.
        with mock.patch.object(egress_guard, "is_armed", lambda: True), \
                mock.patch.object(egress_guard, "is_sealed", lambda: False):
            with self.assertRaises(api_guard.ConfirmationRequired):
                downloads.request({"model": "granite4:350m"}, "test",
                                  start=False)
            pull = self.confirmed("granite4:350m")
        self.assertEqual(pull["model"], "granite4:350m")

    def test_rules_refuse_before_any_confirmation_is_offered(self):
        cases = {"qwen3:0.6b": "CN",                              # origin
                 "hf.co/poolside/Laguna-XS-2.1-GGUF:Q4_K_M": "licence",
                 "gpt-oss:20b": "already downloaded",
                 "gpt-oss:120b": "will not fit",
                 "nope:1b": "not in the catalog"}
        for tag, text in cases.items():
            with self.assertRaises(ValueError) as ctx:
                downloads.request({"model": tag}, "test", start=False)
            self.assertIn(text, str(ctx.exception), tag)

    def test_refused_when_the_disk_is_too_full(self):
        self.hw = dict(HW, disk={"free_gb": 10.0, "path": "/models"})
        with self.assertRaises(ValueError) as ctx:
            downloads.request({"model": "flint:40b"}, "test", start=False)
        self.assertIn("free", str(ctx.exception))

    def test_refused_when_ollama_is_not_answering(self):
        self.installed = None
        with self.assertRaises(ValueError) as ctx:
            downloads.request({"model": "granite4:350m"}, "test", start=False)
        self.assertIn("ai-paladin setup", str(ctx.exception))

    def test_progress_and_success_are_recorded(self):
        self.confirmed("granite4:350m")
        before = metrics.snapshot()["model_pulls"]
        stream = lambda tag: iter([
            {"status": "pulling manifest"},
            {"status": "pulling a", "digest": "a", "total": 700, "completed": 350},
            {"status": "pulling a", "digest": "a", "total": 700, "completed": 700},
            {"status": "success"}])
        downloads.run("granite4:350m", stream=stream)
        pull = downloads.state()[0]
        self.assertTrue(pull["done"] and pull["ok"])
        self.assertEqual(pull["completed"], 700)
        self.assertEqual(metrics.snapshot()["model_pulls"], before + 1)

    def test_failure_is_reported_not_hidden(self):
        self.confirmed("granite4:350m")
        downloads.run("granite4:350m",
                      stream=lambda tag: iter([{"error": "pull model manifest: "
                                                         "file does not exist"}]))
        pull = downloads.state()[0]
        self.assertTrue(pull["done"])
        self.assertFalse(pull["ok"])
        self.assertIn("manifest", pull["error"])


if __name__ == "__main__":
    unittest.main()
