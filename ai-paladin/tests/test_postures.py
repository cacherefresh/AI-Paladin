"""
v0.5.0 postures: off-grid, the redefined sovereign, the narrow-only local
override, and the migration of a pre-v0.5.0 'sovereign'.

Run from ai-paladin/:  python3 -m unittest tests.test_postures -v

No network. The real egress guard is installed and verified (its self-test
is refused before any syscall), name resolution behind it is stood in for,
and the web tools' opener is a stub, so no socket leaves this process.
Host names are reserved documentation names (RFC 2606).
"""

import os
import shutil
import socket
import sys
import tempfile
import unittest
from unittest import mock

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
DEMO_CONFIG = os.path.join(_ROOT, "config")
os.environ.setdefault("AI_PALADIN_CONFIG_DIR", DEMO_CONFIG)
os.environ.setdefault("AI_PALADIN_LOG_DIR",
                      tempfile.mkdtemp(prefix="ai-paladin-test-"))

import yaml                                                  # noqa: E402

from ai_paladin import paths                                 # noqa: E402
from ai_paladin.nodes import web_tools                       # noqa: E402
from ai_paladin.router import classifier, dispatch, postures  # noqa: E402
from ai_paladin.router.classifier import Config              # noqa: E402
from ai_paladin.security import egress_guard                 # noqa: E402

# Stands in for a public address a listed name resolves to. Never connected
# to: the opener below is a stub.
PUBLIC_IP = "93.184.215.14"
LISTED = "api.example.org"


def _fake_resolve(host, port, family=0, type=0, proto=0, flags=0):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_IP, port))]


class _Resp:
    status = 200
    headers = {"Content-Type": "application/json"}

    def __init__(self, url):
        self.url = url

    def read(self, n):
        return b'{"ok": true}'

    def geturl(self):
        return self.url

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _Opener:
    def __init__(self):
        self.sent = []

    def open(self, req, timeout=None):
        self.sent.append((req.get_method(), req.full_url))
        return _Resp(req.full_url)


def shipped_policy():
    with open(paths.shipped("router", "policy.yaml"), encoding="utf-8") as fh:
        return yaml.safe_load(fh)


class _Base(unittest.TestCase):
    """Real guard, quiet bus, no resolver, stub opener."""

    def setUp(self):
        with mock.patch.object(paths, "CONFIG_DIR", DEMO_CONFIG):
            self.cfg = Config()
        self.patches = [
            mock.patch.object(egress_guard.bus, "notify"),
            mock.patch.object(egress_guard.bus, "emit"),
            mock.patch.object(egress_guard.metrics, "record_block"),
            mock.patch.object(web_tools.bus, "notify"),
            mock.patch.object(web_tools.bus, "emit"),
            mock.patch.object(web_tools.metrics, "record_web"),
            mock.patch.object(web_tools.metrics, "record_block"),
            # No sentry or typo model: the deterministic keyword gate only,
            # and no wait for an Ollama that is not running.
            mock.patch.object(classifier, "_org", return_value=None),
        ]
        for p in self.patches:
            p.start()
        egress_guard.install()
        self.assertTrue(egress_guard.self_test()["passed"])
        self.resolver = mock.patch.dict(egress_guard._real,
                                        {"getaddrinfo": _fake_resolve})
        self.resolver.start()

    def tearDown(self):
        egress_guard.disarm("test over")
        self.resolver.stop()
        for p in self.patches:
            p.stop()

    def session(self, mode, allow=None):
        cfg = self.cfg
        if allow is not None:
            cfg = mock.Mock()
            cfg.policy = dict(self.cfg.policy)
            cfg.policy["internet_access"] = dict(
                self.cfg.policy["internet_access"], allow_domains=allow)
            cfg.groups = self.cfg.groups
            cfg.protected_paths = self.cfg.protected_paths
            cfg.keywords = self.cfg.keywords
        s = web_tools.WebSession(mode, cfg, "t-postures")
        s.opener = _Opener()
        return s

    def sovereign(self, allow):
        egress_guard.arm("test", scope=egress_guard.SCOPE_ALLOWLIST,
                         allow=allow, posture="sovereign")


