"""
LIVE, end to end, and run on GitHub only: a package arrives through AI work,
and the router says that things just got worse.

This is the one test that reaches the real network. Every other test stands
in for OSV.dev (AGENTS.md, "Tests never reach the real network"); this one
is the exception Rob asked for on 2026-11-30, so that the whole path is
proved against the real database on every push:

    a line in the package log  ->  the router notices within seconds  ->
    it asks OSV.dev about the new version only  ->  the project's worst
    known score rises  ->  the alert is raised (event, notification, state)

It runs only when AI_PALADIN_LIVE_TEST=1, which the "live vulnerability
alert" job in .github/workflows/ci.yml sets and nothing else does. A plain
`python -m unittest discover` skips it. To run it by hand, from ai-paladin/:

    AI_PALADIN_LIVE_TEST=1 python3 -m unittest tests.test_live_alert -v

WHAT IT SENDS to api.osv.dev: the names and versions of two public
packages chosen for their well-known, long-published flaws, and nothing
about the machine it runs on. The scopes that would send this machine's
own package lists are switched off for the run. It uses its own settings
and log folders, and starts and stops its own router.

It asserts what must stay true (an alert that says the score rose, naming
the package that arrived), not exact scores: the database is revised over
time.
"""

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

LIVE = os.environ.get("AI_PALADIN_LIVE_TEST") == "1"

# Already in the project when the router starts: flaws on record, none of
# them rated as high as the arrival's.
BASELINE = ("PyPI", "requests", "2.31.0")
# Arrives while the router is running: a version with a long-published
# flaw rated high.
ARRIVAL = ("npm", "lodash", "4.17.20")

