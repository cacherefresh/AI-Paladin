"""
Per-bot settings and the model-origin ("American only") rule.

Run from ai-paladin/:  python3 -m unittest tests.test_bots_origin -v

No network: Ollama's model list, the hardware and the model facts are stood
in for. Settings are written to a temporary folder.
"""

import json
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

import yaml                                                  # noqa: E402

from ai_paladin import paths                                 # noqa: E402
from ai_paladin.nodes import bots, ollama_worker             # noqa: E402
from ai_paladin.router import origin                         # noqa: E402
from ai_paladin.server import api_guard, app                 # noqa: E402

HW = {"cpu": {"usable_threads": 16}, "ram": {"total_gb": 64.0},
      "usable_vram_gb": 0.0, "gpus": [],
      "ollama": {"mode": "user", "answering": True}}
V03 = ["all-minilm:latest", "qwen3:0.6b", "gpt-oss:20b",
       "devstral-small-2:latest"]


class Base(unittest.TestCase):
    installed = V03

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ai-paladin-cfg-")
        self.patches = [
            mock.patch.object(paths, "CONFIG_DIR", self.dir),
            mock.patch.object(bots, "installed", lambda: self.installed),
            mock.patch.object(bots, "hardware", lambda: HW),
            mock.patch.object(bots, "model_facts", lambda tag: {"layers": 24}),
        ]
        for p in self.patches:
            p.start()
        bots.forget()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        bots.forget()
        shutil.rmtree(self.dir, ignore_errors=True)

    def write(self, name, data):
        with open(os.path.join(self.dir, name), "w", encoding="utf-8") as fh:
            yaml.safe_dump(data, fh)
        bots.forget()

    def saved(self):
        with open(bots.settings_path(), encoding="utf-8") as fh:
            return yaml.safe_load(fh)


class OriginRuleTests(unittest.TestCase):

    def test_shipped_policy_restricts_to_us(self):
        active = origin.rule(bots.policy())
        self.assertTrue(active["restrict"])
        self.assertEqual(active["allow"], ["US"])
        self.assertFalse(active["weakened"])

    def test_a_policy_that_does_not_mention_it_still_restricts(self):
        for policy in ({}, {"model_origin": None}, {"model_origin": "off"},
                       {"model_origin": {"allow": []}}):
            active = origin.rule(policy)
            self.assertTrue(active["restrict"], policy)
            self.assertEqual(active["allow"], ["US"])

    def test_dashboard_can_switch_it_off_and_that_is_weakened(self):
        active = origin.rule({}, {"restrict": False})
        self.assertFalse(active["restrict"])
        self.assertTrue(active["weakened"])
        self.assertEqual(active["source"], "dashboard")

    def test_lock_ignores_the_dashboard(self):
        active = origin.rule({"model_origin": {"restrict": True, "lock": True}},
                             {"restrict": False})
        self.assertTrue(active["restrict"])
        self.assertFalse(active["weakened"])

    def test_allowed_is_an_exact_match_on_the_recorded_origin(self):
        active = origin.rule({})
        ok = lambda o: origin.allowed({"origin": o}, active)[0]
        self.assertTrue(ok("US"))
        for other in ("CN", "FR", "US / FR", "us", "", None):
            self.assertFalse(ok(other), other)
        self.assertFalse(origin.allowed({}, active)[0])
        self.assertFalse(origin.allowed(None, active)[0])

    def test_rule_off_allows_anything(self):
        self.assertTrue(origin.allowed({"origin": "CN"},
                                       origin.rule({}, {"restrict": False}))[0])

    def test_the_description_states_the_limit(self):
        self.assertIn("label", origin.describe(origin.rule({})))


class EffectiveModelTests(Base):

    def test_v03_machine_with_the_rule_on(self):
        """qwen3 is not a US model: the clerk is stopped, not quietly kept."""
        self.assertEqual(bots.effective("sentry")["model"], "all-minilm:latest")
        self.assertEqual(bots.effective("engineer")["model"], "gpt-oss:20b")
        clerk = bots.effective("clerk")
        self.assertIsNone(clerk["model"])
        self.assertIn("CN", clerk["stopped"])

    def test_clerk_takes_the_first_installed_us_model(self):
        self.installed = V03 + ["granite4:350m"]
        clerk = bots.effective("clerk")
        self.assertEqual(clerk["model"], "granite4:350m")
        self.assertEqual(clerk["why_not"][0]["model"], "qwen3:0.6b")

    def test_rule_off_brings_the_roster_model_back(self):
        self.write("local_models.yaml", {"model_origin": {"restrict": False}})
        self.assertEqual(bots.effective("clerk")["model"], "qwen3:0.6b")

    def test_a_saved_non_us_choice_is_refused_not_honoured(self):
        self.write("local_models.yaml",
                   {"bots": {"engineer": {"model": "devstral-small-2:latest"}}})
        eng = bots.effective("engineer")
        self.assertEqual(eng["model"], "gpt-oss:20b")
        self.assertIn("FR", eng["why_not"][0]["why"])

    def test_engineer_with_no_us_model_is_stopped(self):
        self.installed = ["devstral-small-2:latest"]
        eng = bots.effective("engineer")
        self.assertIsNone(eng["model"])
        self.assertTrue(eng["stopped"])
        self.assertEqual(app.selected_model()["id"], "")

    def test_v03_settings_file_is_still_read(self):
        self.installed = V03 + ["gemma4:26b"]
        self.write("local_models.yaml", {"onprem": {"model": "gemma4:26b"}})
        self.assertEqual(bots.effective("engineer")["model"], "gemma4:26b")

    def test_ollama_down_does_not_unblock_a_refused_model(self):
        self.installed = None
        clerk = bots.effective("clerk")
        self.assertNotEqual(clerk["model"], "qwen3:0.6b")
        self.assertIn("CN", clerk["why_not"][0]["why"])


