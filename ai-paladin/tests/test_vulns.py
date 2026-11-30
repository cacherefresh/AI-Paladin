"""
The vulnerability scan (v0.5.0): severity, the OSV.dev client, the posture
rule in one function, scopes, the store, findings, the chip, accepting a
finding, the hook's log-only check, and the API.

Run from ai-paladin/:  python3 -m unittest tests.test_vulns -v

OSV.dev is stood in for by FakeOsv. No test reaches the network: a test
that would build a real client fails (see _Base.setUp).
"""

import http.client
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
os.environ.setdefault("AI_PALADIN_LOG_DIR",
                      tempfile.mkdtemp(prefix="ai-paladin-test-"))
os.environ.setdefault("AI_PALADIN_CONFIG_DIR",
                      tempfile.mkdtemp(prefix="ai-paladin-cfg-"))

from ai_paladin import hook                                   # noqa: E402
from ai_paladin.bus import packages                           # noqa: E402
from ai_paladin.security import egress_guard                  # noqa: E402
from ai_paladin.server import api_guard, cvss, osv, vulns     # noqa: E402

CRIT = "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"          # 9.8
HIGH = "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:N/A:N"          # 7.5
MED = "CVSS:3.1/AV:N/AC:L/PR:N/UI:R/S:C/C:L/I:L/A:N"           # 6.1
LOW = "CVSS:3.1/AV:L/AC:H/PR:L/UI:N/S:U/C:L/I:N/A:N"           # 2.5


def record(vid, name, eco="PyPI", vector=None, fixed=None, rating=None,
           aliases=(), summary="A flaw."):
    rec = {"id": vid, "aliases": list(aliases), "summary": summary,
           "details": "Details of %s." % vid,
           "affected": [{"package": {"ecosystem": eco, "name": name},
                         "ranges": [{"type": "ECOSYSTEM", "events":
                                     [{"introduced": "0"}]
                                     + ([{"fixed": fixed}] if fixed else [])}]}],
           "references": [{"type": "ADVISORY",
                           "url": "https://example.com/advisory/" + vid}]}
    if vector:
        rec["severity"] = [{"type": "CVSS_V3", "score": vector}]
    if rating:
        rec["database_specific"] = {"severity": rating}
    return rec


class FakeOsv:
    """Stands in for OSV.dev. `known` maps (ecosystem, name, version) to
    record ids; `records` maps id to a record."""

    def __init__(self, known=None, records=None, fail=False):
        self.known, self.records, self.fail = known or {}, records or {}, fail
        self.timeout = 20
        self.sent = {"requests": 0, "queries": 0, "bytes": 0}
        self.asked, self.read = [], []

    def query_batch(self, pkgs):
        if self.fail:
            raise osv.OsvError("OSV.dev could not be asked: stand-in failure")
        self.sent["requests"] += 1
        self.sent["queries"] += len(pkgs)
        self.sent["bytes"] += 40 * len(pkgs)
        self.asked += [(p["ecosystem"], p["name"], p["version"]) for p in pkgs]
        return [list(self.known.get((p["ecosystem"], p["name"], p["version"]),
                                    [])) for p in pkgs]

    def record(self, vid):
        self.read.append(vid)
        if vid not in self.records:
            raise osv.OsvError("no such record")
        return self.records[vid]


POLICY = {
    "posture_schema": 2,
    "modes": [{"id": "off-grid", "seal_egress": True},
              {"id": "sovereign", "block_bigai": True},
              {"id": "slow"}, {"id": "fast"}, {"id": "superfast"}],
    "defaults": {"mode": "slow"},
    "internet_access": {"allow_domains": []},
}


class _Base(unittest.TestCase):

    def setUp(self):
        self.dir = os.path.realpath(tempfile.mkdtemp(prefix="ai-paladin-vuln-"))
        self.policy = json.loads(json.dumps(POLICY))
        self.posture = "slow"
        self.fake = FakeOsv()
        self.env = []                       # own-environment stand-in
        self.system = ({"name": "Test OS", "ecosystem": "", "family": "",
                        "supported": False,
                        "why": "the test machine has no distribution"}, [])
        self.notes = []

        def no_real_client():
            raise AssertionError("a real OSV client was about to be built")

        def notify(topic, title, body="", severity="info", **extra):
            self.notes.append((topic, title, body, severity))
        self.patches = [
            mock.patch.object(vulns, "STORE", os.path.join(self.dir, "vulns.json")),
            mock.patch.object(vulns, "HOOK_ENDPOINT",
                              os.path.join(self.dir, "hook-endpoint.json")),
            mock.patch.object(vulns, "settings_path",
                              lambda: os.path.join(self.dir, "vulnerability_scan.yaml")),
            mock.patch.object(packages, "SINK",
                              os.path.join(self.dir, "packages.jsonl")),
            mock.patch.object(packages, "PENDING",
                              os.path.join(self.dir, "packages-pending.json")),
            mock.patch.object(packages, "HOOK_ENDPOINT",
                              os.path.join(self.dir, "hook-endpoint.json")),
            mock.patch.object(vulns, "POLICY", lambda: self.policy),
            mock.patch.object(vulns, "POSTURE", lambda: self.posture),
            mock.patch.object(vulns, "PROJECT_ROOT", lambda: None),
            mock.patch.object(vulns, "KEYWORD_GROUPS", lambda: [
                {"group": "g", "label": "G", "severity": "high",
                 "terms": ["Project Falcon"]}]),
            mock.patch.object(vulns, "OLLAMA_VERSION", lambda: None),
            mock.patch.object(vulns, "_own_environment", lambda: list(self.env)),
            mock.patch.object(vulns, "CLIENT", lambda: self.fake),
            # records are read when a test asks, not on a stray thread
            mock.patch.object(vulns, "BACKGROUND_FILL", False),
            mock.patch.object(vulns, "READ_RETRY_WAIT_S", 0),
            # no real package manager is read: a test sets self.system
            mock.patch.object(vulns, "SYSTEM", lambda: self.system),
            mock.patch.object(osv, "Client", no_real_client),
            mock.patch.object(vulns.bus, "notify", notify),
            mock.patch.object(egress_guard, "status",
                              lambda: {"armed": False, "scope": None,
                                       "allow": [], "narrow": None}),
        ]
        for p in self.patches:
            p.start()
        vulns._state.update(scanning=False, last_error="", reading=None,
                            own_skipped=0, quick_pending=False,
                            last_alert=None)
        vulns._project_seen.clear()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def log(self, name, version, eco="PyPI", outcome="allowed", **extra):
        return packages.record("big-ai", "hook:Bash", eco, name,
                               version=version, outcome=outcome, **extra)

    def know(self, name, version, vid, vector=None, eco="PyPI", **kw):
        self.fake.known.setdefault((eco, name, version), []).append(vid)
        self.fake.records[vid] = record(vid, name, eco, vector, **kw)


# ---------------------------------------------------------------------------
# Severity
# ---------------------------------------------------------------------------

class CvssTests(unittest.TestCase):

    def test_base_scores_match_the_specification(self):
        cases = {CRIT: 9.8, HIGH: 7.5, MED: 6.1, LOW: 2.5,
                 "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H": 10.0,
                 "CVSS:3.1/AV:N/AC:H/PR:N/UI:N/S:U/C:H/I:N/A:N": 5.9,
                 "CVSS:3.0/AV:N/AC:L/PR:L/UI:N/S:U/C:H/I:H/A:H": 8.8,
                 "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:N": 0.0}
        for vector, want in cases.items():
            with self.subTest(vector=vector):
                self.assertEqual(cvss.v3_base_score(vector), want)

    def test_bands(self):
        for score, band in ((0.0, "none"), (0.1, "low"), (3.9, "low"),
                            (4.0, "medium"), (6.9, "medium"), (7.0, "high"),
                            (8.9, "high"), (9.0, "critical"), (10.0, "critical")):
            self.assertEqual(cvss.band_of(score), band, score)

    def test_a_vector_it_cannot_score_is_not_guessed(self):
        for vector in ("CVSS:4.0/AV:N/AC:L/AT:N/PR:N/UI:N/VC:H/VI:H/VA:H/SC:N/SI:N/SA:N",
                       "AV:N/AC:L/Au:N/C:P/I:P/A:P", "CVSS:3.1/AV:N", "", None):
            self.assertIsNone(cvss.v3_base_score(vector))
        sev = cvss.rate(["CVSS:4.0/AV:N/AC:L/AT:N/PR:N/UI:N/VC:H/VI:H/VA:H/SC:N/SI:N/SA:N"])
        self.assertEqual((sev["score"], sev["band"]), (None, "unscored"))
        self.assertIn("not calculated", sev["source"])

    def test_a_stated_rating_gives_a_band_and_no_number(self):
        sev = cvss.rate([], [("MODERATE", "advisory rating")])
        self.assertEqual((sev["score"], sev["band"], sev["source"]),
                         (None, "medium", "advisory rating"))
        self.assertEqual(cvss.rate([], [("nonsense", "x")])["band"], "unscored")

    def test_the_highest_scorable_vector_wins(self):
        sev = cvss.rate([LOW, CRIT, "CVSS:4.0/x"], [("LOW", "advisory rating")])
        self.assertEqual((sev["score"], sev["band"]), (9.8, "critical"))
        self.assertIn("calculated", sev["source"])

    def test_would_block_at_lists_the_levels_below_the_band(self):
        w = lambda band: cvss.would_block_at({"band": band})   # noqa: E731
        self.assertEqual(w("critical"), ["none", "low", "medium", "high"])
        self.assertEqual(w("high"), ["none", "low", "medium"])
        self.assertEqual(w("medium"), ["none", "low"])
        self.assertEqual(w("low"), ["none"])
        self.assertEqual(w("unscored"), ["none"])
        self.assertEqual(cvss.would_block_at(None), [])


