"""
The setup window: when it opens, how, and the confirmed Ollama install
behind it.

Run from ai-paladin/:  python3 -m unittest tests.test_setup_window -v

No network, no browser, no Ollama: all stood in for.
"""

import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
os.environ.setdefault("AI_PALADIN_LOG_DIR",
                      tempfile.mkdtemp(prefix="ai-paladin-test-"))

from ai_paladin import cli, paths, setup_cmd                # noqa: E402
from ai_paladin.nodes import bots                           # noqa: E402
from ai_paladin.security import egress_guard                # noqa: E402
from ai_paladin.server import api_guard, app, setup_flow, window  # noqa: E402

HW_NONE = {"cpu": {"usable_threads": 8}, "ram": {"total_gb": 32.0},
           "usable_vram_gb": 0.0, "gpus": [],
           "disk": {"free_gb": 200.0, "path": "/models"},
           "ollama": {"mode": "none", "answering": False}}


class WindowTests(unittest.TestCase):

    def test_app_window_uses_its_own_profile_and_app_mode(self):
        calls = []
        env = {"DISPLAY": ":0", "XDG_STATE_HOME": tempfile.mkdtemp()}
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch.object(window, "is_wsl", lambda env=None: False), \
                mock.patch.dict(os.environ, {"AI_PALADIN_NO_WINDOW": ""}):
            how = window.open_window(
                "http://127.0.0.1:8722/setup",
                which=lambda n: "/usr/bin/chromium" if n == "chromium" else None,
                popen=lambda cmd, **kw: calls.append(cmd),
                fallback=lambda url: self.fail("no fallback expected"))
        self.assertEqual(how, "app")
        cmd = calls[0]
        self.assertEqual(cmd[0], "/usr/bin/chromium")
        self.assertIn("--app=http://127.0.0.1:8722/setup", cmd)
        profile = [a for a in cmd if a.startswith("--user-data-dir=")][0]
        self.assertTrue(profile.endswith(os.path.join("ai-paladin", "window-profile")))
        self.assertTrue(profile.startswith("--user-data-dir=" + env["XDG_STATE_HOME"]))
        shutil.rmtree(env["XDG_STATE_HOME"], ignore_errors=True)

    def test_profile_is_never_in_the_log_folder(self):
        # --demo points the log folder into the repo; the profile must not.
        self.assertNotIn(paths.LOG_DIR, window.profile_dir())

    def test_without_an_app_browser_it_opens_a_tab(self):
        with mock.patch.dict(os.environ, {"DISPLAY": ":0",
                                          "AI_PALADIN_NO_WINDOW": ""}), \
                mock.patch.object(window, "is_wsl", lambda env=None: False):
            how = window.open_window("http://x/setup", which=lambda n: None,
                                     popen=lambda *a, **k: self.fail("no popen"),
                                     fallback=lambda url: True)
        self.assertEqual(how, "tab")

    def test_wsl_without_a_display_uses_the_windows_browser(self):
        calls = []
        env = {"DISPLAY": "", "WAYLAND_DISPLAY": "", "WSL_DISTRO_NAME": "Ubuntu",
               "AI_PALADIN_NO_WINDOW": ""}
        with mock.patch.dict(os.environ, env):
            self.assertEqual(window.setup_url(8722), "http://localhost:8722/setup")
            how = window.open_window(
                window.setup_url(8722),
                which=lambda n: "/mnt/c/Windows/explorer.exe"
                if n == "explorer.exe" else None,
                popen=lambda cmd, **kw: calls.append(cmd),
                fallback=lambda url: self.fail("no fallback expected"))
        self.assertEqual(how, "tab")
        self.assertEqual(calls, [["/mnt/c/Windows/explorer.exe",
                                  "http://localhost:8722/setup"]])

    def test_wsl_with_no_way_to_reach_windows_has_no_screen(self):
        env = {"DISPLAY": "", "WAYLAND_DISPLAY": "", "WSL_DISTRO_NAME": "Ubuntu"}
        if sys.platform.startswith("linux"):
            self.assertFalse(window.has_screen(env, which=lambda n: None))
            self.assertTrue(window.has_screen(
                env, which=lambda n: "/usr/bin/wslview" if n == "wslview" else None))

    def test_outside_wsl_the_address_is_the_loopback_literal(self):
        with mock.patch.object(window, "is_wsl", lambda env=None: False):
            self.assertEqual(window.setup_url(8722), "http://127.0.0.1:8722/setup")

    def test_no_screen_or_switched_off_opens_nothing(self):
        never = lambda *a, **k: self.fail("must not open")
        with mock.patch.dict(os.environ, {"DISPLAY": "", "WAYLAND_DISPLAY": "",
                                          "AI_PALADIN_NO_WINDOW": ""}), \
                mock.patch.object(window, "is_wsl", lambda env=None: False):
            if sys.platform.startswith("linux"):
                self.assertEqual(window.open_window("u", which=never, popen=never,
                                                    fallback=never), "")
        with mock.patch.dict(os.environ, {"DISPLAY": ":0",
                                          "AI_PALADIN_NO_WINDOW": "1"}):
            self.assertEqual(window.open_window("u", which=never, popen=never,
                                                fallback=never), "")


