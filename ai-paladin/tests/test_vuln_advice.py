"""
Explore solutions and Suggest hardening (v0.5.0), and the dashboard's
Vulnerabilities panel.

Run from ai-paladin/:  python3 -m unittest tests.test_vuln_advice -v

The on-prem model is stood in for; nothing reaches Ollama or the network.
"""

import os
import re
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("AI_PALADIN_LOG_DIR",
                      tempfile.mkdtemp(prefix="ai-paladin-test-"))
os.environ.setdefault("AI_PALADIN_CONFIG_DIR",
                      tempfile.mkdtemp(prefix="ai-paladin-cfg-"))

from ai_paladin import paths                                  # noqa: E402
from ai_paladin.security import egress_guard                  # noqa: E402
from ai_paladin.server import advice, syspkgs, vulns          # noqa: E402
from test_system_packages import DPKG, ECO, sysrecord         # noqa: E402
from test_vulns import CRIT, HIGH, _Base                      # noqa: E402


class AdviceTests(_Base):

    def setUp(self):
        super().setUp()
        self.proj = os.path.realpath(tempfile.mkdtemp(prefix="ai-paladin-proj-"))
        with open(os.path.join(self.proj, "requirements.txt"), "w") as fh:
            fh.write("requests==2.31.0\nflask==3.0.0\n")
        with open(os.path.join(self.proj, "poetry.lock"), "w") as fh:
            fh.write('[[package]]\nname = "requests"\nversion = "2.31.0"\n')
        p = mock.patch.object(vulns, "PROJECT_ROOT", lambda: self.proj)
        p.start()
        self.patches.append(p)
        self.know("requests", "2.31.0", "GHSA-crit", CRIT, fixed="2.32.0",
                  aliases=["CVE-2099-0001"],
                  summary="Requests leaks a header on redirect.")
        self.know("flask", "3.0.0", "GHSA-nofix", HIGH)
        self.log("logged-only", "1.0.0")
        self.know("logged-only", "1.0.0", "GHSA-log", HIGH, fixed="1.0.1")
        self.system = ({"name": "Ubuntu 24.04.1 LTS", "ecosystem": ECO,
                        "family": "dpkg", "supported": True, "why": ""},
                       syspkgs._dpkg(DPKG))
        self.fake.known[(ECO, "openssl", "3.0.13-0ubuntu3.1")] = ["UBUNTU-CVE-1"]
        self.fake.records["UBUNTU-CVE-1"] = sysrecord(
            "UBUNTU-CVE-1", "openssl", vector=HIGH, fixed="3.0.13-0ubuntu3.5")
        self.fake.known[(ECO, "linux-signed", "6.8.0-50.51")] = ["UBUNTU-CVE-2"]
        self.fake.records["UBUNTU-CVE-2"] = sysrecord(
            "UBUNTU-CVE-2", "linux-signed", vector=HIGH,
            fixed="6.8.0-51.52~esm1")
        self.fake.known[(ECO, "foo", "1.2-3")] = ["UBUNTU-CVE-3"]
        self.fake.records["UBUNTU-CVE-3"] = sysrecord("UBUNTU-CVE-3", "foo",
                                                      vector=CRIT)
        st = vulns.set_settings({"system_packages": {"fixable_only": False}}, "t")
        self.state = vulns.scan("manual")
        self.by = {f["name"]: f for f in
                   self.state["findings"] + self.state["system"]["findings"]}

    def test_the_record_is_shown_word_for_word_before_any_model(self):
        view = advice.record_view(self.by["requests"]["key"])
        self.assertEqual(view["record"]["summary"],
                         "Requests leaks a header on redirect.")
        self.assertEqual(view["record"]["details"], "Details of GHSA-crit.")
        self.assertEqual(view["record"]["affected"], ["introduced 0, fixed 2.32.0"])
        self.assertEqual(view["record"]["fixed_versions"], ["2.32.0"])
        self.assertIn("word for word", view["label"])
        self.assertIn("can be wrong", view["model_label"])
        self.assertEqual(view["severity"]["text"], "9.8 critical")
        self.assertTrue(view["can_edit"])
        with self.assertRaises(ValueError):
            advice.record_view("no|such|key|x")

    def test_the_explain_prompt_carries_only_the_records_facts(self):
        prompt = advice.explain_prompt(self.by["requests"]["key"])
        for part in ("GHSA-crit", "CVE-2099-0001", "requests", "2.31.0",
                     "2.32.0", "Requests leaks a header", "do not guess",
                     "Do not propose file edits"):
            self.assertIn(part, prompt)

    def test_a_fix_in_a_project_manifest_asks_for_a_reviewed_edit(self):
        plan = advice.harden_prompt(self.by["requests"]["key"])
        # the file a person edits, not the generated lockfile
        self.assertEqual(plan["manifest"], "requirements.txt")
        self.assertTrue(plan["edits"])
        self.assertIn("from 2.31.0 to 2.32.0", plan["prompt"])
        self.assertIn("one edit block", plan["prompt"])
        self.assertIn("cannot install", plan["prompt"])

    def test_no_fixed_version_means_text_and_no_edit(self):
        plan = advice.harden_prompt(self.by["flask"]["key"])
        self.assertFalse(plan["edits"])
        self.assertIn("names no fixed version", plan["prompt"])
        self.assertIn("Do not write an edit block", plan["prompt"])

    def test_a_package_outside_the_project_gets_text_only(self):
        plan = advice.harden_prompt(self.by["logged-only"]["key"])
        self.assertEqual((plan["manifest"], plan["edits"]), (None, False))
        self.assertIn("describe the change as text", plan["prompt"])

    def test_a_system_package_gets_a_command_for_an_administrator(self):
        out = advice.system_command(self.by["openssl"]["key"])
        self.assertEqual(out["command"],
                         "sudo apt-get update && sudo apt-get install "
                         "--only-upgrade libssl3t64 openssl")
        self.assertTrue(any("does not run this command" in n
                            for n in out["notes"]))
        self.assertTrue(any("keep the old version until they restart" in n
                            for n in out["notes"]))
        with self.assertRaises(ValueError):
            advice.harden_prompt(self.by["openssl"]["key"])
        with self.assertRaises(ValueError):
            advice.system_command(self.by["requests"]["key"])

    def test_reboot_and_subscription_notes(self):
        notes = " ".join(advice.system_command(
            self.by["linux-signed"]["key"])["notes"])
        self.assertIn("until the machine restarts", notes)
        self.assertIn("Ubuntu Pro (ESM)", notes)

    def test_no_fix_published_means_no_command(self):
        out = advice.system_command(self.by["foo"]["key"])
        self.assertEqual(out["command"], "")
        self.assertIn("nothing to upgrade to yet", out["notes"][0])

    def test_package_names_that_are_not_plain_never_reach_a_command(self):
        f = dict(self.by["openssl"], where=["ok-name", "bad; rm -rf ~",
                                            "$(reboot)", "also`bad`"])
        with mock.patch.object(advice, "find", lambda key: (f, {})):
            out = advice.system_command("k")
        self.assertTrue(out["command"].endswith("--only-upgrade ok-name"))
        for other in ("Alpine:v3.19", "Rocky Linux:9"):
            g = dict(f, ecosystem=other)
            with mock.patch.object(advice, "find", lambda key, g=g: (g, {})):
                cmd = advice.system_command("k")["command"]
            self.assertIn("ok-name", cmd)
            self.assertNotIn("rm -rf", cmd)

    def test_the_module_runs_nothing_and_writes_nothing(self):
        with open(advice.__file__, encoding="utf-8") as fh:
            code = fh.read().split('"""', 2)[2]
        for word in ("subprocess", "os.system", "Popen", 'open(', "urlopen"):
            self.assertNotIn(word, code)