# ---------------------------------------------------------------------------
# The client and reading a record
# ---------------------------------------------------------------------------

class OsvClientTests(unittest.TestCase):

    def test_a_query_carries_name_version_and_ecosystem_only(self):
        bodies = []

        def post(url, body, timeout):
            bodies.append((url, body))
            return {"results": [{"vulns": [{"id": "GHSA-a"}]}, {}]}, 100
        c = osv.Client(post=post)
        got = c.query_batch([{"ecosystem": "PyPI", "name": "requests",
                              "version": "2.31.0", "where": "/secret/path",
                              "key": "k"},
                             {"ecosystem": "Go", "name": "example.com/m",
                              "version": "v1.2.3"}])
        self.assertEqual(got, [["GHSA-a"], []])
        url, body = bodies[0]
        self.assertEqual(url, "https://api.osv.dev/v1/querybatch")
        self.assertEqual(body, {"queries": [
            {"package": {"name": "requests", "ecosystem": "PyPI"},
             "version": "2.31.0"},
            {"package": {"name": "example.com/m", "ecosystem": "Go"},
             "version": "1.2.3"}]})
        self.assertNotIn("secret", json.dumps(body))
        self.assertEqual(c.sent, {"requests": 1, "queries": 2, "bytes": 100})

    def test_paged_answers_are_followed(self):
        calls = []

        def post(url, body, timeout):
            calls.append(body)
            if len(calls) == 1:
                return {"results": [{"vulns": [{"id": "A"}],
                                     "next_page_token": "t1"}]}, 10
            return {"results": [{"vulns": [{"id": "B"}]}]}, 10
        got = osv.Client(post=post).query_batch(
            [{"ecosystem": "npm", "name": "x", "version": "1.0.0"}])
        self.assertEqual(got, [["A", "B"]])
        self.assertEqual(calls[1]["queries"][0]["page_token"], "t1")

    def test_failures_are_one_kind_of_error(self):
        def down(url, body, timeout):
            raise OSError("no route")
        with self.assertRaises(osv.OsvError):
            osv.Client(post=down).query_batch(
                [{"ecosystem": "npm", "name": "x", "version": "1"}])
        short = lambda url, body, timeout: ({"results": []}, 1)     # noqa: E731
        with self.assertRaises(osv.OsvError):
            osv.Client(post=short).query_batch(
                [{"ecosystem": "npm", "name": "x", "version": "1"}])

    def test_a_record_id_is_checked_before_it_goes_in_a_url(self):
        c = osv.Client(get=lambda url, timeout: ({"id": "GHSA-a"}, 5))
        self.assertEqual(c.record("GHSA-a")["id"], "GHSA-a")
        for bad in ("../x", "a b", "", "x/y", "a?b"):
            with self.assertRaises(osv.OsvError):
                c.record(bad)
        with self.assertRaises(osv.OsvError):       # answered something else
            c.record("GHSA-b")

    def test_fixed_versions_and_the_nearest_fix(self):
        rec = {"affected": [
            {"package": {"ecosystem": "PyPI", "name": "Requests"},
             "ranges": [{"type": "ECOSYSTEM", "events": [
                 {"introduced": "0"}, {"fixed": "2.20.1"},
                 {"introduced": "2.25.0"}, {"fixed": "2.32.0"}]},
                 {"type": "GIT", "events": [{"fixed": "abc123"}]}]},
            {"package": {"ecosystem": "npm", "name": "requests"},
             "ranges": [{"type": "SEMVER", "events": [{"fixed": "9.9.9"}]}]}]}
        fixes = osv.fixed_versions(rec, "PyPI", "requests")
        self.assertEqual(fixes, ["2.20.1", "2.32.0"])
        self.assertEqual(osv.nearest_fix(fixes, "2.31.0"), "2.32.0")
        self.assertEqual(osv.nearest_fix(fixes, "2.10.0"), "2.20.1")
        self.assertIsNone(osv.nearest_fix([], "1.0"))

    def test_severity_links_and_cve_id(self):
        rec = record("GHSA-aaaa-bbbb-cccc", "x", vector=CRIT,
                     aliases=["CVE-2099-0001"])
        self.assertEqual(osv.severity(rec, "PyPI", "x")["score"], 9.8)
        self.assertEqual(osv.cve_id(rec), "CVE-2099-0001")
        urls = [l["url"] for l in osv.links(rec)]
        self.assertEqual(urls[0], "https://osv.dev/vulnerability/GHSA-aaaa-bbbb-cccc")
        self.assertIn("https://nvd.nist.gov/vuln/detail/CVE-2099-0001", urls)
        self.assertIn("https://github.com/advisories/GHSA-aaaa-bbbb-cccc", urls)
        self.assertIn("https://example.com/advisory/GHSA-aaaa-bbbb-cccc", urls)
        rec["references"] += [
            {"type": "WEB", "url": 'https://example.com/"onmouseover="x'},
            {"type": "WEB", "url": "javascript:alert(1)"},
            {"type": "WEB", "url": "http://example.com/plain-http"},
            {"type": "WEB", "url": "https://example.com/a b<c>"},
            {"type": "FIX", "url": "https://example.com/commit/abc123?x=1#frag"}]
        urls = [l["url"] for l in osv.links(rec)]
        self.assertIn("https://example.com/commit/abc123?x=1#frag", urls)
        self.assertEqual(len(urls), 5)              # the four odd ones are dropped
        rated = record("PYSEC-1", "x", rating="HIGH")
        sev = osv.severity(rated, "PyPI", "x")
        self.assertEqual((sev["score"], sev["band"], sev["source"]),
                         (None, "high", "advisory rating"))
        self.assertEqual(osv.cve_id(rated), "PYSEC-1")
        self.assertEqual(osv.severity(record("X-1", "x"), "PyPI", "x")["band"],
                         "unscored")


# ---------------------------------------------------------------------------
# The one switch point
# ---------------------------------------------------------------------------

class PostureRuleTests(unittest.TestCase):
    """osv_query_allowed(): the table in ROADMAP section 10, row by row."""

    def test_off_grid_never(self):
        for allow in ([], ["api.osv.dev"], ["osv.dev"]):
            ok, why = vulns.osv_query_allowed("off-grid", allow)
            self.assertFalse(ok)
            self.assertEqual(why, "off-grid: not refreshed")

    def test_sovereign_without_osv_on_the_allowlist_never(self):
        for allow in ([], None, ["docs.example.com"], ["notosv.dev"],
                      ["api.osv.dev.example.com"]):
            ok, why = vulns.osv_query_allowed("sovereign", allow)
            self.assertFalse(ok, allow)
            self.assertEqual(why, "sovereign: not refreshed; add api.osv.dev "
                                  "to allow_domains to refresh")

    def test_sovereign_with_osv_listed_queries(self):
        for allow in (["api.osv.dev"], ["osv.dev"], ["API.OSV.DEV."],
                      ["docs.example.com", "osv.dev"]):
            self.assertEqual(vulns.osv_query_allowed("sovereign", allow),
                             (True, ""), allow)

    def test_the_local_narrowing_filter_must_list_it_too(self):
        self.assertFalse(vulns.osv_query_allowed(
            "sovereign", ["osv.dev"], narrow=["docs.example.com"])[0])
        self.assertFalse(vulns.osv_query_allowed(
            "sovereign", ["osv.dev"], narrow=[])[0])
        self.assertTrue(vulns.osv_query_allowed(
            "sovereign", ["osv.dev"], narrow=["api.osv.dev"])[0])

    def test_slow_fast_and_superfast_query(self):
        for mode in ("slow", "fast", "superfast"):
            self.assertEqual(vulns.osv_query_allowed(mode, []), (True, ""))

    def test_a_mode_from_policy_is_read_by_what_it_does(self):
        self.assertFalse(vulns.osv_query_allowed(
            {"id": "anything", "seal_egress": True}, ["osv.dev"])[0])
        self.assertFalse(vulns.osv_query_allowed(
            {"id": "sovereign", "block_bigai": True}, [])[0])
        self.assertTrue(vulns.osv_query_allowed({"id": "fast"}, [])[0])

    def test_an_unknown_posture_fails_closed(self):
        for mode in (None, "", "turbo", {"id": "turbo"}):
            self.assertFalse(vulns.osv_query_allowed(mode, ["osv.dev"])[0])

    def test_the_shipped_policy_gives_the_same_answers(self):
        import yaml
        from ai_paladin import paths
        with open(paths.shipped("router", "policy.yaml"), encoding="utf-8") as fh:
            policy = yaml.safe_load(fh)
        modes = {m["id"]: m for m in policy["modes"]}
        want = {"off-grid": False, "sovereign": False, "slow": True,
                "fast": True, "superfast": True}
        for mode_id, allowed in want.items():
            self.assertEqual(vulns.osv_query_allowed(
                modes[mode_id], policy["internet_access"]["allow_domains"])[0],
                allowed, mode_id)
        self.assertTrue(vulns.osv_query_allowed(modes["sovereign"],
                                                ["api.osv.dev"])[0])
        section = policy["vulnerability_scan"]
        self.assertEqual((section["enabled"], section["lock"]), (True, False))
        self.assertEqual(section["scopes"], {s: True for s in vulns.SCOPES})
        self.assertIn("vulns", [t["id"] for t in
                                policy["notifications"]["topics"]])