class SetBotTests(Base):
    installed = V03 + ["granite4:350m", "granite4:micro", "granite-embedding:30m"]

    def refused(self, bot, changes, text):
        with self.assertRaises(ValueError) as ctx:
            bots.set_bot(bot, changes)
        self.assertIn(text, str(ctx.exception))

    def test_refusals(self):
        self.refused("clerk", {"model": "qwen3:0.6b"}, "CN")
        self.refused("engineer", {"model": "devstral-small-2:latest"}, "FR")
        self.refused("engineer", {"model": "flint:40b"}, "not downloaded")
        self.refused("clerk", {"model": "gpt-oss:20b"}, "does not list")
        self.refused("engineer", {"model": "nope:1b"}, "not in the catalog")
        self.refused("engineer", {"cores": 99}, "between")
        self.refused("engineer", {"gpu_pct": 101}, "between")
        self.refused("engineer", {"colour": "red"}, "unknown setting")
        self.refused("consultant", {"cores": 2}, "unknown bot")
        self.assertFalse(os.path.exists(bots.settings_path()))

    def test_licence_rule_still_applies(self):
        self.installed = self.installed + [
            "hf.co/poolside/Laguna-XS-2.1-GGUF:Q4_K_M"]
        self.refused("engineer",
                     {"model": "hf.co/poolside/Laguna-XS-2.1-GGUF:Q4_K_M"},
                     "licence")

    def test_sentry_needs_a_measured_threshold(self):
        self.refused("sentry", {"model": "granite-embedding:30m"}, "threshold")

    def test_sliders_become_ollama_options(self):
        bots.set_bot("engineer", {"cores": 8, "gpu_pct": 50, "ctx": 8192})
        self.assertEqual(bots.effective("engineer")["options"],
                         {"num_thread": 8, "num_gpu": 12, "num_ctx": 8192})
        self.assertEqual(self.saved()["bots"]["engineer"]["cores"], 8)

    def test_gpu_switch_off_forces_cpu_for_every_bot(self):
        bots.set_gpu(False)
        for bot in bots.BOTS:
            self.assertEqual(bots.effective(bot)["options"].get("num_gpu"), 0)

    def test_ram_budget_refuses_and_shortens_context(self):
        self.refused("engineer", {"ram_gb": 8}, "RAM budget")
        bots.set_bot("engineer", {"ram_gb": 15.3, "ctx": 16384})
        opts = bots.effective("engineer")["options"]
        self.assertLess(opts["num_ctx"], 16384)
        self.assertGreaterEqual(opts["num_ctx"], 2048)

    def test_bots_sharing_a_model_share_load_options(self):
        bots.set_bot("clerk", {"model": "granite4:micro", "cores": 4})
        bots.set_bot("engineer", {"model": "granite4:micro"})
        self.assertEqual(bots.sharing(), {"clerk": ["engineer"],
                                          "engineer": ["clerk"]})
        # the engineer adopted the clerk's cores on joining
        self.assertEqual(bots.effective("engineer")["options"]["num_thread"], 4)
        bots.set_bot("engineer", {"cores": 6, "ctx": 4096})
        self.assertEqual(bots.effective("clerk")["options"],
                         {"num_thread": 6, "num_ctx": 4096})
        # a RAM budget stays each bot's own
        bots.set_bot("clerk", {"ram_gb": 6})
        self.assertIsNone(bots.settings()["bots"]["engineer"].get("ram_gb"))

    def test_clearing_a_model_returns_to_the_default(self):
        bots.set_bot("clerk", {"model": "granite4:350m"})
        bots.set_bot("clerk", {"model": None})
        self.assertEqual(bots.effective("clerk")["model"], "granite4:micro")