# ---------------------------------------------------------------------------
# Order and the shipped policy
# ---------------------------------------------------------------------------

class OrderTests(unittest.TestCase):

    def test_order_most_restrictive_first(self):
        self.assertEqual(postures.ORDER,
                         ("off-grid", "sovereign", "slow", "fast", "superfast"))
        ranks = [postures.strictness(m) for m in postures.ORDER]
        self.assertEqual(ranks, sorted(ranks, reverse=True))

    def test_shipped_policy_lists_the_five_in_order(self):
        policy = shipped_policy()
        self.assertEqual(policy.get("posture_schema"), postures.SCHEMA)
        self.assertEqual([m["id"] for m in policy["modes"]],
                         list(postures.ORDER))
        modes = {m["id"]: m for m in policy["modes"]}
        self.assertTrue(modes["off-grid"].get("seal_egress"))
        self.assertFalse(modes["sovereign"].get("seal_egress"))
        self.assertTrue(modes["sovereign"].get("block_bigai"))
        self.assertEqual(modes["sovereign"]["on_no_match"], "onprem")
        self.assertFalse(modes["sovereign"]["allow_escalation_offer"])

    def test_no_air_gap_wording_in_shipped_policy(self):
        with open(paths.shipped("router", "policy.yaml"), encoding="utf-8") as fh:
            text = fh.read().lower()
        for word in ("air-gap", "airgap", "air gap"):
            self.assertNotIn(word, text)

    def test_a_shipped_policy_is_not_migrated(self):
        policy, notes = postures.migrate(shipped_policy())
        self.assertEqual(notes, [])
        self.assertIn("sovereign", [m["id"] for m in policy["modes"]])


# ---------------------------------------------------------------------------
# off-grid
# ---------------------------------------------------------------------------

class OffGridTests(_Base):

    def setUp(self):
        super().setUp()
        egress_guard.arm("test", scope=egress_guard.SCOPE_LOOPBACK,
                         posture="off-grid")

    def test_off_grid_blocks_every_destination(self):
        self.assertTrue(egress_guard.is_sealed())
        with self.assertRaises(egress_guard.EgressBlocked):
            socket.getaddrinfo(LISTED, 443)            # DNS is egress too
        sk = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            with self.assertRaises(egress_guard.EgressBlocked):
                sk.connect(("192.0.2.1", 443))
        finally:
            sk.close()
        with self.assertRaises(egress_guard.EgressBlocked):
            egress_guard.assert_egress_allowed("BIG-AI gateway")
        ok, _ = egress_guard._permitted(socket.AF_INET, ("127.0.0.1", 11434))
        self.assertTrue(ok)

    def test_off_grid_web_tools_refuse_even_a_listed_host(self):
        s = self.session("readwrite", allow=[LISTED])
        with self.assertRaises(web_tools.WebBlocked):
            s.submit("https://%s/v1/items" % LISTED, {"a": "b"})
        self.assertEqual(s.opener.sent, [])

    def test_off_grid_dispatch_is_sealed(self):
        d = dispatch.decide("write a haiku about rivers", "off-grid", self.cfg,
                            user_requested_escalation=True)
        self.assertEqual(d.target, "onprem")
        self.assertTrue(d.sealed)
        self.assertTrue(d.bigai_blocked)


# ---------------------------------------------------------------------------
# sovereign
# ---------------------------------------------------------------------------