class BootWindowTests(unittest.TestCase):

    def test_off_never_opens(self):
        self.assertEqual(app.open_setup_window(
            "off", opener=lambda u: self.fail("opened")), "")

    def test_auto_opens_only_when_something_is_missing(self):
        with mock.patch.object(setup_flow, "needs", lambda: []):
            self.assertEqual(app.open_setup_window(
                "auto", opener=lambda u: self.fail("opened")), "")
        opened = []
        with mock.patch.object(setup_flow, "needs",
                               lambda: ["Ollama is not installed"]):
            app.open_setup_window("auto", opener=lambda u: opened.append(u) or "app")
        self.assertEqual(opened, [window.setup_url(app.PORT)])

    def test_setup_always_opens(self):
        opened = []
        with mock.patch.object(setup_flow, "needs", lambda: self.fail("not asked")):
            app.open_setup_window("setup", opener=lambda u: opened.append(u) or "tab")
        self.assertEqual(len(opened), 1)


class CliTests(unittest.TestCase):

    def test_terminal_options_keep_the_terminal_setup(self):
        for flag in ("--terminal", "--dry-run", "--yes", "--no-models"):
            self.assertIsNone(cli._setup_window([flag], False))

    def test_no_screen_falls_back_to_the_terminal(self):
        with mock.patch.object(window, "has_screen", lambda *a, **k: False), \
                mock.patch.object(window, "disabled", lambda: False):
            self.assertIsNone(cli._setup_window([], False))