class CurrentPostureTests(_Base):

    def test_an_armed_guard_overrules_the_mode_bar(self):
        self.posture = "fast"
        with mock.patch.object(egress_guard, "status", lambda: {
                "armed": True, "scope": egress_guard.SCOPE_LOOPBACK,
                "allow": [], "narrow": None}):
            self.assertEqual(vulns.current_posture()[0], "off-grid")
            self.assertFalse(vulns.query_allowed()[0])
        with mock.patch.object(egress_guard, "status", lambda: {
                "armed": True, "scope": egress_guard.SCOPE_ALLOWLIST,
                "allow": ["osv.dev"], "narrow": None}):
            self.assertEqual(vulns.current_posture(), ("sovereign", ["osv.dev"],
                                                       None))
            self.assertTrue(vulns.query_allowed()[0])

    def test_the_mode_decides_when_the_guard_is_not_armed(self):
        self.posture = "sovereign"
        self.assertFalse(vulns.query_allowed()[0])
        self.policy["internet_access"]["allow_domains"] = ["api.osv.dev"]
        self.assertTrue(vulns.query_allowed()[0])
        self.policy["internet_access"]["allow_domains_local"] = []
        self.assertFalse(vulns.query_allowed()[0])


# ---------------------------------------------------------------------------
# Settings and scopes
# ---------------------------------------------------------------------------

class SettingsTests(_Base):

    def test_defaults_are_on_with_every_scope_on(self):
        st = vulns.settings()
        self.assertTrue(st["enabled"])
        self.assertEqual(st["scopes"], {s: True for s in vulns.SCOPES})
        self.assertEqual(st["scopes_off"], [])
        self.assertFalse(st["lock"])

    def test_policy_can_switch_it_and_a_scope_off(self):
        self.policy["vulnerability_scan"] = {"enabled": False,
                                             "scopes": {"project": False}}
        st = vulns.settings()
        self.assertFalse(st["enabled"])
        self.assertEqual(st["scopes_off"], ["project"])

    def test_a_dashboard_change_is_saved_and_audited(self):
        st = vulns.set_settings({"scopes": {"own_environment": False}}, "tester")
        self.assertEqual(st["scopes_off"], ["own_environment"])
        self.assertEqual(st["from"], "dashboard")
        self.assertEqual(vulns.settings()["scopes_off"], ["own_environment"])
        topic, title, body, severity = self.notes[-1]
        self.assertEqual((topic, severity), ("vulns", "warning"))
        self.assertIn("tester", body)
        vulns.set_settings({"enabled": False}, "tester")
        self.assertFalse(vulns.settings()["enabled"])
        vulns.set_settings({"enabled": True,
                            "scopes": {"own_environment": True}}, "tester")
        self.assertEqual(self.notes[-1][3], "info")       # turned back on
        self.assertTrue(vulns.settings()["enabled"])

    def test_lock_refuses_the_dashboard_and_ignores_a_saved_choice(self):
        vulns.set_settings({"enabled": False}, "tester")
        self.policy["vulnerability_scan"] = {"enabled": True, "lock": True}
        self.assertTrue(vulns.settings()["enabled"])
        with self.assertRaises(PermissionError):
            vulns.set_settings({"enabled": False}, "tester")

    def test_unknown_or_malformed_changes_are_refused(self):
        for bad in ({}, {"enabled": "no"}, {"scopes": {"everything": False}},
                    {"scopes": {"project": 0}}, {"scopes": []}):
            with self.assertRaises(ValueError):
                vulns.set_settings(bad, "tester")


class OwnEnvironmentTests(unittest.TestCase):
    """A Python package the system's package manager installed is not
    judged by its PyPI version: the distribution patches without changing
    it. It is left to the system scan."""

    def test_which_packages_are_the_systems(self):
        yes = [("debian", "/usr/lib/python3/dist-packages"),
               ("rpm", "/usr/lib/python3.12/site-packages"),
               ("", "/usr/lib/python3/dist-packages"),
               ("", "/usr/lib64/python3.12/site-packages"),
               ("apk", "/anywhere")]
        no = [("pip", "/usr/lib/python3/dist-packages"),
              ("pip", "/home/u/.venv/lib/python3.12/site-packages"),
              ("uv", "/home/u/.venv/lib/python3.12/site-packages"),
              ("", "/home/u/.venv/lib/python3.12/site-packages"),
              ("", "/usr/local/lib/python3.12/dist-packages"),
              ("", "/home/u/project")]
        for installer, where in yes:
            self.assertTrue(vulns.system_packaged(installer, where),
                            (installer, where))
        for installer, where in no:
            self.assertFalse(vulns.system_packaged(installer, where),
                             (installer, where))

    def test_they_are_left_out_and_counted(self):
        def dist(name, installer, where):
            d = mock.Mock(version="1.0")
            d.metadata = {"Name": name}
            d.read_text = lambda f: installer
            d.locate_file = lambda p: where
            return d
        dists = [dist("pillow", "debian", "/usr/lib/python3/dist-packages"),
                 dist("PyJWT", "", "/usr/lib/python3/dist-packages"),
                 dist("requests", "pip", "/home/u/.venv/lib/python3.12/site-packages")]
        with mock.patch("importlib.metadata.distributions", lambda: dists):
            got = vulns._own_environment()
        self.assertEqual([d["name"] for d in got], ["requests"])
        self.assertEqual(vulns._state["own_skipped"], 2)


class InventoryTests(_Base):

    def test_each_scope_contributes_and_duplicates_merge(self):
        self.log("requests", "2.31.0")
        self.log("unpinned", None)
        self.log("refused", "1.0", outcome="blocked")
        self.log("curl", "8.5.0", eco="apt")           # a system package
        self.env = [{"ecosystem": "PyPI", "name": "Requests",
                     "version": "2.31.0", "where": "env"},
                    {"ecosystem": "PyPI", "name": "pyyaml", "version": "6.0.1",
                     "where": "env"}]
        proj = os.path.join(self.dir, "proj")
        os.makedirs(os.path.join(proj, "node_modules", "junk"))
        with open(os.path.join(proj, "requirements.txt"), "w") as fh:
            fh.write("flask==3.0.0\nloose>=1\n")
        with open(os.path.join(proj, "node_modules", "junk", "package.json"),
                  "w") as fh:
            fh.write('{"dependencies": {"skipped": "1.0.0"}}')
        with mock.patch.object(vulns, "PROJECT_ROOT", lambda: proj), \
                mock.patch.object(vulns, "OLLAMA_VERSION", lambda: "0.30.10"):
            inv = vulns.inventory()
        got = {(i["ecosystem"], i["name"], i["version"]): i["scopes"]
               for i in inv}
        self.assertEqual(got, {
            ("PyPI", "requests", "2.31.0"): ["package_log", "own_environment"],
            ("PyPI", "flask", "3.0.0"): ["project"],
            ("PyPI", "pyyaml", "6.0.1"): ["own_environment"],
            ("Go", "github.com/ollama/ollama", "0.30.10"): ["own_environment"]})

    def test_a_scope_that_is_off_is_not_read(self):
        vulns.set_settings({"scopes": {s: False for s in vulns.SCOPES}}, "t")

        def boom(*a, **k):
            raise AssertionError("an off scope was read")
        with mock.patch.object(packages, "inventory", boom), \
                mock.patch.object(vulns, "PROJECT_ROOT", boom), \
                mock.patch.object(vulns, "_own_environment", boom), \
                mock.patch.object(vulns, "OLLAMA_VERSION", boom):
            self.assertEqual(vulns.inventory(), [])
            vulns.scan("manual")
        self.assertEqual(self.fake.asked, [])


# ---------------------------------------------------------------------------
# Scanning, by posture
# ---------------------------------------------------------------------------