class SovereignTests(_Base):

    def test_sovereign_blocks_bigai_in_routing(self):
        for escalate in (False, True):
            with self.subTest(escalate=escalate):
                d = dispatch.decide("summarise the history of rivers",
                                    "sovereign", self.cfg,
                                    user_requested_escalation=escalate)
                self.assertEqual(d.target, "onprem")
                self.assertTrue(d.bigai_blocked)
                self.assertFalse(d.sealed)
                self.assertFalse(d.escalation_offered)
                self.assertEqual(d.egress_payload, "none")

    def test_sovereign_refuses_the_bigai_gateway_even_if_listed(self):
        self.sovereign(["api.anthropic.com", LISTED])
        self.assertTrue(egress_guard.is_armed())
        self.assertFalse(egress_guard.is_sealed())
        with self.assertRaises(egress_guard.EgressBlocked):
            egress_guard.assert_egress_allowed("BIG-AI gateway")

    def test_sovereign_honours_read_write_to_a_listed_host(self):
        self.sovereign([LISTED])
        s = self.session("readwrite", allow=[LISTED])
        s.submit("https://%s/v1/items" % LISTED, {"name": "widget"})
        s.submit("https://%s/v1/items/1" % LISTED, {"name": "w2"},
                 method="PUT")
        s.submit("https://%s/v1/items/1" % LISTED, {"name": "w3"},
                 method="PATCH")
        self.assertEqual([m for m, _ in s.opener.sent], ["POST", "PUT", "PATCH"])
        # The guard lets the connect() to what the listed name resolved to
        # through, and nothing else.
        egress_guard._check(socket.AF_INET, (PUBLIC_IP, 443), "connect")
        with self.assertRaises(egress_guard.EgressBlocked):
            egress_guard._check(socket.AF_INET, ("198.51.100.7", 443),
                                "connect")

    def test_sovereign_blocks_a_host_not_on_the_list(self):
        self.sovereign([LISTED])
        s = self.session("readwrite", allow=[LISTED])
        with self.assertRaises(web_tools.WebBlocked):
            s.submit("https://other.example.com/form", {"a": "b"})
        with self.assertRaises(egress_guard.EgressBlocked):
            socket.getaddrinfo("other.example.com", 443)
        self.assertEqual(s.opener.sent, [])

    def test_sovereign_with_an_empty_allowlist_blocks_everything(self):
        self.sovereign([])
        s = self.session("read", allow=[])
        with self.assertRaises(web_tools.WebBlocked) as ctx:
            s.fetch("https://%s/" % LISTED)
        self.assertIn("allow_domains is empty", str(ctx.exception))
        with self.assertRaises(egress_guard.EgressBlocked):
            socket.getaddrinfo(LISTED, 443)
        self.assertEqual(s.opener.sent, [])
        ok, _ = egress_guard._permitted(socket.AF_INET, ("127.0.0.1", 11434),
                                        egress_guard.SCOPE_ALLOWLIST)
        self.assertTrue(ok)

    def test_sovereign_keyword_gate_still_blocks_protected_terms(self):
        self.sovereign([LISTED])
        s = self.session("readwrite", allow=[LISTED])
        term = self.cfg.groups[0]["terms"][0]
        with self.assertRaises(web_tools.WebBlocked) as ctx:
            s.submit("https://%s/v1/notes" % LISTED,
                     {"note": "details of %s" % term})
        self.assertIn("protected terms", str(ctx.exception))
        self.assertEqual(s.opener.sent, [])

    def test_sovereign_method_classes_still_apply(self):
        self.sovereign([LISTED])
        s = self.session("read", allow=[LISTED])
        with self.assertRaises(web_tools.WebBlocked):
            s.submit("https://%s/v1/items" % LISTED, {"a": "b"})
        self.assertEqual(s.opener.sent, [])

    def test_a_sealed_thread_stays_loopback_only_under_sovereign(self):
        self.sovereign([LISTED])
        with egress_guard.sealed_thread("Internet access is "
                                        "no-external-network-io."):
            self.assertTrue(egress_guard.is_sealed())
            with self.assertRaises(egress_guard.EgressBlocked):
                socket.getaddrinfo(LISTED, 443)


# ---------------------------------------------------------------------------
# The app: effective internet access and posture changes
# ---------------------------------------------------------------------------