class CustomModelTests(Base):
    GOOD = {"id": "mycoder:70b", "name": "My Coder", "vendor": "Acme",
            "origin": "US", "license": "Apache-2.0", "roles": ["engineer"],
            "weights_gb": 40}

    def test_added_model_joins_the_catalog(self):
        bots.add_custom(dict(self.GOOD))
        m = bots.entry("mycoder:70b")
        self.assertTrue(m["custom"])
        self.assertTrue(m["license_ok"] and m["origin_ok"])
        self.installed = V03 + ["mycoder:70b"]
        bots.set_bot("engineer", {"model": "mycoder:70b"})
        self.assertEqual(bots.effective("engineer")["model"], "mycoder:70b")
        self.assertTrue(bots.remove_custom("mycoder:70b"))
        self.assertIsNone(bots.entry("mycoder:70b"))

    def test_rules_apply_to_custom_models_too(self):
        bots.add_custom(dict(self.GOOD, id="other:1b", origin="DE"))
        bots.add_custom(dict(self.GOOD, id="odd:1b", license="Proprietary"))
        self.assertFalse(bots.entry("other:1b")["origin_ok"])
        self.assertFalse(bots.entry("odd:1b")["license_ok"])

    def test_bad_entries_are_refused(self):
        bad = [dict(self.GOOD, id="gpt-oss:20b"),            # shadows shipped
               dict(self.GOOD, id="a b"), dict(self.GOOD, id="x;rm -rf"),
               dict(self.GOOD, roles=["boss"]), dict(self.GOOD, weights_gb=0),
               {k: v for k, v in self.GOOD.items() if k != "origin"}]
        for item in bad:
            with self.assertRaises(ValueError, msg=item):
                bots.add_custom(item)
        self.assertFalse(os.path.exists(bots.custom_path()))

    def test_a_broken_file_is_skipped_with_a_note_not_a_crash(self):
        self.write("custom_models.yaml", {"models": [{"id": "x"}, self.GOOD]})
        cat = bots.catalog()
        self.assertTrue(bots.entry("mycoder:70b"))
        self.assertTrue(any("skipped" in n for n in cat["notes"]))


class ServerTests(Base):
    installed = V03 + ["granite4:350m"]

    def test_switching_the_rule_off_needs_a_server_issued_confirmation(self):
        with self.assertRaises(api_guard.ConfirmationRequired) as ctx:
            app.set_bots({"origin_restrict": False, "confirm": True}, "test")
        self.assertTrue(bots.origin_rule()["restrict"])
        out = app.set_bots({"origin_restrict": False,
                            "confirm": ctx.exception.challenge}, "test")
        self.assertFalse(out["origin"]["restrict"])
        self.assertTrue(out["origin"]["weakened"])
        # switching it back on needs no confirmation
        out = app.set_bots({"origin_restrict": True}, "test")
        self.assertTrue(out["origin"]["restrict"])
        self.assertNotIn("model_origin", self.saved() or {})

    def test_locked_rule_cannot_be_switched_off(self):
        locked = {"model_origin": {"restrict": True, "allow": ["US"],
                                   "lock": True}}
        with mock.patch.object(bots, "policy", lambda: locked):
            with self.assertRaises(PermissionError):
                app.set_bots({"origin_restrict": False}, "test")

    def test_state_lists_bots_models_and_the_rule(self):
        st = app.bots_state()
        self.assertEqual([b["id"] for b in st["bots"]],
                         ["sentry", "clerk", "engineer"])
        qwen = [m for m in st["models"] if m["id"] == "qwen3:0.6b"][0]
        self.assertIn("CN", qwen["blocked"])
        self.assertFalse(qwen["downloadable"])
        flint = [m for m in st["models"] if m["id"] == "flint:40b"][0]
        self.assertTrue(flint["downloadable"])
        self.assertEqual(st["best_coding"]["model"], "flint:40b")
        json.dumps(st)                           # the API can send it

    def test_onprem_api_refuses_a_non_us_model(self):
        with self.assertRaises(ValueError) as ctx:
            app.set_onprem({"model": "devstral-small-2:latest"}, "test")
        self.assertIn("FR", str(ctx.exception))

    def test_worker_refuses_a_non_us_model_before_any_request(self):
        model = {"id": "qwen3:0.6b", "name": "Qwen3", "origin": "CN"}
        with mock.patch("urllib.request.urlopen",
                        side_effect=AssertionError("no request may be made")):
            out = ollama_worker.run("hello", app.CFG, "t-origin", model=model)
        self.assertIn("CN", out["error"])

    def test_execute_rechecks_the_rule_at_run_time(self):
        decision = {"task_id": "t-run", "target": "onprem", "mode": "slow",
                    "reason": "", "onprem_model": "devstral-small-2:latest",
                    "staged": {"files": [{"path": "x.py"}]}}
        with mock.patch.object(ollama_worker, "run",
                               side_effect=AssertionError("must not run")):
            app.execute(decision, "hello", "alpha-ip")


if __name__ == "__main__":
    unittest.main()