class ScanTests(_Base):

    def seed(self):
        self.log("requests", "2.31.0")
        self.log("flask", "3.0.0")
        self.know("requests", "2.31.0", "GHSA-crit", CRIT, fixed="2.32.0",
                  aliases=["CVE-2099-0001"])

    def test_a_scan_asks_and_stores_what_it_learns(self):
        self.seed()
        st = vulns.scan("manual", "tester")
        self.assertEqual(sorted(self.fake.asked),
                         [("PyPI", "flask", "3.0.0"),
                          ("PyPI", "requests", "2.31.0")])
        self.assertEqual(self.fake.read, ["GHSA-crit"])
        self.assertEqual(st["stale"], "")
        self.assertTrue(st["refreshed_at"])
        f = st["findings"][0]
        self.assertEqual((f["cve"], f["name"], f["version"], f["score"],
                          f["band"], f["fixed"]),
                         ("CVE-2099-0001", "requests", "2.31.0", 9.8,
                          "critical", "2.32.0"))
        self.assertEqual(st["chip"]["label"], "CVE 9.8 critical")
        self.assertEqual(st["counts"]["open"], 1)
        self.assertFalse(st["blocks_installs"])
        self.assertTrue(os.path.isfile(vulns.STORE))

    def assert_nothing_sent(self, why_part):
        """No request is built, and the stored results are served stale."""
        def no_client():
            raise AssertionError("a client was built while no query is allowed")
        with mock.patch.object(vulns, "CLIENT", no_client):
            st = vulns.scan("manual", "tester")
            vulns.check([{"ecosystem": "PyPI", "name": "new", "version": "1"}])
        self.assertEqual(self.fake.asked, self.asked_before)
        self.assertFalse(st["query_allowed"])
        self.assertIn(why_part, st["stale"])
        self.assertIn("(not refreshed)", st["chip"]["label"])
        self.assertEqual(st["chip"]["label"], "CVE 9.8 critical (not refreshed)")
        self.assertEqual([f["id"] for f in st["findings"]], ["GHSA-crit"])
        return st

    def stored_then(self, posture, allow=None):
        self.seed()
        vulns.scan("manual", "tester")              # a scan while allowed
        self.asked_before = list(self.fake.asked)
        self.log("later", "9.9.9")                  # something new to ask
        self.posture = posture
        self.policy["internet_access"]["allow_domains"] = allow or []
        store = vulns.load()
        store["manual_at"] = 0
        vulns.save(store)

    def test_off_grid_sends_nothing_for_any_scope(self):
        self.stored_then("off-grid", ["api.osv.dev"])
        st = self.assert_nothing_sent("off-grid: not refreshed")
        self.assertEqual(st["counts"]["not_checked"], 1)

    def test_off_grid_armed_sends_nothing_whatever_the_mode_says(self):
        self.stored_then("fast")
        with mock.patch.object(egress_guard, "status", lambda: {
                "armed": True, "scope": egress_guard.SCOPE_LOOPBACK,
                "allow": [], "narrow": None}):
            self.assert_nothing_sent("off-grid: not refreshed")

    def test_sovereign_without_osv_listed_sends_nothing(self):
        self.stored_then("sovereign", ["docs.example.com"])
        self.assert_nothing_sent("add api.osv.dev to allow_domains")

    def test_sovereign_with_osv_listed_queries(self):
        self.stored_then("sovereign", ["api.osv.dev"])
        st = vulns.scan("manual", "tester")
        self.assertIn(("PyPI", "later", "9.9.9"), self.fake.asked)
        self.assertEqual(st["stale"], "")

    def test_slow_fast_and_superfast_query(self):
        for posture in ("slow", "fast", "superfast"):
            with self.subTest(posture=posture):
                self.posture = posture
                self.log("pkg-" + posture, "1.0.0")
                store = vulns.load()
                store["manual_at"] = 0
                vulns.save(store)
                vulns.scan("manual", "tester")
                self.assertIn(("PyPI", "pkg-" + posture, "1.0.0"),
                              self.fake.asked)

    def test_a_never_scanned_node_that_may_not_ask_says_so(self):
        self.posture = "off-grid"
        self.log("requests", "2.31.0")
        st = vulns.scan("manual")
        self.assertEqual(self.fake.asked, [])
        self.assertEqual(st["findings"], [])
        self.assertEqual(st["counts"]["not_checked"], 1)
        self.assertEqual(st["chip"]["label"], "CVE none known (not refreshed)")
        self.assertEqual(vulns.state()["posture"], "off-grid")

    def test_a_name_matching_a_protected_keyword_is_never_sent(self):
        self.log("project-falcon", "1.0.0")
        self.log("Project Falcon", "2.0.0", eco="npm")
        self.log("requests", "2.31.0")
        st = vulns.scan("manual")
        self.assertEqual(self.fake.asked, [("PyPI", "requests", "2.31.0")])
        self.assertEqual(st["withheld"], ["Project Falcon", "project-falcon"])
        ans = vulns.check([{"ecosystem": "npm", "name": "Project Falcon",
                            "version": "3.0.0"}])[0]
        self.assertEqual(ans["check"], "not checked")
        self.assertIn("protected keyword", ans["why"])
        self.assertEqual(len(self.fake.asked), 1)

    def test_switched_off_reads_and_sends_nothing(self):
        self.seed()
        vulns.set_settings({"enabled": False}, "t")
        st = vulns.scan("manual")
        self.assertEqual(self.fake.asked, [])
        self.assertEqual(st["chip"]["label"], "CVE not scanned")
        self.assertEqual(st["findings"], [])
        self.assertFalse(vulns.maybe_scan())

    def test_by_itself_it_scans_at_most_once_an_hour(self):
        self.seed()
        vulns.scan("boot")
        n = len(self.fake.asked)
        self.log("another", "1.0.0")
        vulns.scan("changed")
        self.assertEqual(len(self.fake.asked), n)        # within the hour
        self.assertFalse(vulns.maybe_scan("changed"))
        store = vulns.load()
        store["auto_at"] = time.time() - vulns.AUTO_INTERVAL_S - 5
        vulns.save(store)
        vulns.scan("changed")
        self.assertIn(("PyPI", "another", "1.0.0"), self.fake.asked)
        vulns.scan("manual")                             # a person may, sooner
        self.assertEqual(vulns.load()["stale"], "")

    def test_the_package_list_changing_is_noticed(self):
        vulns._watch["seen"] = vulns._NEVER
        self.assertFalse(vulns.package_list_changed())   # first call: notes
        self.assertFalse(vulns.package_list_changed())
        self.log("x", "1.0.0")
        self.assertTrue(vulns.package_list_changed())
        self.assertFalse(vulns.package_list_changed())

    def test_a_failed_refresh_keeps_the_old_answers_and_says_so(self):
        self.seed()
        vulns.scan("manual")
        self.fake.fail = True
        store = vulns.load()
        store["manual_at"] = 0
        vulns.save(store)
        self.log("newer", "1.0.0")
        st = vulns.scan("manual")
        self.assertIn("the last refresh failed", st["stale"])
        self.assertEqual([f["id"] for f in st["findings"]], ["GHSA-crit"])

    def test_what_was_sent_is_counted_as_egress(self):
        from ai_paladin.bus import metrics
        before = metrics.snapshot()
        self.seed()
        vulns.scan("manual")
        after = metrics.snapshot()
        self.assertEqual(after["vuln_queries"] - before["vuln_queries"], 2)
        sent = after["vuln_bytes_out"] - before["vuln_bytes_out"]
        self.assertGreater(sent, 0)
        self.assertEqual(after["bytes_egressed"] - before["bytes_egressed"], sent)

    def test_high_and_critical_findings_are_announced_once(self):
        self.seed()
        self.log("low-one", "1.0.0")
        self.know("low-one", "1.0.0", "GHSA-low", LOW)
        vulns.scan("manual")
        titles = [t for topic, t, _, _ in self.notes if topic == "vulns"]
        self.assertEqual(len(titles), 1)
        self.assertIn("critical", titles[0])
        self.assertIn("does not block", self.notes[-1][2])
        store = vulns.load()
        store["manual_at"] = 0
        vulns.save(store)
        vulns.scan("manual")
        self.assertEqual(len([1 for n in self.notes if n[0] == "vulns"]), 1)

    def test_a_version_read_back_after_install_is_marked_and_critical(self):
        packages.record("big-ai", "hook:Bash", "PyPI", "late", outcome="allowed")
        packages.record("big-ai", "hook:resolved", "PyPI", "late",
                        version="1.0.0", resolved=True, outcome="installed")
        self.know("late", "1.0.0", "GHSA-high", HIGH)
        st = vulns.scan("manual")
        f = st["findings"][0]
        self.assertTrue(f["after_install"])
        topic, title, body, severity = self.notes[-1]
        self.assertEqual(severity, "critical")
        self.assertIn("installed package", title)


# ---------------------------------------------------------------------------
# Findings, the chip, accepting
# ---------------------------------------------------------------------------