class InstallTests(unittest.TestCase):
    hw = HW_NONE

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ai-paladin-cfg-")
        self.patches = [
            mock.patch.object(paths, "CONFIG_DIR", self.dir),
            mock.patch.object(bots, "hardware", lambda: self.hw),
            mock.patch.object(setup_cmd, "can_unpack", lambda: True),
            mock.patch.object(setup_cmd, "remote_size", lambda url, opener=None: None),
            mock.patch.object(setup_cmd, "archive_name",
                              lambda machine=None: "ollama-linux-amd64.tar.zst"),
            mock.patch.object(egress_guard, "is_armed", lambda: False),
        ]
        for p in self.patches:
            p.start()
        bots.forget()
        setup_flow._job.update(state="idle", lines=[], ok=None)

    def tearDown(self):
        for p in self.patches:
            p.stop()
        bots.forget()
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_needs_a_confirmation_bound_to_this_install(self):
        with self.assertRaises(api_guard.ConfirmationRequired) as ctx:
            setup_flow.install({}, "test", start=False)
        self.assertIn("for this user", str(ctx.exception))
        self.assertIn("No sudo", str(ctx.exception))
        # A challenge issued for something else does not unlock it.
        other = api_guard.CONFIRMATIONS.issue(json.dumps({"pull": "x"}))
        with self.assertRaises(api_guard.ConfirmationRequired):
            setup_flow.install({"confirm": other}, "test", start=False)
        # ... and the right one works once.
        with self.assertRaises(api_guard.ConfirmationRequired) as ctx:
            setup_flow.install({}, "test", start=False)
        job = setup_flow.install({"confirm": ctx.exception.challenge}, "test",
                                 start=False)
        self.assertEqual(job["state"], "running")
        with self.assertRaises(ValueError):
            setup_flow.install({"confirm": ctx.exception.challenge}, "test",
                               start=False)

    def test_refused_when_off_grid_is_armed(self):
        with mock.patch.object(egress_guard, "is_sealed", lambda: True):
            with self.assertRaises(PermissionError) as ctx:
                setup_flow.install({}, "test", start=False)
        self.assertIn("off-grid", str(ctx.exception))

    def test_refused_when_pinned_off_grid_in_policy(self):
        with mock.patch.object(setup_cmd, "sealed_by_policy", lambda p: "off-grid"):
            with self.assertRaises(PermissionError):
                setup_flow.install({}, "test", start=False)

    def test_sovereign_armed_does_not_refuse_the_install(self):
        # Armed with the allowlist scope: not sealed. The install gets as
        # far as asking for its confirmation.
        with mock.patch.object(egress_guard, "is_armed", lambda: True), \
                mock.patch.object(egress_guard, "is_sealed", lambda: False):
            self.assertEqual(setup_flow.sealed(), "")
            with self.assertRaises(api_guard.ConfirmationRequired):
                setup_flow.install({}, "test", start=False)

    def test_sovereign_says_when_the_guard_will_stop_the_ollama_download(self):
        # The guard is not widened for setup; the page is told what it
        # will do.
        with mock.patch.object(egress_guard, "allowlist",
                               lambda: (["docs.example.com"], None)):
            note = setup_flow.guard_note()
        self.assertIn("github.com", note)
        self.assertIn("allow_domains", note)
        with mock.patch.object(egress_guard, "allowlist",
                               lambda: (["github.com"], None)):
            self.assertEqual(setup_flow.guard_note(), "")
        with mock.patch.object(egress_guard, "allowlist", lambda: None):
            self.assertEqual(setup_flow.guard_note(), "")

    def test_refused_when_already_installed(self):
        self.hw = dict(HW_NONE, ollama={"mode": "system-service",
                                        "answering": False})
        with self.assertRaises(ValueError):
            setup_flow.install({}, "test", start=False)

    def test_refused_without_zstd(self):
        with mock.patch.object(setup_cmd, "can_unpack", lambda: False):
            with self.assertRaises(ValueError) as ctx:
                setup_flow.install({}, "test", start=False)
        self.assertIn("zstd", str(ctx.exception))

    def test_run_records_progress_and_starts_ollama(self):
        def installer(target, console):
            console.say("Downloading ...")
            console.say("Installed: %s/bin/ollama" % target)
            return True
        with mock.patch("ai_paladin.nodes.ollama_service.startable",
                        lambda o: "/x/bin/ollama"):
            setup_flow._run("/x", installer=installer,
                            starter=lambda binary, kv: True)
        self.assertEqual(setup_flow._job["state"], "done")
        self.assertTrue(setup_flow._job["ok"])
        self.assertIn("Ollama is answering.", setup_flow._job["lines"])

    def test_a_failed_install_finishes_the_job(self):
        def installer(target, console):
            raise OSError("disk full")
        setup_flow._run("/x", installer=installer)
        self.assertEqual(setup_flow._job["state"], "done")
        self.assertFalse(setup_flow._job["ok"])

    def test_start_refuses_a_system_service(self):
        self.hw = dict(HW_NONE, ollama={"mode": "system-service",
                                        "answering": False})
        with mock.patch("ai_paladin.nodes.ollama_service.answering", lambda: False):
            with self.assertRaises(ValueError) as ctx:
                setup_flow.start_ollama("test")
        self.assertIn("administrator", str(ctx.exception))


class PageTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        cls.port = cls.httpd.server_address[1]
        cls._old_port, app.PORT = app.PORT, cls.port
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        app.PORT = cls._old_port

    def req(self, method, path, body=None, token=True):
        h = {"Host": "127.0.0.1:%d" % self.port}
        if body is not None:
            h["Content-Type"] = "application/json"
        if token:
            h["X-AI-Paladin-Token"] = api_guard.TOKEN
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request(method, path, body=None if body is None else json.dumps(body),
                  headers=h)
        r = c.getresponse()
        raw = r.read().decode("utf-8")
        c.close()
        return r.status, raw

    def test_setup_page_carries_the_token(self):
        st, html = self.req("GET", "/setup", token=False)
        self.assertEqual(st, 200)
        self.assertIn('name="ai-paladin-token" content="%s"' % api_guard.TOKEN, html)
        self.assertIn("/api/setup/ollama", html)

    def test_install_needs_the_token(self):
        st, _ = self.req("POST", "/api/setup/ollama", {}, token=False)
        self.assertEqual(st, 403)

    def test_page_never_sends_a_confirmation_it_was_not_given(self):
        with open(os.path.join(_ROOT, "ui", "demo", "setup.html"),
                  encoding="utf-8") as fh:
            html = fh.read()
        self.assertNotIn("confirm: true", html)
        self.assertIn("confirm: st.confirm_challenge", html)


if __name__ == "__main__":
    unittest.main()
