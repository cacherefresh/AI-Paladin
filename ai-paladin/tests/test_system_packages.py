"""
System packages (v0.5.0): reading the distribution and what its package
manager has installed, and the system part of the vulnerability scan.

Run from ai-paladin/:  python3 -m unittest tests.test_system_packages -v

No real package manager is read and nothing reaches the network: the
machine is stood in for by FakeSystem, and OSV.dev by test_vulns.FakeOsv.
"""

import os
import sys
import tempfile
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

from ai_paladin import hook                                   # noqa: E402
from ai_paladin.bus import packages                           # noqa: E402
from ai_paladin.security import egress_guard                  # noqa: E402
from ai_paladin.server import api_guard, osv, syspkgs, vulns  # noqa: E402
from test_vulns import CRIT, HIGH, _Base                      # noqa: E402

UBUNTU = ('PRETTY_NAME="Ubuntu 24.04.1 LTS"\nNAME="Ubuntu"\nVERSION_ID="24.04"\n'
          'VERSION="24.04.1 LTS (Noble Numbat)"\nID=ubuntu\nID_LIKE=debian\n')
DPKG = """Package: libssl3t64
Status: install ok installed
Architecture: amd64
Source: openssl
Version: 3.0.13-0ubuntu3.1
Description: Secure Sockets Layer toolkit
 continuation line: with a colon

Package: openssl
Status: install ok installed
Version: 3.0.13-0ubuntu3.1

Package: libfoo1
Status: install ok installed
Source: foo (1.2-3)
Version: 1.2-3build1

Package: removed-thing
Status: deinstall ok config-files
Version: 9.9

Package: linux-image-6.8.0-50-generic
Status: install ok installed
Source: linux-signed
Version: 6.8.0-50.51
"""


class FakeSystem:
    def __init__(self, files=None, outputs=None):
        self.files, self.outputs, self.ran = files or {}, outputs or {}, []

    def read(self, path):
        return self.files.get(path)

    def run(self, argv, timeout=4.0):
        self.ran.append(list(argv))
        return self.outputs.get(argv[0])


def release(**fields):
    return FakeSystem({"/etc/os-release": "".join(
        '%s="%s"\n' % kv for kv in fields.items())})


class DistributionTests(unittest.TestCase):

    def test_scanned_distributions_get_the_databases_release_name(self):
        cases = [
            (dict(ID="debian", VERSION_ID="12"), "Debian:12", "dpkg"),
            (dict(ID="ubuntu", VERSION_ID="24.04", VERSION="24.04.1 LTS (Noble)"),
             "Ubuntu:24.04:LTS", "dpkg"),
            (dict(ID="ubuntu", VERSION_ID="24.10", VERSION="24.10 (Oracular)"),
             "Ubuntu:24.10", "dpkg"),
            (dict(ID="alpine", VERSION_ID="3.19.1"), "Alpine:v3.19", "apk"),
            (dict(ID="rocky", VERSION_ID="9.4"), "Rocky Linux:9", "rpm"),
            (dict(ID="almalinux", VERSION_ID="8.10"), "AlmaLinux:8", "rpm"),
        ]
        for fields, eco, family in cases:
            with self.subTest(eco=eco):
                d = syspkgs.distribution(release(**fields))
                self.assertEqual((d["ecosystem"], d["family"], d["supported"],
                                  d["why"]), (eco, family, True, ""))

    def test_other_distributions_are_not_scanned_and_say_why(self):
        for fields in (dict(ID="fedora", VERSION_ID="41", NAME="Fedora Linux"),
                       dict(ID="arch", NAME="Arch Linux"),
                       dict(ID="rhel", VERSION_ID="9.4", NAME="Red Hat Enterprise Linux"),
                       dict(ID="opensuse-leap", VERSION_ID="15.6", NAME="openSUSE Leap"),
                       dict(ID="debian", VERSION_ID="", NAME="Debian GNU/Linux"),
                       dict(ID="alpine", VERSION_ID="edge"),
                       dict(ID="nixos", VERSION_ID="24.05", NAME="NixOS")):
            with self.subTest(id=fields["ID"]):
                d = syspkgs.distribution(release(**fields))
                self.assertEqual((d["ecosystem"], d["supported"]), ("", False))
                self.assertTrue(d["why"])
        d = syspkgs.distribution(FakeSystem())
        self.assertFalse(d["supported"])
        self.assertIn("os-release", d["why"])