class AdviceRunsOnPremTests(AdviceTests):
    """The router's side: the advice task runs on the on-prem worker, sealed
    to loopback, with internet off, and never reaches BIG-AI."""

    def setUp(self):
        super().setUp()
        from ai_paladin.server import app
        self.app = app
        self.runs = []
        self.done = threading.Event()
        model = {"id": "m:1b", "name": "M"}
        more = [mock.patch.object(app, "selected_model", lambda: model),
                mock.patch.object(app.bots, "check", lambda bot, m: (True, "")),
                mock.patch.object(app.bots, "options", lambda bot, m: {}),
                mock.patch.object(app.bus, "notify", lambda *a, **k: None)]
        for p in more:
            p.start()
        self.patches += more

    def run_stub(self, prompt, cfg, task_id, **kw):
        self.runs.append(dict(kw, prompt=prompt, task_id=task_id,
                              sealed=egress_guard.is_sealed()))
        self.done.set()

    def test_project_hardening_stages_the_manifest_and_allows_an_edit(self):
        out = self.app.harden(self.by["requests"]["key"], "tester",
                              run=self.run_stub)
        self.assertTrue(self.done.wait(5))
        self.assertEqual((out["kind"], out["edits"], out["manifest"]),
                         ("project", True, "requirements.txt"))
        run = self.runs[0]
        self.assertEqual(run["task_id"], out["task_id"])
        self.assertEqual(run["staged_files"], ["requirements.txt"])
        self.assertEqual(run["corpus_id"], "workspace")
        self.assertEqual(run["edits_root"], self.proj)
        self.assertEqual(run["internet"], "off")
        self.assertTrue(run["sealed"])              # no external network

    def test_text_only_advice_gets_no_edit_root(self):
        self.app.harden(self.by["flask"]["key"], "tester", run=self.run_stub)
        self.assertTrue(self.done.wait(5))
        self.assertIsNone(self.runs[0]["edits_root"])

    def test_a_system_finding_runs_no_model(self):
        out = self.app.harden(self.by["openssl"]["key"], "tester",
                              run=self.run_stub)
        self.assertEqual(out["kind"], "system")
        self.assertIn("--only-upgrade", out["command"])
        time.sleep(0.05)
        self.assertEqual(self.runs, [])

    def test_explain_runs_on_prem_with_no_files_and_no_edits(self):
        task = self.app.advise(advice.explain_prompt(self.by["requests"]["key"]),
                               run=self.run_stub)
        self.assertTrue(self.done.wait(5))
        run = self.runs[0]
        self.assertTrue(task.startswith("advice-"))
        self.assertEqual((run["staged_files"], run["edits_root"],
                          run["internet"], run["sealed"]),
                         ([], None, "off", True))

    def test_no_usable_model_is_said_and_nothing_runs(self):
        with mock.patch.object(self.app.bots, "check",
                               lambda bot, m: (False, "origin rule")):
            with self.assertRaises(ValueError) as ctx:
                self.app.harden(self.by["requests"]["key"], "tester",
                                run=self.run_stub)
        self.assertIn("no model it may run", str(ctx.exception))
        self.assertEqual(self.runs, [])

    def test_bigai_is_never_called(self):
        with mock.patch.object(self.app.bigai, "run",
                               side_effect=AssertionError("BIG-AI was called")):
            self.app.harden(self.by["requests"]["key"], "tester",
                            run=self.run_stub)
            self.assertTrue(self.done.wait(5))


class DashboardTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        with open(paths.shipped("ui", "demo", "index.html"), encoding="utf-8") as fh:
            cls.html = fh.read()

    def test_the_chip_the_panel_and_the_dialog_are_there(self):
        for part in ('id="cveChip"', 'id="vulBtn"', 'id="vulns"', 'id="vdlg"',
                     'id="vScan"', 'id="vExplore"', 'id="vulnSwitches"',
                     "Project and AI-installed", ">System<", "Package log"):
            self.assertIn(part, self.html)

    def test_the_panel_is_keyboard_operable_and_remembered(self):
        self.assertIn('id="vulBtn" aria-expanded="false" aria-controls="vulns"',
                      self.html)
        self.assertIn('menuGet("vulns", false)', self.html)
        self.assertIn('role="switch"', self.html)

    def test_it_says_that_nothing_is_blocked_and_what_is_sent(self):
        text = " ".join(self.html.split())
        self.assertIn("does not stop a vulnerable install", text)
        self.assertIn("Off-grid sends nothing", text)
        self.assertIn("not that a package is safe", text)
        self.assertIn("This is not a clean result", text)

    def test_every_band_colour_comes_with_its_word(self):
        # the pill and the chip print the band's name beside the colour
        self.assertRegex(self.html, r"f\.score\.toFixed\(1\) \+ \" \" \+ f\.band")
        self.assertIn('${esc(c.label)}', self.html)
        for band in ("critical", "high", "medium", "low"):
            self.assertIn("--b-%s:" % band, self.html)

    def test_no_install_guard_controls_in_v050(self):
        for part in ("max_allowed", "install_guard", "log-only", "Blocking"):
            self.assertNotIn(part, self.html)

    def test_links_open_safely_and_only_to_the_record(self):
        for m in re.finditer(r'target="_blank"[^>]*', self.html):
            self.assertIn('rel="noopener noreferrer"', m.group(0))

    def test_outside_text_cannot_leave_an_attribute(self):
        # package names come from an agent's command, links from a public
        # database; both are written into attributes
        self.assertIn("""replace(/[&<>"']/g""", self.html)
        self.assertIn("'\"':'&quot;'", self.html)

    def test_the_top_bar_has_the_project_summary_only(self):
        # Rob, 2026-11-30: the system summary shows when the panel is open
        self.assertIn('$("#cveChip").innerHTML = chipPart(v.chip);', self.html)
        self.assertIn('id="vSum"', self.html)
        panel = self.html.split('<section class="vulns"', 1)[1].split("</section>", 1)[0]
        self.assertIn('id="vSum"', panel)
        self.assertIn("chipPart(v.system.chip)", self.html)

    def test_a_just_got_worse_alert_reaches_the_chat_and_the_chip(self):
        self.assertIn('e.kind === "vuln_alert"', self.html)
        self.assertIn("function onVulnAlert", self.html)
        self.assertIn('chip.classList.add("pulse")', self.html)
        # the pulse is switched off for anyone who asks for less motion
        self.assertRegex(" ".join(self.html.split()),
                         r"prefers-reduced-motion: reduce\)\{ \.vchip\.pulse\{animation:none\}")

    def test_the_side_bar_shows_the_chip_only(self):
        self.assertIn('if(EMBED){ $("#vulBtn").style.display = "none"; }',
                      self.html)

    def test_a_vulnerable_dependency_in_an_edit_is_warned_about(self):
        self.assertIn("function depWarning", self.html)
        self.assertIn("v0.5.0 does not block it", self.html)


if __name__ == "__main__":
    unittest.main()