RANK = {"none": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@unittest.skipUnless(LIVE, "live test: runs on GitHub (AI_PALADIN_LIVE_TEST=1)")
class LiveAlertTest(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ai-paladin-live-")
        self.cfg = os.path.join(self.tmp, "config")
        self.logs = os.path.join(self.tmp, "logs")
        os.makedirs(self.cfg)
        os.makedirs(self.logs)
        # Only the package log is looked at. Nothing about this machine's
        # own Python packages or system packages is sent.
        with open(os.path.join(self.cfg, "vulnerability_scan.yaml"), "w") as fh:
            fh.write("scopes:\n  package_log: true\n  project: false\n"
                     "  own_environment: false\n"
                     "system_packages:\n  scan: false\n")
        self.port = free_port()
        self.env = dict(os.environ, AI_PALADIN_CONFIG_DIR=self.cfg,
                        AI_PALADIN_LOG_DIR=self.logs,
                        PALADIN_PORT=str(self.port),
                        AI_PALADIN_WINDOW="off", PYTHONUNBUFFERED="1")
        self.env.pop("AI_PALADIN_LIVE_TEST", None)
        self.router = None
        self.out = open(os.path.join(self.tmp, "router.log"), "w")

    def tearDown(self):
        if self.router and self.router.poll() is None:
            self.router.terminate()
            try:
                self.router.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.router.kill()
        self.out.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- helpers ----------------------------------------------------------
    def log_package(self, eco, name, version, manager):
        """Write a package-log line the way the hook does, in the router's
        own log folder."""
        code = ("from ai_paladin.bus import packages; packages.record("
                "'big-ai', 'hook:Bash', %r, %r, version=%r, command=%r, "
                "task_id='live-test', outcome='allowed', manager=%r)"
                % (eco, name, version, "%s install %s@%s" % (manager, name,
                                                              version), manager))
        subprocess.run([sys.executable, "-c", code], cwd=_ROOT, env=self.env,
                       check=True, timeout=30)

    def get(self, path):
        with urllib.request.urlopen("http://127.0.0.1:%d%s" % (self.port, path),
                                    timeout=20) as r:
            return json.loads(r.read().decode("utf-8"))

    def wait_for(self, what, test, seconds):
        deadline, last = time.time() + seconds, None
        while time.time() < deadline:
            if self.router.poll() is not None:
                self.fail("the router stopped (exit %s)\n%s"
                          % (self.router.returncode, self.router_log()))
            try:
                last = self.get("/api/vulns")
                if test(last):
                    return last
            except (urllib.error.URLError, OSError, ValueError):
                pass
            time.sleep(1)
        self.fail("timed out waiting for %s. Last state: %s\n%s" % (
            what, json.dumps({k: (last or {}).get(k) for k in
                              ("chip", "counts", "stale", "last_error",
                               "query_allowed", "query_why", "last_alert")}),
            self.router_log()))

    def router_log(self):
        self.out.flush()
        with open(self.out.name) as fh:
            return "--- router output ---\n" + fh.read()[-4000:]

    # -- the test ---------------------------------------------------------
    def test_an_arrival_that_makes_things_worse_raises_the_alert(self):
        self.log_package(*BASELINE, manager="pip")
        self.router = subprocess.Popen(
            [sys.executable, "-m", "ai_paladin", "--no-window",
             "--port", str(self.port)],
            cwd=_ROOT, env=self.env, stdout=self.out, stderr=subprocess.STDOUT)

        # 1. The scan at start finds the baseline, and the database answered.
        before = self.wait_for(
            "the first scan", lambda d: d["scanned_at"] and not d["scanning"]
            and not d["reading"] and d["counts"]["unread"] == 0, 120)
        self.assertTrue(before["query_allowed"], before["query_why"])
        self.assertEqual(before["stale"], "", "the database was not reached: "
                         + before["last_error"])
        self.assertFalse(before["blocks_installs"])
        self.assertEqual({f["name"] for f in before["findings"]},
                         {BASELINE[1]}, "the baseline package has known "
                         "flaws on record; if this fails the database "
                         "changed and BASELINE needs another version")
        was_band = before["chip"]["band"]
        self.assertIn(was_band, ("low", "medium"),
                      "BASELINE must be rated below the arrival")
        self.assertIsNone(before["last_alert"])
        seq = self.get("/api/events?since=0")["seq"]

        # 2. A package arrives, as it would through an AI's install command.
        self.log_package(*ARRIVAL, manager="npm")

        # 3. Within seconds, without anyone pressing anything, the alert.
        after = self.wait_for("the alert", lambda d: d["last_alert"], 90)
        alert = after["last_alert"]
        self.assertTrue(alert["rose"], alert)
        self.assertEqual((alert["package"], alert["version"]), ARRIVAL[1:])
        self.assertIn(alert["band"], ("high", "critical"))
        self.assertGreater(RANK[alert["band"]], RANK[was_band])
        self.assertTrue(alert["title"].startswith(
            "Vulnerabilities just got worse: "), alert["title"])
        self.assertIn("was " + alert["was"], alert["title"])
        self.assertNotEqual(alert["was"], alert["now"])
        for part in ("%s %s just arrived" % ARRIVAL[1:],
                     "did not block the install"):
            self.assertIn(part, alert["body"])

        # 4. It is where a person will see it.
        self.assertEqual(after["chip"]["band"], alert["band"])
        self.assertEqual(after["chip"]["state"], "found")
        events = self.get("/api/events?since=%d" % seq)["events"]
        sent = [e for e in events if e.get("kind") == "vuln_alert"]
        self.assertEqual(len(sent), 1, "the chat card and the chip pulse "
                                       "follow this event; it is sent once")
        self.assertEqual(sent[0]["key"], alert["key"])
        notes = self.get("/api/notifications")["notifications"]
        self.assertTrue(any(n["topic"] == "vulns" and n["title"] == alert["title"]
                            for n in notes), [n["title"] for n in notes])

        # 5. Only the new package was asked about, and it is in the list.
        self.assertIn(ARRIVAL[1], {f["name"] for f in after["findings"]})
        record = self.get("/api/vulns/record?key="
                          + urllib.request.quote(alert["key"], safe=""))
        self.assertEqual(record["finding"]["name"], ARRIVAL[1])
        self.assertIn("word for word", record["label"])

        # 6. And it is said once.
        time.sleep(8)
        again = self.get("/api/vulns")["last_alert"]
        self.assertEqual(again["id"], alert["id"])
        events = self.get("/api/events?since=%d" % seq)["events"]
        self.assertEqual(len([e for e in events
                              if e.get("kind") == "vuln_alert"]), 1)


if __name__ == "__main__":
    unittest.main()