class FindingsTests(_Base):

    def five(self):
        """Rob's example: scores 3, 6, 5, 6, 9."""
        vectors = {
            "a": "CVSS:3.1/AV:L/AC:L/PR:L/UI:N/S:U/C:L/I:N/A:N",     # 3.3
            "b": MED,                                                 # 6.1
            "c": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:L/I:N/A:N",     # 5.3
            "d": MED,                                                 # 6.1
            "e": CRIT}                                                # 9.8
        for name, vector in vectors.items():
            self.log(name, "1.0.0")
            self.know(name, "1.0.0", "GHSA-" + name, vector)
        return vulns.scan("manual")

    def test_worst_first_and_the_chip_is_the_highest_open_score(self):
        st = self.five()
        self.assertEqual([f["score"] for f in st["findings"]],
                         [9.8, 6.1, 6.1, 5.3, 3.3])
        self.assertEqual(st["chip"]["label"], "CVE 9.8 critical")
        self.assertEqual(st["chip"]["band"], "critical")

    def test_fixing_the_worst_drops_the_chip_to_the_next(self):
        self.five()
        # the 9.8 is upgraded: version 1.0.1 is in the log, and 1.0.0 gone
        os.remove(packages.SINK)
        for name in "abcd":
            self.log(name, "1.0.0")
        self.log("e", "1.0.1")
        store = vulns.load()
        store["manual_at"] = 0
        vulns.save(store)
        st = vulns.scan("manual")
        self.assertEqual(st["chip"]["label"], "CVE 6.1 medium")
        self.assertEqual(len(st["findings"]), 4)

    def test_accepting_needs_a_reason_and_is_counted_and_audited(self):
        st = self.five()
        top = st["findings"][0]
        for bad in ("", "ok", "   "):
            with self.assertRaises(ValueError):
                vulns.accept(top["key"], "accepted", bad, "tester")
        with self.assertRaises(ValueError):
            vulns.accept(top["key"], "ignored", "a real reason", "tester")
        with self.assertRaises(ValueError):
            vulns.accept("no|such|key|x", "accepted", "a real reason", "tester")
        st = vulns.accept(top["key"], "not-applicable",
                          "the affected parser is never called here", "tester")
        self.assertEqual(st["chip"]["label"], "CVE 6.1 medium, 1 accepted")
        self.assertEqual(st["counts"], dict(st["counts"], open=4, accepted=1))
        kept = next(f for f in st["findings"] if f["key"] == top["key"])
        self.assertEqual((kept["accepted"]["status"], kept["accepted"]["actor"]),
                         ("not-applicable", "tester"))
        topic, title, body, severity = self.notes[-1]
        self.assertEqual((topic, severity), ("vulns", "warning"))
        self.assertIn("never called here", body)
        self.assertTrue(any("ACCEPTED" in l for l in vulns.report_lines()))
        self.notes.clear()
        vulns.report_boot()
        self.assertTrue(any("accepted" in t for _, t, _, _ in self.notes))

    def test_undo_makes_it_count_again(self):
        st = self.five()
        key = st["findings"][0]["key"]
        vulns.accept(key, "accepted", "waiting for the vendor fix", "tester")
        st = vulns.unaccept(key, "tester")
        self.assertEqual(st["chip"]["label"], "CVE 9.8 critical")
        with self.assertRaises(ValueError):
            vulns.unaccept(key, "tester")

    def test_chip_wording_for_each_state(self):
        self.assertEqual(vulns.state()["chip"]["label"], "CVE not scanned")
        self.log("clean", "1.0.0")
        self.assertEqual(vulns.scan("manual")["chip"]["label"], "CVE none known")
        self.log("rated", "1.0.0")
        self.know("rated", "1.0.0", "GHSA-rated", rating="HIGH")
        store = vulns.load()
        store["manual_at"] = 0
        vulns.save(store)
        st = vulns.scan("manual")
        self.assertEqual(st["chip"]["label"], "CVE high (advisory rating)")
        self.assertIsNone(st["findings"][0]["score"])

    def test_unscored_findings_sort_last_and_are_called_unscored(self):
        self.log("u", "1.0.0")
        self.know("u", "1.0.0", "X-unscored")
        self.log("l", "1.0.0")
        self.know("l", "1.0.0", "GHSA-l", LOW)
        st = vulns.scan("manual")
        self.assertEqual([f["band"] for f in st["findings"]], ["low", "unscored"])
        self.assertEqual(vulns.severity_text(st["findings"][1]), "unscored")
        vulns.accept(st["findings"][0]["key"], "accepted", "low and local only", "t")
        self.assertEqual(vulns.state()["chip"]["label"],
                         "CVE 1 unscored known, 1 accepted")

    def test_a_score_leads_and_unscored_ones_are_named_beside_it(self):
        # Rob, 2026-11-30: an unscored finding beside a 10 must still show
        # that at least a 10 is known, and that unscored ones are too.
        self.log("ten", "1.0.0")
        self.know("ten", "1.0.0", "GHSA-ten",
                  "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H")      # 10.0
        for n in ("u1", "u2"):
            self.log(n, "1.0.0")
            self.know(n, "1.0.0", "X-" + n)                           # unscored
        st = vulns.scan("manual")
        self.assertEqual(st["chip"]["label"],
                         "CVE 10.0 critical (+2 unscored known)")
        self.assertEqual((st["chip"]["band"], st["chip"]["score"]),
                         ("critical", 10.0))
        self.log("rated", "1.0.0")
        self.know("rated", "1.0.0", "GHSA-rated", rating="HIGH")
        ten = next(f for f in st["findings"] if f["name"] == "ten")
        vulns.accept(ten["key"], "accepted", "not reachable here", "t")
        store = vulns.load()
        store["manual_at"] = 0
        vulns.save(store)
        st = vulns.scan("manual")
        self.assertEqual(st["chip"]["label"], "CVE high (advisory rating) "
                         "(+2 unscored known), 1 accepted")

    def test_a_scope_switched_off_hides_its_findings(self):
        self.five()
        vulns.set_settings({"scopes": {"package_log": False}}, "t")
        st = vulns.state()
        self.assertEqual(st["findings"], [])
        self.assertEqual(st["chip"]["label"], "CVE none known")
        lines = vulns.report_lines()
        self.assertTrue(any("scope off" in l for l in lines))

    def test_two_records_for_one_flaw_are_one_finding(self):
        # a GitHub advisory and a PyPA record sharing a CVE number
        self.log("dup", "1.0.0")
        self.know("dup", "1.0.0", "PYSEC-2099-1", fixed="1.0.5",
                  aliases=["CVE-2099-0007", "GHSA-dddd-dddd-dddd"])
        self.know("dup", "1.0.0", "GHSA-dddd-dddd-dddd", HIGH, fixed="1.0.2",
                  aliases=["CVE-2099-0007"])
        self.know("dup", "1.0.0", "GHSA-oooo-oooo-oooo", LOW)   # another flaw
        st = vulns.scan("manual")
        self.assertEqual([(f["id"], f["band"]) for f in st["findings"]],
                         [("GHSA-dddd-dddd-dddd", "high"),
                          ("GHSA-oooo-oooo-oooo", "low")])
        f = st["findings"][0]
        self.assertEqual(f["also"], ["PYSEC-2099-1"])
        self.assertEqual(f["cve"], "CVE-2099-0007")
        self.assertEqual(f["fixed_versions"], ["1.0.2", "1.0.5"])
        self.assertEqual(st["counts"]["open"], 2)
        ans = vulns.check([{"ecosystem": "PyPI", "name": "dup",
                            "version": "1.0.0"}], notify=False)[0]
        self.assertEqual(ans["vulns"], ["CVE-2099-0007", "GHSA-oooo-oooo-oooo"])
        # accepted under the other record's key: still one accepted finding,
        # and undo works from the key the panel shows
        other = f["key"].rsplit("|", 1)[0] + "|PYSEC-2099-1"
        store = vulns.load()
        store["accepted"][other] = {"status": "accepted", "reason": "known",
                                    "actor": "t", "ts": "now"}
        vulns.save(store)
        st = vulns.state()
        self.assertEqual((st["counts"]["open"], st["counts"]["accepted"]), (1, 1))
        st = vulns.unaccept(f["key"], "t")
        self.assertEqual(st["counts"]["accepted"], 0)

    # -- records the scan did not get to ------------------------------------
    def many(self, n=7, limit=3):
        for i in range(n):
            self.log("p%d" % i, "1.0.0")
            self.know("p%d" % i, "1.0.0", "GHSA-many-%d" % i, LOW)
        p = mock.patch.object(vulns, "MAX_RECORDS_PER_SCAN", limit)
        p.start()
        self.patches.append(p)

    def test_unread_records_are_never_reported_as_none_known(self):
        self.many(n=4, limit=0)                 # matched, nothing read yet
        st = vulns.scan("manual")
        self.assertEqual(st["findings"], [])
        self.assertEqual(st["counts"]["unread"], 4)
        self.assertEqual(st["chip"]["label"], "CVE 4 not read yet")
        self.assertEqual(st["chip"]["state"], "reading")
        self.assertIn("not a clean result", st["chip"]["title"])
        self.assertNotIn("none known", st["chip_label"].split("\u00b7")[0])

    def test_some_read_some_not_says_both(self):
        self.many(n=7, limit=3)
        st = vulns.scan("manual")
        self.assertEqual((len(st["findings"]), st["counts"]["unread"]), (3, 4))
        self.assertEqual(st["chip"]["label"], "CVE 2.5 low, 4 not read yet")

    def test_the_rest_are_read_afterwards_until_none_are_left(self):
        self.many(n=7, limit=3)
        vulns.scan("manual")
        with mock.patch.object(vulns, "FILL_BATCH", 2):
            self.assertEqual(vulns.fill_records(), 4)
        st = vulns.state()
        self.assertEqual((len(st["findings"]), st["counts"]["unread"]), (7, 0))
        self.assertEqual(st["chip"]["label"], "CVE 2.5 low")
        self.assertIsNone(st["reading"])
        self.assertEqual(vulns.fill_records(), 0)      # nothing left

    def test_reading_stops_when_the_posture_forbids_it_or_the_scan_is_off(self):
        self.many(n=5, limit=1)
        vulns.scan("manual")
        read = len(self.fake.read)
        self.posture = "off-grid"
        self.assertEqual(vulns.fill_records(), 0)
        self.posture = "sovereign"
        self.assertEqual(vulns.fill_records(), 0)
        self.posture = "slow"
        vulns.set_settings({"enabled": False}, "t")
        self.assertEqual(vulns.fill_records(), 0)
        self.assertEqual(len(self.fake.read), read)

    def test_a_record_that_cannot_be_read_stays_unread_and_is_not_hammered(self):
        self.many(n=3, limit=0)
        del self.fake.records["GHSA-many-1"]
        vulns.scan("manual")
        self.assertEqual(vulns.fill_records(), 3)
        st = vulns.state()
        self.assertEqual((len(st["findings"]), st["counts"]["unread"]), (2, 1))
        self.assertEqual(st["chip"]["label"], "CVE 2.5 low, 1 not read yet")
        n = len(self.fake.read)
        self.assertEqual(vulns.fill_records(), 0)      # not again at once
        self.assertEqual(len(self.fake.read), n)
        # the database answers again: Scan now tries it straight away
        self.fake.records["GHSA-many-1"] = record("GHSA-many-1", "p1", "PyPI", LOW)
        store = vulns.load()
        store["manual_at"] = 0
        vulns.save(store)
        vulns.scan("manual")
        self.assertEqual(vulns.fill_records(), 1)
        self.assertEqual(vulns.state()["counts"]["unread"], 0)

    def test_a_scan_starts_the_background_reading_only_when_needed(self):
        started = []
        fake_thread = lambda target=None, **k: mock.Mock(     # noqa: E731
            start=lambda: started.append(target))
        with mock.patch.object(vulns, "BACKGROUND_FILL", True), \
                mock.patch.object(vulns.threading, "Thread", fake_thread):
            self.log("clean", "1.0.0")
            vulns.scan("manual")
            self.assertEqual(started, [])
            self.many(n=3, limit=0)
            store = vulns.load()
            store["manual_at"] = 0
            vulns.save(store)
            vulns.scan("manual")
        self.assertEqual(started, [vulns.fill_records])

    def test_the_panel_sees_a_change_as_soon_as_it_is_saved(self):
        self.five()
        key = vulns.state()["findings"][0]["key"]
        self.assertEqual(vulns.state()["counts"]["accepted"], 0)   # cached
        vulns.accept(key, "accepted", "a compensating control", "t")
        self.assertEqual(vulns.state()["counts"]["accepted"], 1)
        vulns.set_settings({"scopes": {"package_log": False}}, "t")
        self.assertEqual(vulns.state()["findings"], [])

    def test_a_withdrawn_record_is_not_a_finding(self):
        self.log("w", "1.0.0")
        self.know("w", "1.0.0", "GHSA-w", CRIT)
        self.fake.records["GHSA-w"]["withdrawn"] = "2026-01-01T00:00:00Z"
        self.assertEqual(vulns.scan("manual")["findings"], [])

    def test_start_up_lines_say_what_is_in_force(self):
        self.assertIn("blocks nothing", vulns.report_lines()[0])
        self.posture = "off-grid"
        self.assertIn("off-grid: not refreshed", vulns.report_lines()[0])
        vulns.set_settings({"enabled": False}, "t")
        self.assertTrue(vulns.report_lines()[0].startswith("OFF"))
        self.notes.clear()
        vulns.report_boot()
        self.assertEqual(self.notes[0][1], "Vulnerability scan is switched off")