class AppPostureTests(_Base):

    def setUp(self):
        super().setUp()
        from ai_paladin.server import app
        self.app = app
        self.app_patches = [mock.patch.object(app, "CFG", self.cfg),
                            mock.patch.object(app.bus, "notify")]
        for p in self.app_patches:
            p.start()
        with app._posture_lock:
            self._was = app._posture["mode"]
            app._posture["mode"] = None
        with app._onprem_lock:
            self._net = app._onprem["internet"]
            app._onprem["internet"] = "readwrite"

    def tearDown(self):
        with self.app._posture_lock:
            self.app._posture["mode"] = self._was
        with self.app._onprem_lock:
            self.app._onprem["internet"] = self._net
        for p in self.app_patches:
            p.stop()
        super().tearDown()

    def with_allow(self, allow):
        self.cfg.policy["internet_access"]["allow_domains"] = allow

    def test_off_grid_forces_internet_off(self):
        self.app.set_posture("off-grid", actor="test")
        net = self.app.effective_internet()
        self.assertEqual(net["mode"], "off")
        self.assertIn("off-grid", net["why"])

    def test_sovereign_honours_the_chosen_internet_mode(self):
        self.with_allow([LISTED])
        st = self.app.set_posture("sovereign", actor="test")
        self.assertTrue(st["bigai_blocked"])
        self.assertFalse(st["sealed"])
        self.assertEqual(st["guard"]["allow"], [LISTED])
        net = self.app.effective_internet()
        self.assertEqual(net["mode"], "readwrite")
        self.assertIn("POST", net["methods"])
        self.assertEqual(net["allow_domains"], [LISTED])
        # A protected-IP task is still lowered to read-only.
        self.assertEqual(self.app.effective_internet(protected=True)["mode"],
                         "read")

    def test_sovereign_with_an_empty_allowlist_runs_internet_off(self):
        self.with_allow([])
        self.app.set_posture("sovereign", actor="test")
        net = self.app.effective_internet()
        self.assertEqual(net["mode"], "off")
        self.assertIn("allow_domains", net["why"])

    def test_leaving_sovereign_disarms_and_off_grid_reseals(self):
        self.with_allow([LISTED])
        self.app.set_posture("sovereign", actor="test")
        self.app.set_posture("off-grid", actor="test")
        self.assertTrue(egress_guard.is_sealed())
        self.app.set_posture("slow", actor="test")
        self.assertFalse(egress_guard.is_armed())

    # Decision (Rob, 2026-11-30): sovereign does not block setup or model
    # downloads; off-grid still does. These use the real guard.
    def test_sovereign_armed_may_download_and_off_grid_may_not(self):
        from ai_paladin import setup_cmd
        from ai_paladin.server import setup_flow
        self.with_allow([LISTED])
        with mock.patch.object(setup_cmd, "sealed_by_policy", lambda p: None):
            self.app.set_posture("sovereign", actor="test")
            self.assertTrue(egress_guard.is_armed())
            self.assertFalse(egress_guard.is_sealed())
            self.assertEqual(setup_flow.sealed(), "")
            # The guard is not widened: the router's own download host is
            # still judged by the allowlist, and the page is told.
            self.assertIn("allow_domains", setup_flow.guard_note())
            self.app.set_posture("off-grid", actor="test")
            self.assertTrue(egress_guard.is_sealed())
            self.assertIn("off-grid", setup_flow.sealed())

    def test_sovereign_pinned_may_download_and_off_grid_pinned_may_not(self):
        from ai_paladin import setup_cmd
        policy = shipped_policy()
        for lock, want in (("sovereign", None), ("off-grid", "off-grid")):
            with self.subTest(lock=lock):
                pinned = dict(policy, defaults=dict(policy["defaults"],
                                                    lock_mode=lock))
                self.assertEqual(setup_cmd.sealed_by_policy(pinned), want)

    def test_posture_state_reports_the_order(self):
        self.assertEqual(self.app.posture_state()["order"],
                         list(postures.ORDER))


# ---------------------------------------------------------------------------
# policy.local.yaml: narrow only
# ---------------------------------------------------------------------------