class InstalledTests(unittest.TestCase):

    def test_dpkg_gives_source_names_and_skips_what_is_not_installed(self):
        system = FakeSystem({"/etc/os-release": UBUNTU, syspkgs.DPKG_STATUS: DPKG})
        pkgs = syspkgs.installed(system=system)
        self.assertEqual(
            [(p["name"], p["source"], p["source_version"]) for p in pkgs],
            [("libssl3t64", "openssl", "3.0.13-0ubuntu3.1"),
             ("openssl", "openssl", "3.0.13-0ubuntu3.1"),
             ("libfoo1", "foo", "1.2-3"),
             ("linux-image-6.8.0-50-generic", "linux-signed", "6.8.0-50.51")])
        self.assertEqual(system.ran, [])            # a file, not a command
        grouped = syspkgs.by_source(pkgs)
        ssl = next(e for e in grouped if e["name"] == "openssl")
        self.assertEqual(ssl["binaries"], ["libssl3t64", "openssl"])

    def test_alpine_reads_the_origin(self):
        system = FakeSystem({
            "/etc/os-release": 'ID=alpine\nVERSION_ID=3.19.1\n',
            syspkgs.APK_INSTALLED: "P:libcrypto3\nV:3.1.4-r5\no:openssl\n\n"
                                   "P:busybox\nV:1.36.1-r15\n\n"})
        self.assertEqual(
            [(p["name"], p["source"]) for p in syspkgs.installed(system=system)],
            [("libcrypto3", "openssl"), ("busybox", "busybox")])

    def test_rpm_runs_one_read_only_query(self):
        out = ("openssl-libs\t1\t3.0.7-27.el9\topenssl-3.0.7-27.el9.src.rpm\n"
               "bash\t0\t5.1.8-9.el9\tbash-5.1.8-9.el9.src.rpm\n"
               "gpg-pubkey\t0\tabc-def\t(none)\n")
        system = FakeSystem({"/etc/os-release": 'ID=rocky\nVERSION_ID="9.4"\n'},
                            {"rpm": out})
        pkgs = syspkgs.installed(system=system)
        self.assertEqual([(p["name"], p["version"], p["source"]) for p in pkgs],
                         [("openssl-libs", "1:3.0.7-27.el9", "openssl"),
                          ("bash", "5.1.8-9.el9", "bash")])
        self.assertEqual(len(system.ran), 1)
        self.assertEqual(system.ran[0][:2], ["rpm", "-qa"])
        self.assertNotIn("sudo", " ".join(system.ran[0]))

    def test_an_unknown_family_or_unreadable_database_gives_nothing(self):
        self.assertEqual(syspkgs.installed(system=release(ID="arch")), [])
        self.assertEqual(syspkgs.installed(
            system=FakeSystem({"/etc/os-release": UBUNTU})), [])

    def test_the_kernel_note(self):
        pkgs = syspkgs._dpkg(DPKG)
        self.assertIn("older than one that is installed",
                      syspkgs.kernel_note(pkgs, "6.8.0-41-generic"))
        self.assertEqual(syspkgs.kernel_note(pkgs, "6.8.0-50-generic"), "")
        self.assertEqual(syspkgs.kernel_note([], "6.8.0-41-generic"), "")

    def test_the_module_never_asks_for_sudo_or_changes_packages(self):
        with open(syspkgs.__file__, encoding="utf-8") as fh:
            code = "\n".join(l for l in fh.read().split('"""', 2)[2].splitlines()
                             if not l.strip().startswith("#"))
        for word in ('"sudo"', "install\"", "apt-get", "upgrade", "remove"):
            self.assertNotIn(word, code)


ECO = "Ubuntu:24.04:LTS"


def sysrecord(vid, name, vector=None, fixed=None, priority=None, eco=ECO):
    rec = {"id": vid, "aliases": [vid.replace("UBUNTU-", "")],
           "summary": "A flaw in %s." % name,
           "affected": [{"package": {"ecosystem": eco, "name": name},
                         "ranges": [{"type": "ECOSYSTEM", "events":
                                     [{"introduced": "0"}]
                                     + ([{"fixed": fixed}] if fixed else [])}]}]}
    sev = []
    if vector:
        sev.append({"type": "CVSS_V3", "score": vector})
    if priority:
        sev.append({"type": "Ubuntu", "score": priority})
    if sev:
        rec["severity"] = sev
    return rec