# ---------------------------------------------------------------------------
# New arrivals: looked up at once, and said out loud
# ---------------------------------------------------------------------------

class NewArrivalTests(_Base):
    """While someone codes with an AI, a package that just arrived is
    looked up within seconds, and a person is told when it makes things
    worse (Rob, 2026-11-30)."""

    def setUp(self):
        super().setUp()
        self.events = []
        p = mock.patch.object(vulns.bus, "emit",
                              lambda kind, **kw: self.events.append((kind, kw)))
        p.start()
        self.patches.append(p)
        self.log("old", "1.0.0")
        self.know("old", "1.0.0", "GHSA-old", MED)            # 6.1 medium
        vulns.scan("manual")
        self.notes.clear()
        self.fake.asked.clear()

    def alerts(self):
        return [kw for kind, kw in self.events if kind == "vuln_alert"]

    def test_a_worse_arrival_says_the_score_before_and_after(self):
        self.log("lodash", "4.17.20", eco="npm")
        self.know("lodash", "4.17.20", "GHSA-lo", CRIT, eco="npm",
                  fixed="4.17.21", aliases=["CVE-2099-0100"])
        alert = vulns.quick_check()
        self.assertEqual(self.fake.asked, [("npm", "lodash", "4.17.20")])
        self.assertTrue(alert["rose"])
        self.assertEqual((alert["was"], alert["now"]),
                         ("6.1 medium", "9.8 critical"))
        self.assertEqual(alert["title"], "Vulnerabilities just got worse: "
                                         "9.8 critical, was 6.1 medium")
        for part in ("lodash 4.17.20 just arrived", "CVE-2099-0100",
                     "was 6.1 medium and is now 9.8 critical",
                     "Fixed in 4.17.21", "did not block the install"):
            self.assertIn(part, alert["body"])
        topic, title, body, severity = self.notes[-1]
        self.assertEqual((topic, severity), ("vulns", "critical"))
        self.assertEqual(self.alerts()[0]["key"], alert["key"])
        st = vulns.state()
        self.assertEqual(st["chip"]["label"], "CVE 9.8 critical")
        self.assertEqual(st["last_alert"]["id"], alert["id"])

    def test_it_is_not_held_to_the_hourly_limit_and_asks_only_about_the_new(self):
        store = vulns.load()
        self.assertGreater(store["auto_at"] + store["manual_at"], 0)
        self.log("n1", "1.0.0")
        vulns.quick_check()
        self.log("n2", "1.0.0")
        vulns.quick_check()
        self.assertEqual(self.fake.asked, [("PyPI", "n1", "1.0.0"),
                                           ("PyPI", "n2", "1.0.0")])
        self.assertEqual(vulns.quick_check(), {})          # nothing new
        self.assertEqual(len(self.fake.asked), 2)

    def test_a_new_high_that_is_not_the_worst_is_still_said(self):
        self.log("worst", "1.0.0")
        self.know("worst", "1.0.0", "GHSA-worst", CRIT)
        vulns.quick_check()
        self.events.clear()
        self.log("second", "1.0.0")
        self.know("second", "1.0.0", "GHSA-second", HIGH)
        alert = vulns.quick_check()
        self.assertFalse(alert["rose"])
        self.assertIn("known high vulnerability", alert["title"])
        self.assertIn("unchanged at 9.8 critical", alert["body"])
        self.assertEqual(self.notes[-1][3], "warning")

    def test_new_low_and_medium_findings_arrive_quietly(self):
        self.log("quiet", "1.0.0")
        self.know("quiet", "1.0.0", "GHSA-quiet", LOW)
        self.log("clean", "1.0.0")
        self.assertEqual(vulns.quick_check(), {})
        self.assertEqual(self.alerts(), [])
        self.assertEqual(self.notes, [])
        self.assertEqual(len(vulns.state()["findings"]), 2)   # in the list

    def test_one_alert_names_the_worst_and_counts_the_rest(self):
        for n, v in (("a", CRIT), ("b", HIGH), ("c", HIGH)):
            self.log(n, "1.0.0")
            self.know(n, "1.0.0", "GHSA-" + n, v)
        alert = vulns.quick_check()
        self.assertEqual((alert["package"], alert["others"]), ("a", 2))
        self.assertIn("Also new: b 1.0.0", alert["body"])
        self.assertEqual(len(self.alerts()), 1)
        self.assertEqual(vulns.quick_check(), {})          # said once
        store = vulns.load()
        store["manual_at"] = 0
        vulns.save(store)
        self.notes.clear()
        vulns.scan("manual")                               # and not again
        self.assertEqual(self.notes, [])

    def test_off_grid_and_unlisted_sovereign_send_nothing_and_stay_quiet(self):
        for posture in ("off-grid", "sovereign"):
            with self.subTest(posture=posture):
                self.posture = posture
                self.log("held-" + posture, "1.0.0")
                self.know("held-" + posture, "1.0.0", "GHSA-" + posture, CRIT)

                def no_client():
                    raise AssertionError("a client was built")
                with mock.patch.object(vulns, "CLIENT", no_client):
                    self.assertEqual(vulns.quick_check(), {})
                self.assertEqual(self.fake.asked, [])
                self.assertGreaterEqual(vulns.state()["counts"]["not_checked"], 1)
        self.posture = "slow"                 # allowed again: now it is told
        store = vulns.load()
        store["manual_at"] = 0
        vulns.save(store)
        vulns.scan("manual")
        self.assertEqual(vulns.state()["chip"]["label"], "CVE 9.8 critical")

    def test_a_blocked_install_is_not_an_arrival(self):
        self.log("refused", "1.0.0", outcome="blocked")
        self.know("refused", "1.0.0", "GHSA-refused", CRIT)
        self.assertEqual(vulns.quick_check(), {})
        self.assertEqual(self.fake.asked, [])

    def test_a_protected_name_is_not_sent_even_now(self):
        self.log("project-falcon", "1.0.0")
        vulns.quick_check()
        self.assertEqual(self.fake.asked, [])

    def test_a_lockfile_that_changed_is_noticed_and_looked_up(self):
        proj = os.path.join(self.dir, "proj")
        os.makedirs(proj)
        lock = os.path.join(proj, "package-lock.json")
        with open(lock, "w") as fh:
            json.dump({"packages": {"node_modules/a": {"version": "1.0.0"}}}, fh)
        with mock.patch.object(vulns, "PROJECT_ROOT", lambda: proj):
            self.assertFalse(vulns.project_changed())      # first: takes note
            self.assertFalse(vulns.project_changed())
            vulns.quick_check()
            self.fake.asked.clear()
            self.know("evil-dep", "2.0.0", "GHSA-evil", CRIT, eco="npm")
            with open(lock, "w") as fh:        # an install pulled this in
                json.dump({"packages": {
                    "node_modules/a": {"version": "1.0.0"},
                    "node_modules/evil-dep": {"version": "2.0.0"}}}, fh)
            self.assertTrue(vulns.project_changed())
            alert = vulns.quick_check()
        self.assertEqual(self.fake.asked, [("npm", "evil-dep", "2.0.0")])
        self.assertTrue(alert["rose"])
        self.assertIn("package-lock.json", alert["body"])

    def test_while_a_scan_runs_the_look_is_kept_for_after(self):
        self.log("later", "1.0.0")
        with vulns._scan_lock:
            self.assertEqual(vulns.quick_check(), {})
        self.assertTrue(vulns._state["quick_pending"])
        vulns.quick_check()
        self.assertFalse(vulns._state["quick_pending"])
        self.assertEqual(self.fake.asked, [("PyPI", "later", "1.0.0")])

    def test_the_watcher_looks_when_something_arrived(self):
        from ai_paladin.server import app
        calls = []
        with mock.patch.object(vulns, "quick_check", lambda: calls.append("q")), \
                mock.patch.object(vulns, "maybe_scan", lambda r: calls.append("s")), \
                mock.patch.object(vulns, "maybe_fill", lambda: calls.append("f")):
            vulns.package_list_changed()
            self.assertFalse(app.vulns_tick(1))
            self.assertEqual(calls, [])
            self.log("x", "1.0.0")
            self.assertTrue(app.vulns_tick(3))
            self.assertEqual(calls, ["q", "s"])
            app.vulns_tick(12)
            self.assertEqual(calls[-1], "f")