class LocalOverrideTests(unittest.TestCase):

    def setUp(self):
        self.policy = shipped_policy()       # defaults.mode slow, no lock

    def narrowed(self, local):
        return postures.apply_local(self.policy, local)

    def widens(self, local, base=None):
        with self.assertRaises(postures.OverrideError):
            postures.apply_local(base or self.policy, local)

    def test_a_stricter_pin_is_applied(self):
        out, changes = self.narrowed({"lock_mode": "sovereign"})
        self.assertEqual(out["defaults"]["lock_mode"], "sovereign")
        self.assertEqual(out["defaults"]["mode"], "sovereign")
        self.assertTrue(changes)
        out, _ = self.narrowed({"default_mode": "off-grid"})
        self.assertEqual(out["defaults"]["mode"], "off-grid")

    def test_a_looser_posture_is_refused(self):
        self.widens({"lock_mode": "fast"})          # default is slow
        self.widens({"default_mode": "superfast"})
        pinned = dict(self.policy, defaults={"mode": "off-grid",
                                             "lock_mode": "off-grid"})
        self.widens({"lock_mode": "sovereign"}, pinned)
        self.widens({"default_mode": "slow"}, pinned)
        self.widens({"lock_mode": "no-such-posture"})

    def test_internet_access_can_only_narrow(self):
        out, _ = self.narrowed({"internet_access": {"lock": "off"}})
        self.assertEqual(out["internet_access"]["lock"], "off")
        self.assertEqual(out["internet_access"]["default"], "off")
        self.widens({"internet_access": {"default": "readwrite"}})  # default read
        self.widens({"internet_access": {"lock": "readwrite"}})
        self.widens({"internet_access": {"default": "everything"}})

    def test_allow_domains_is_a_filter_never_a_widening(self):
        out, _ = self.narrowed({"internet_access":
                                {"allow_domains": ["docs.example.com"]}})
        ia = out["internet_access"]
        self.assertEqual(ia["allow_domains"], [])            # unchanged
        self.assertEqual(ia["allow_domains_local"], ["docs.example.com"])
        base = shipped_policy()
        base["internet_access"]["allow_domains"] = ["example.com"]
        out, _ = postures.apply_local(base, {"internet_access": {
            "allow_domains": ["docs.example.com"]}})
        self.assertEqual(out["internet_access"]["allow_domains_local"],
                         ["docs.example.com"])
        self.widens({"internet_access": {"allow_domains": ["example.org"]}},
                    base)

    def test_a_local_list_does_not_open_sovereign_with_an_empty_list(self):
        out, _ = self.narrowed({"internet_access":
                                {"allow_domains": [LISTED]}})
        ia = out["internet_access"]
        self.assertFalse(egress_guard.host_allowed(
            LISTED, postures.norm_domains(ia.get("allow_domains")),
            ia.get("allow_domains_local")))

    def test_limits_only_go_down(self):
        out, _ = self.narrowed({"internet_access":
                                {"limits": {"max_calls_per_task": 2}}})
        self.assertEqual(out["internet_access"]["limits"]["max_calls_per_task"],
                         2)
        self.widens({"internet_access": {"limits": {"max_calls_per_task": 99}}})
        self.widens({"internet_access": {"limits": {"brand_new": 1}}})

    def test_unknown_keys_are_refused(self):
        self.widens({"modes": []})
        self.widens({"model_origin": {"restrict": False}})
        self.widens({"internet_access": {"modes": []}})
        self.widens(["not", "a", "mapping"])

    def test_the_input_is_not_modified(self):
        before = yaml.safe_dump(self.policy)
        self.narrowed({"lock_mode": "off-grid"})
        self.assertEqual(yaml.safe_dump(self.policy), before)

    def test_config_reads_policy_local_from_the_settings_folder(self):
        d = tempfile.mkdtemp(prefix="ai-paladin-cfg-")
        try:
            with open(os.path.join(d, postures.LOCAL_FILE), "w") as fh:
                fh.write("lock_mode: off-grid\n")
            with mock.patch.object(paths, "CONFIG_DIR", d):
                cfg = Config()
            self.assertEqual(cfg.policy["defaults"]["lock_mode"], "off-grid")
            self.assertEqual(cfg.report["postures"]["local"],
                             os.path.join(d, postures.LOCAL_FILE))
            with open(os.path.join(d, postures.LOCAL_FILE), "w") as fh:
                fh.write("default_mode: superfast\n")
            with mock.patch.object(paths, "CONFIG_DIR", d):
                with self.assertRaises(postures.OverrideError):
                    Config()
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_the_example_is_valid_and_has_placeholders_only(self):
        import re
        path = paths.shipped("router", "policy.local.example.yaml")
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        local = yaml.safe_load(text)
        postures.apply_local(self.policy, local)
        for host in local["internet_access"]["allow_domains"]:
            self.assertTrue(host.endswith((".example.com", ".example.org")),
                            host)
        for ip in re.findall(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", text):
            self.assertTrue(ip.startswith(("192.0.2.", "198.51.100.")), ip)

    def test_the_real_override_is_gitignored(self):
        with open(os.path.join(os.path.dirname(_ROOT), ".gitignore")) as fh:
            ignored = fh.read().split()
        self.assertIn("policy.local.yaml", ignored)


# ---------------------------------------------------------------------------
# Migration: a pre-v0.5.0 sovereign becomes off-grid
# ---------------------------------------------------------------------------

OLD_POLICY = """
version: 1
modes:
  - id: sovereign
    name: sovereign - Nothing leaves this machine
    seal_egress: true
    on_keyword_match: onprem
    on_no_match: onprem
  - id: slow
    on_no_match: onprem
  - id: fast
    on_no_match: bigai
defaults:
  mode: slow
  lock_mode: sovereign
internet_access:
  default: read
  modes: []
"""


class MigrationTests(unittest.TestCase):

    def test_lock_mode_sovereign_migrates_to_off_grid(self):
        policy, notes = postures.migrate(yaml.safe_load(OLD_POLICY))
        self.assertTrue(notes)
        self.assertEqual(policy["defaults"]["lock_mode"], "off-grid")
        modes = {m["id"]: m for m in policy["modes"]}
        self.assertNotIn("sovereign", modes)
        self.assertTrue(modes["off-grid"]["seal_egress"])
        self.assertIn("off-grid", modes["off-grid"]["name"])

    def test_default_mode_sovereign_migrates_too(self):
        old = yaml.safe_load(OLD_POLICY)
        old["defaults"] = {"mode": "sovereign"}
        policy, _ = postures.migrate(old)
        self.assertEqual(policy["defaults"]["mode"], "off-grid")

    def test_schema_2_sovereign_is_an_explicit_choice(self):
        new = shipped_policy()
        new["defaults"]["lock_mode"] = "sovereign"
        policy, notes = postures.migrate(new)
        self.assertEqual(notes, [])
        self.assertEqual(policy["defaults"]["lock_mode"], "sovereign")

    def test_a_request_for_sovereign_on_a_migrated_node_gets_off_grid(self):
        policy, _ = postures.migrate(yaml.safe_load(OLD_POLICY))
        modes = {m["id"]: m for m in policy["modes"]}
        self.assertEqual(postures.resolve("sovereign", modes), "off-grid")
        self.assertEqual(postures.resolve("slow", modes), "slow")

    def test_a_users_old_policy_file_is_migrated_and_audited(self):
        d = tempfile.mkdtemp(prefix="ai-paladin-cfg-")
        try:
            with open(os.path.join(d, "policy.yaml"), "w") as fh:
                fh.write(OLD_POLICY)
            with mock.patch.object(paths, "CONFIG_DIR", d):
                cfg = Config()
            self.assertEqual(cfg.policy["defaults"]["lock_mode"], "off-grid")
            self.assertTrue(cfg.modes["off-grid"]["seal_egress"])
            self.assertTrue(cfg.report["postures"]["migrated"])
            # The file itself is not rewritten.
            with open(os.path.join(d, "policy.yaml")) as fh:
                self.assertIn("lock_mode: sovereign", fh.read())
            from ai_paladin.server import app
            with mock.patch.object(app, "CFG", cfg), \
                    mock.patch.object(app.bus, "notify") as notify:
                self.assertEqual(app.locked_mode(), "off-grid")
                lines = app.report_postures(cfg.report["postures"])
            self.assertTrue(any(l.startswith("MIGRATED") for l in lines))
            topics = [c.args[0] for c in notify.call_args_list]
            self.assertIn("posture.migrated", topics)
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