class SystemScanTests(_Base):

    def setUp(self):
        super().setUp()
        self.system = (
            {"name": "Ubuntu 24.04.1 LTS", "ecosystem": ECO, "family": "dpkg",
             "supported": True, "why": ""},
            syspkgs._dpkg(DPKG))

    def know_sys(self, name, version, vid, **kw):
        self.fake.known.setdefault((ECO, name, version), []).append(vid)
        self.fake.records[vid] = sysrecord(vid, name, **kw)

    def rescan(self):
        store = vulns.load()
        store["manual_at"] = 0
        vulns.save(store)
        return vulns.scan("manual")

    def test_source_packages_are_asked_about_by_release(self):
        self.know_sys("openssl", "3.0.13-0ubuntu3.1", "UBUNTU-CVE-2099-1",
                      vector=HIGH, fixed="3.0.13-0ubuntu3.5")
        st = vulns.scan("manual")
        self.assertEqual(sorted(self.fake.asked), [
            (ECO, "foo", "1.2-3"), (ECO, "linux-signed", "6.8.0-50.51"),
            (ECO, "openssl", "3.0.13-0ubuntu3.1")])
        sysst = st["system"]
        self.assertEqual((sysst["distribution"], sysst["supported"]),
                         ("Ubuntu 24.04.1 LTS", True))
        f = sysst["findings"][0]
        self.assertEqual((f["group"], f["name"], f["score"], f["band"],
                          f["fixed"], f["counted"]),
                         ("system", "openssl", 7.5, "high",
                          "3.0.13-0ubuntu3.5", True))
        self.assertEqual(f["where"], ["libssl3t64", "openssl"])
        self.assertEqual(sysst["chip"]["label"], "system 7.5 high")
        self.assertEqual(sysst["counts"]["installed"], 4)
        # kept apart: the project group and its chip are untouched
        self.assertEqual(st["findings"], [])
        self.assertEqual(st["chip"]["label"], "CVE none known")
        self.assertEqual(st["chip_label"],
                         "CVE none known · system 7.5 high")
        self.assertTrue(any("System packages" in t for _, t, _, _ in self.notes))

    def test_two_scores_side_by_side(self):
        self.log("requests", "2.31.0")
        self.know("requests", "2.31.0", "GHSA-crit", CRIT)
        self.know_sys("foo", "1.2-3", "UBUNTU-CVE-2099-2", vector=HIGH,
                      fixed="1.2-4")
        st = vulns.scan("manual")
        self.assertEqual(st["chip_label"],
                         "CVE 9.8 critical · system 7.5 high")

    def test_fixable_only_lists_but_does_not_count_a_finding_with_no_fix(self):
        self.know_sys("foo", "1.2-3", "UBUNTU-CVE-2099-3", vector=CRIT)
        st = vulns.scan("manual")["system"]
        self.assertEqual(len(st["findings"]), 1)
        self.assertFalse(st["findings"][0]["counted"])
        self.assertEqual(st["counts"], dict(st["counts"], open=0, no_fix=1))
        # not counted, but never hidden: the chip leads with it and says so
        self.assertEqual(st["chip"]["label"],
                         "system 9.8 critical, no fix yet \u00b7 none fixable")
        self.assertEqual((st["chip"]["band"], st["chip"]["state"]),
                         ("critical", "found"))
        vulns.set_settings({"system_packages": {"fixable_only": False}}, "t")
        st = vulns.state()["system"]
        self.assertTrue(st["findings"][0]["counted"])
        self.assertEqual(st["chip"]["label"], "system 9.8 critical")

    def test_the_chip_leads_with_the_worst_known_even_when_it_has_no_fix(self):
        # Rob's machine, 2026-11-30: 10.0s with no fix, one unscored fixable
        self.know_sys("foo", "1.2-3", "UBUNTU-CVE-nofix", vector=CRIT)
        self.know_sys("openssl", "3.0.13-0ubuntu3.1", "USN-1", fixed="3.0.14")
        st = vulns.scan("manual")["system"]
        self.assertEqual(st["chip"]["label"],
                         "system 9.8 critical, no fix yet \u00b7 1 fixable")
        self.assertEqual(st["chip"]["band"], "critical")
        self.assertEqual(st["counts"]["open"], 1)          # counting unchanged
        self.assertIn("no fix published", st["chip"]["title"])

    def test_a_fixable_finding_that_is_worse_still_leads(self):
        self.know_sys("foo", "1.2-3", "UBUNTU-CVE-nofix", vector=HIGH)
        self.know_sys("openssl", "3.0.13-0ubuntu3.1", "UBUNTU-CVE-fix",
                      vector=CRIT, fixed="3.0.14")
        st = vulns.scan("manual")["system"]
        self.assertEqual(st["chip"]["label"], "system 9.8 critical")

    def test_a_fix_in_another_release_is_not_a_fix_here(self):
        self.know_sys("foo", "1.2-3", "UBUNTU-CVE-2099-4", vector=HIGH)
        self.fake.records["UBUNTU-CVE-2099-4"]["affected"].append(
            {"package": {"ecosystem": "Ubuntu:22.04:LTS", "name": "foo"},
             "ranges": [{"type": "ECOSYSTEM",
                         "events": [{"introduced": "0"}, {"fixed": "1.0-9"}]}]})
        f = vulns.scan("manual")["system"]["findings"][0]
        self.assertEqual((f["fixed"], f["counted"]), (None, False))

    def test_a_distro_rating_is_used_when_there_is_no_score(self):
        self.know_sys("foo", "1.2-3", "UBUNTU-CVE-2099-5", priority="medium",
                      fixed="1.2-4")
        f = vulns.scan("manual")["system"]["findings"][0]
        self.assertEqual((f["score"], f["band"], f["severity_source"]),
                         (None, "medium", "distro rating"))
        self.assertEqual(vulns.state()["system"]["chip"]["label"],
                         "system medium (distro rating)")

    def test_an_unscanned_distribution_says_so_and_asks_nothing(self):
        self.system = ({"name": "Fedora Linux 41", "ecosystem": "",
                        "family": "rpm", "supported": False,
                        "why": "the vulnerability database has no records "
                               "for Fedora Linux"}, [])
        st = vulns.scan("manual")["system"]
        self.assertEqual(self.fake.asked, [])
        self.assertEqual(st["chip"]["label"], "system not scanned")
        self.assertIn("Not scanned on this distribution", st["chip"]["title"])
        self.assertFalse(st["supported"])
        self.assertTrue(any("not scanned on this distribution" in l
                            for l in vulns.report_lines()))

    def test_by_itself_once_a_day_and_always_on_scan_now(self):
        vulns.scan("boot")
        n = len(self.fake.asked)
        self.assertEqual(n, 3)
        store = vulns.load()
        store["auto_at"] = time.time() - vulns.AUTO_INTERVAL_S - 5   # an hour on
        vulns.save(store)
        self.system = (self.system[0], self.system[1] + [
            {"name": "new", "version": "1", "source": "new",
             "source_version": "1"}])
        vulns.scan("changed")
        self.assertEqual(len(self.fake.asked), n)           # not within a day
        store = vulns.load()
        store["auto_at"] = 0
        store["system"]["auto_at"] = time.time() - vulns.SYSTEM_AUTO_INTERVAL_S - 5
        vulns.save(store)
        vulns.scan("changed")
        self.assertIn((ECO, "new", "1"), self.fake.asked)

    def nothing_sent(self):
        def no_client():
            raise AssertionError("a client was built while no query is allowed")
        with mock.patch.object(vulns, "CLIENT", no_client):
            return vulns.scan("manual")["system"]

    def test_off_grid_and_unlisted_sovereign_send_nothing(self):
        for posture, allow, why in (
                ("off-grid", ["api.osv.dev"], "off-grid: not refreshed"),
                ("sovereign", [], "add api.osv.dev to allow_domains")):
            with self.subTest(posture=posture):
                self.posture = posture
                self.policy["internet_access"]["allow_domains"] = allow
                store = vulns.load()
                store["manual_at"] = 0
                vulns.save(store)
                st = self.nothing_sent()
                self.assertEqual(self.fake.asked, [])
                self.assertIn(why, st["stale"])
                self.assertEqual(st["counts"]["not_checked"], 3)

    def test_sovereign_with_osv_listed_scans_the_system(self):
        self.posture = "sovereign"
        self.policy["internet_access"]["allow_domains"] = ["osv.dev"]
        vulns.scan("manual")
        self.assertEqual(len(self.fake.asked), 3)

    def test_a_protected_name_is_withheld_here_too(self):
        self.system = (self.system[0], [{"name": "project-falcon-tools",
                                         "version": "1", "source": "project-falcon",
                                         "source_version": "1"}])
        st = vulns.scan("manual")["system"]
        self.assertEqual(self.fake.asked, [])
        self.assertEqual(st["counts"]["withheld"], 1)

    def test_switching_the_scan_off_needs_a_confirmation_and_is_weakened(self):
        with self.assertRaises(api_guard.ConfirmationRequired) as ctx:
            vulns.set_settings({"system_packages": {"scan": False}}, "t")
        with self.assertRaises(api_guard.ConfirmationRequired):
            vulns.set_settings({"system_packages": {"scan": False},
                                "confirm": True}, "t")
        self.assertTrue(vulns.settings()["system"]["scan"])
        st = vulns.set_settings({"system_packages": {"scan": False},
                                 "confirm": ctx.exception.challenge}, "t")
        self.assertFalse(st["system"]["scan"])
        self.assertTrue(st["system"]["weakened"])
        self.assertEqual(self.notes[-1][3], "warning")
        self.assertTrue(any(l.startswith("WEAKENED") for l in vulns.report_lines()))
        self.notes.clear()
        vulns.report_boot()
        self.assertIn("rules.weakened", [n[0] for n in self.notes])

        def boom():
            raise AssertionError("the system was read with its scan off")
        with mock.patch.object(vulns, "SYSTEM", boom):
            st = vulns.scan("manual")
        self.assertEqual(st["system"]["chip"]["label"], "system not scanned")
        self.assertEqual(st["system"]["findings"], [])
        vulns.set_settings({"system_packages": {"scan": True}}, "t")   # no confirm
        self.assertFalse(vulns.settings()["system"]["weakened"])

    def test_lock_and_unknown_settings(self):
        with self.assertRaises(ValueError):
            vulns.set_settings({"system_packages": {"install_guard": True}}, "t")
        with self.assertRaises(ValueError):
            vulns.set_settings({"system_packages": {"log": "no"}}, "t")
        self.policy["vulnerability_scan"] = {"system_packages": {"lock": True,
                                                                 "log": False}}
        with self.assertRaises(PermissionError):
            vulns.set_settings({"system_packages": {"log": True}}, "t")
        self.assertFalse(vulns.settings()["system"]["log"])

    def test_unread_system_records_are_not_a_clean_result(self):
        # the real case: thousands matched, only some read during the scan
        for name in ("foo", "openssl", "linux-signed"):
            ver = next(p["source_version"] for p in self.system[1]
                       if p["source"] == name)
            self.know_sys(name, ver, "UBUNTU-CVE-%s" % name, vector=HIGH,
                          fixed="99")
        with mock.patch.object(vulns, "SYSTEM_MAX_RECORDS", 1):
            st = vulns.scan("manual")["system"]
        self.assertEqual((len(st["findings"]), st["counts"]["unread"]), (1, 2))
        self.assertEqual(st["chip"]["label"], "system 7.5 high, 2 not read yet")
        store = vulns.load()
        for vid in list(store["records"]):
            del store["records"][vid]
        vulns.save(store)
        st = vulns.state()["system"]
        self.assertEqual(st["chip"]["label"], "system 3 not read yet")
        self.assertNotIn("none known", st["chip"]["label"])
        self.assertEqual(vulns.fill_records(), 3)
        st = vulns.state()["system"]
        self.assertEqual((st["counts"]["open"], st["counts"]["unread"]), (3, 0))
        self.assertEqual(st["chip"]["label"], "system 7.5 high")

    def test_other_releases_entries_are_not_kept(self):
        self.know_sys("foo", "1.2-3", "UBUNTU-CVE-big", vector=HIGH, fixed="1.2-4")
        rec = self.fake.records["UBUNTU-CVE-big"]
        rec["affected"] += [{"package": {"ecosystem": "Ubuntu:%s:LTS" % r,
                                         "name": "foo"}, "ranges": []}
                            for r in ("18.04", "20.04", "22.04")]
        rec["affected"].append({"package": {"ecosystem": "PyPI", "name": "foo"},
                                "ranges": []})
        vulns.scan("manual")
        kept = [a["package"]["ecosystem"] for a in
                vulns.load()["records"]["UBUNTU-CVE-big"]["affected"]]
        self.assertEqual(kept, [ECO, "PyPI"])

    def test_only_the_worst_system_findings_are_sent_to_the_page(self):
        self.know_sys("foo", "1.2-3", "UBUNTU-CVE-a", vector=HIGH, fixed="2")
        self.know_sys("openssl", "3.0.13-0ubuntu3.1", "UBUNTU-CVE-b",
                      vector=CRIT, fixed="4")
        with mock.patch.object(vulns, "SYSTEM_FINDINGS_SHOWN", 1):
            st = vulns.scan("manual")["system"]
        self.assertEqual((len(st["findings"]), st["findings_total"]), (1, 2))
        self.assertEqual(st["findings"][0]["band"], "critical")
        self.assertEqual(st["counts"]["open"], 2)

    def test_a_system_finding_can_be_accepted(self):
        self.know_sys("foo", "1.2-3", "UBUNTU-CVE-2099-6", vector=HIGH,
                      fixed="1.2-4")
        st = vulns.scan("manual")
        key = st["system"]["findings"][0]["key"]
        st = vulns.accept(key, "accepted", "the service is not exposed", "t")
        self.assertEqual(st["system"]["chip"]["label"],
                         "system none known, 1 accepted")

    def test_shipped_policy_has_the_system_settings(self):
        import yaml
        from ai_paladin import paths
        with open(paths.shipped("router", "policy.yaml"), encoding="utf-8") as fh:
            sp = yaml.safe_load(fh)["vulnerability_scan"]["system_packages"]
        self.assertEqual(sp, {"log": True, "scan": True, "fixable_only": True,
                              "lock": False})
        self.assertNotIn("install_guard", sp)       # that is v0.6.0