# ---------------------------------------------------------------------------
# The log-only check: the hook and a proposed edit
# ---------------------------------------------------------------------------

class CheckTests(_Base):

    def test_answers_for_each_case(self):
        self.know("bad", "1.0.0", "GHSA-bad", CRIT, fixed="1.0.1",
                  aliases=["CVE-2099-0002"])
        got = vulns.check([
            {"ecosystem": "PyPI", "name": "bad", "version": "1.0.0"},
            {"ecosystem": "PyPI", "name": "fine", "version": "2.0.0"},
            {"ecosystem": "PyPI", "name": "loose", "version": None},
            {"ecosystem": "apt", "name": "curl", "version": "8.5.0"}],
            outcome="allowed")
        self.assertEqual(got[0], {
            "check": "known", "score": 9.8, "band": "critical",
            "severity_source": "CVSS v3.1 base score, calculated from the "
                               "record's vector",
            "vulns": ["CVE-2099-0002"], "fixed": "1.0.1",
            "would_block_at": ["none", "low", "medium", "high"]})
        self.assertEqual(got[1], {"check": "none known"})
        self.assertEqual(got[2], {"check": "unresolved"})
        self.assertEqual(got[3]["check"], "not checked")
        topic, title, body, severity = self.notes[-1]
        self.assertEqual((topic, severity), ("vulns", "warning"))
        self.assertIn("does not block", body)
        self.assertIn("The hook allowed the command", body)

    def test_a_stored_answer_needs_no_query(self):
        self.know("bad", "1.0.0", "GHSA-bad", HIGH)
        pkg = [{"ecosystem": "PyPI", "name": "bad", "version": "1.0.0"}]
        vulns.check(pkg)
        n = len(self.fake.asked)
        self.posture = "off-grid"
        self.assertEqual(vulns.check(pkg)[0]["band"], "high")   # from the store
        self.assertEqual(len(self.fake.asked), n)

    def test_off_grid_answers_only_from_what_is_stored(self):
        self.posture = "off-grid"
        ans = vulns.check([{"ecosystem": "PyPI", "name": "new",
                            "version": "1.0.0"}])[0]
        self.assertEqual(ans["check"], "not checked")
        self.assertEqual(ans["why"], "off-grid: not refreshed")
        self.assertEqual(self.fake.asked, [])

    def test_a_database_failure_is_an_answer_not_an_error(self):
        self.fake.fail = True
        ans = vulns.check([{"ecosystem": "PyPI", "name": "x",
                            "version": "1"}])[0]
        self.assertEqual(ans["check"], "not checked")
        self.assertIn("could not be asked", ans["why"])


class HookLogOnlyTests(_Base):
    """A known-critical pinned install the rules allow is ALLOWED, and
    logged with its score. v0.5.0 does not block on vulnerability grounds."""

    def setUp(self):
        super().setUp()
        from ai_paladin import paths
        self.ws = os.path.realpath(tempfile.mkdtemp(prefix="ai-paladin-ws-"))
        more = [mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": self.ws}),
                mock.patch.object(paths, "LOG_DIR", os.path.realpath(
                    tempfile.mkdtemp(prefix="ai-paladin-st-")))]
        for p in more:
            p.start()
        self.patches += more
        # the hook's question goes straight to the router's own function
        ask = mock.patch.object(
            packages, "ask_router",
            lambda pkgs, outcome="", **kw: vulns.check(pkgs, outcome=outcome))
        ask.start()
        self.patches.append(ask)

    def call(self, command, session="s"):
        return {"tool_name": "Bash", "tool_input": {"command": command},
                "session_id": session, "cwd": self.ws}

    def test_a_known_critical_pinned_install_is_allowed_and_logged(self):
        # requests 2.32.* is on the shipped allowlist, so the rules allow it
        self.know("requests", "2.32.3", "GHSA-crit", CRIT, fixed="2.32.4",
                  aliases=["CVE-2099-0003"])
        ok, msg = hook.decide(self.call("pip install requests==2.32.3"))
        self.assertTrue(ok, msg)
        rec = packages.read()[-1]
        self.assertEqual((rec["name"], rec["version"], rec["outcome"],
                          rec["check"], rec["score"], rec["band"]),
                         ("requests", "2.32.3", "allowed", "known", 9.8,
                          "critical"))
        self.assertEqual(rec["would_block_at"],
                         ["none", "low", "medium", "high"])
        self.assertEqual(rec["vulns"], ["CVE-2099-0003"])
        self.assertEqual(rec["fixed"], "2.32.4")
        self.assertTrue(any(t.startswith("An AI agent asked to install")
                            for _, t, _, _ in self.notes))

    def test_the_answer_never_changes_the_decision(self):
        self.know("requests", "2.32.3", "GHSA-crit", CRIT)
        commands = ["pip install requests==2.32.3", "pip install leftpad==1.0",
                    "pip install requests", "ls"]
        with_answers = [hook.decide(self.call(c, "a%d" % i))[0]
                        for i, c in enumerate(commands)]
        with mock.patch.object(packages, "ask_router", lambda *a, **k: None):
            without = [hook.decide(self.call(c, "b%d" % i))[0]
                       for i, c in enumerate(commands)]
        self.assertEqual(with_answers, without)
        self.assertEqual(with_answers, [True, False, False, True])

    def test_with_no_router_the_line_says_not_checked(self):
        with mock.patch.object(packages, "ask_router", lambda *a, **k: None):
            hook.decide(self.call("pip install requests==2.32.3"))
        rec = packages.read()[-1]
        self.assertEqual(rec["check"], "not checked")
        self.assertIn("router", rec["check_why"])

    def test_an_unpinned_install_is_logged_as_unresolved(self):
        hook.decide(self.call("npm i lodash"))
        self.assertEqual(packages.read()[-1]["check"], "unresolved")


class AskRouterTests(_Base):

    def test_no_endpoint_file_means_no_answer_and_no_call(self):
        def opener():
            raise AssertionError("a connection was attempted")
        self.assertIsNone(packages.ask_router(
            [{"ecosystem": "PyPI", "name": "x", "version": "1"}],
            opener=opener))
        self.assertEqual(packages.ask_router([]), [])

    def test_the_endpoint_file_is_private_and_removed_by_its_owner(self):
        token = vulns.write_hook_endpoint(8722)
        self.assertTrue(token)
        self.assertEqual(os.stat(vulns.HOOK_ENDPOINT).st_mode & 0o777, 0o600)
        with open(vulns.HOOK_ENDPOINT) as fh:
            self.assertEqual(json.load(fh)["token"], token)
        vulns.remove_hook_endpoint()
        self.assertFalse(os.path.exists(vulns.HOOK_ENDPOINT))


class EditWarningTests(_Base):

    def test_a_proposed_dependency_with_a_known_flaw_carries_the_warning(self):
        from ai_paladin.nodes import edits
        self.know("requests", "2.31.0", "GHSA-crit", CRIT, fixed="2.32.0")
        root = os.path.realpath(tempfile.mkdtemp(prefix="ai-paladin-proj-"))
        with open(os.path.join(root, "requirements.txt"), "w") as fh:
            fh.write("flask==3.0.0\n")
        edits._proposals.clear()
        answer = ("<<<<<<< SEARCH requirements.txt\nflask==3.0.0\n=======\n"
                  "flask==3.0.0\nrequests==2.31.0\n>>>>>>> REPLACE\n")
        check = lambda pkgs: vulns.check(pkgs, actor="edit", notify=False)  # noqa: E731
        with mock.patch.object(edits, "DEPENDENCY_CHECK", check), \
                mock.patch.object(edits.bus, "notify") as notify, \
                mock.patch.object(edits.bus, "emit") as emit:
            out = edits.propose(answer, root, "t1")
        self.assertEqual(len(out["proposed"]), 1)        # shown, not refused
        dep = out["proposed"][0]["dependencies"][0]
        self.assertEqual((dep["name"], dep["check"], dep["known"]["band"],
                          dep["known"]["fixed"]),
                         ("requests", "known", "critical", "2.32.0"))
        self.assertEqual(notify.call_args_list[0].args[0], "vulns")
        self.assertIn("does not refuse", notify.call_args_list[0].args[2])
        sent = [c for c in emit.call_args_list if c.args[0] == "edit"][0]
        self.assertEqual(sent.kwargs["dependencies"][0]["known"]["band"],
                         "critical")
        rec = packages.read()[-1]
        self.assertEqual((rec["outcome"], rec["check"], rec["band"]),
                         ("asked", "known", "critical"))

    def test_a_failing_check_does_not_stop_the_proposal(self):
        from ai_paladin.nodes import edits

        def boom(pkgs):
            raise RuntimeError("down")
        with mock.patch.object(edits, "DEPENDENCY_CHECK", boom):
            deps = edits._check_dependencies([{"change": "added",
                                               "ecosystem": "PyPI", "name": "x",
                                               "version": "1"}])
        self.assertNotIn("known", deps[0])


# ---------------------------------------------------------------------------
# The API
# ---------------------------------------------------------------------------

class ApiTests(_Base):

    @classmethod
    def setUpClass(cls):
        from ai_paladin.server import app
        cls.app = app
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        cls.port = cls.httpd.server_address[1]
        cls._old_port, app.PORT = app.PORT, cls.port
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.app.PORT = cls._old_port

    def setUp(self):
        super().setUp()
        tok = mock.patch.dict(self.app._hook_token, {"value": "hook-token"})
        tok.start()
        self.patches.append(tok)

    def req(self, method, path, body=None, token=api_guard.TOKEN):
        h = {"Host": "127.0.0.1:%d" % self.port}
        if body is not None:
            h["Content-Type"] = "application/json"
        if token:
            h["X-AI-Paladin-Token"] = token
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request(method, path, body=None if body is None else json.dumps(body),
                  headers=h)
        r = c.getresponse()
        raw = r.read()
        c.close()
        return r.status, json.loads(raw)

    def wait_scan(self):
        for _ in range(200):
            if not vulns._state["scanning"] and vulns.load().get("scanned_at"):
                return
            time.sleep(0.01)
        self.fail("the scan did not finish")

    def test_reading_needs_no_token_and_sends_nothing(self):
        self.log("requests", "2.31.0")
        status, data = self.req("GET", "/api/vulns", token=None)
        self.assertEqual(status, 200)
        self.assertEqual(data["chip"]["label"], "CVE not scanned")
        self.assertFalse(data["blocks_installs"])
        self.assertEqual(self.fake.asked, [])
        status, data = self.req("GET", "/api/packages?limit=5", token=None)
        self.assertEqual(status, 200)
        self.assertEqual(data["records"][0]["name"], "requests")
        self.assertEqual(data["inventory"][0]["version"], "2.31.0")
        self.assertIn("request, not proof", data["covers"])
        self.assertTrue(data["file"]["path"].endswith("packages.jsonl"))

    def test_scan_now_settings_and_accept_need_the_token(self):
        for path, body in (("/api/vulns/scan", {}),
                           ("/api/vulns/settings", {"enabled": False}),
                           ("/api/vulns/accept", {"key": "k", "reason": "why not"})):
            status, _ = self.req("POST", path, body, token=None)
            self.assertEqual(status, 403, path)
            status, _ = self.req("POST", path, body, token="hook-token")
            self.assertEqual(status, 403, path)     # the hook's token is not enough
        self.assertTrue(vulns.settings()["enabled"])

    def test_scan_now_then_accept_and_undo(self):
        self.log("requests", "2.31.0")
        self.know("requests", "2.31.0", "GHSA-crit", CRIT)
        status, data = self.req("POST", "/api/vulns/scan", {})
        self.assertEqual(status, 200)
        self.wait_scan()
        data = self.req("GET", "/api/vulns", token=None)[1]
        self.assertEqual(data["chip"]["label"], "CVE 9.8 critical")
        key = data["findings"][0]["key"]
        status, data = self.req("POST", "/api/vulns/accept",
                                {"key": key, "reason": ""})
        self.assertEqual(status, 400)
        status, data = self.req("POST", "/api/vulns/accept",
                                {"key": key, "status": "accepted",
                                 "reason": "compensating control in place"})
        self.assertEqual((status, data["chip"]["label"]),
                         (200, "CVE none known, 1 accepted"))
        status, data = self.req("POST", "/api/vulns/accept",
                                {"key": key, "undo": True})
        self.assertEqual((status, data["chip"]["label"]),
                         (200, "CVE 9.8 critical"))

    def test_settings_change_and_lock(self):
        status, data = self.req("POST", "/api/vulns/settings",
                                {"scopes": {"project": False}})
        self.assertEqual((status, data["settings"]["scopes_off"]),
                         (200, ["project"]))
        status, _ = self.req("POST", "/api/vulns/settings",
                             {"scopes": {"nope": False}})
        self.assertEqual(status, 400)
        self.policy["vulnerability_scan"] = {"lock": True}
        status, data = self.req("POST", "/api/vulns/settings",
                                {"enabled": False})
        self.assertEqual(status, 409)
        self.assertIn("locked", data["error"])

    def test_the_hooks_check_takes_its_own_token_and_only_answers(self):
        self.know("bad", "1.0.0", "GHSA-bad", HIGH)
        body = {"packages": [{"ecosystem": "PyPI", "name": "bad",
                              "version": "1.0.0"}], "outcome": "allowed"}
        status, data = self.req("POST", "/api/vulns/check", body, token=None)
        self.assertEqual(status, 403)
        status, data = self.req("POST", "/api/vulns/check", body, token="wrong")
        self.assertEqual(status, 403)
        status, data = self.req("POST", "/api/vulns/check", body,
                                token="hook-token")
        self.assertEqual(status, 200)
        self.assertEqual(data["answers"][0]["band"], "high")
        self.assertIs(data["blocks_installs"], False)
        status, data = self.req("POST", "/api/vulns/check", {"packages": "x"},
                                token="hook-token")
        self.assertEqual(status, 400)

    def test_the_hook_asks_over_loopback_with_the_file_the_router_wrote(self):
        self.know("bad", "1.0.0", "GHSA-bad", CRIT)
        with open(packages.HOOK_ENDPOINT, "w") as fh:
            json.dump({"port": self.port, "token": "hook-token"}, fh)
        answers = packages.ask_router(
            [{"ecosystem": "PyPI", "name": "bad", "version": "1.0.0"}],
            outcome="allowed")
        self.assertEqual(answers[0]["band"], "critical")
        with open(packages.HOOK_ENDPOINT, "w") as fh:
            json.dump({"port": self.port, "token": "stale"}, fh)
        self.assertIsNone(packages.ask_router(
            [{"ecosystem": "PyPI", "name": "bad", "version": "1.0.0"}]))


if __name__ == "__main__":
    unittest.main()