class HookSystemLogTests(_Base):

    def setUp(self):
        super().setUp()
        from ai_paladin import paths
        self.ws = os.path.realpath(tempfile.mkdtemp(prefix="ai-paladin-ws-"))
        self.cfg = os.path.realpath(tempfile.mkdtemp(prefix="ai-paladin-cf-"))
        more = [mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": self.ws}),
                mock.patch.object(paths, "LOG_DIR", os.path.realpath(
                    tempfile.mkdtemp(prefix="ai-paladin-st-"))),
                mock.patch.object(paths, "CONFIG_DIR", self.cfg)]
        for p in more:
            p.start()
        self.patches += more

    def call(self, command, session):
        return {"tool_name": "Bash", "tool_input": {"command": command},
                "session_id": session, "cwd": self.ws}

    def test_log_off_stops_system_lines_and_nothing_else(self):
        self.assertTrue(hook.system_log_on())
        with open(os.path.join(self.cfg, "vulnerability_scan.yaml"), "w") as fh:
            fh.write("system_packages:\n  log: false\n")
        self.assertFalse(hook.system_log_on())
        a = hook.decide(self.call("apt-get install -y curl", "s1"))
        b = hook.decide(self.call("pip install requests==2.32.3", "s2"))
        self.assertEqual([r["name"] for r in packages.read()], ["requests"])
        os.remove(os.path.join(self.cfg, "vulnerability_scan.yaml"))
        a2 = hook.decide(self.call("apt-get install -y curl", "s3"))
        self.assertEqual(a[0], a2[0])               # the decision is the same
        self.assertTrue(b[0])
        self.assertEqual([r["name"] for r in packages.read()],
                         ["requests", "curl"])

    def test_a_damaged_settings_file_leaves_logging_on(self):
        with open(os.path.join(self.cfg, "vulnerability_scan.yaml"), "w") as fh:
            fh.write("system_packages: [not, a, mapping\n")
        self.assertTrue(hook.system_log_on())


if __name__ == "__main__":
    unittest.main()
