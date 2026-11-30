"""
`ai-paladin setup`, the user-level Ollama install, and the Ollama process.

Run from ai-paladin/:  python3 -m unittest tests.test_setup_ollama -v

No network and no real Ollama: downloads, unpacking and processes are stood
in for.
"""

import hashlib
import io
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

from ai_paladin import config_layers, setup_cmd             # noqa: E402
from ai_paladin.hook import Refused, evaluate               # noqa: E402
from ai_paladin.nodes import ollama_service                 # noqa: E402
from ai_paladin.security import monitors                    # noqa: E402

ARCHIVE = b"pretend this is ollama" * 1000
NAME = "ollama-linux-amd64.tar.zst"


class FakeResponse(io.BytesIO):
    def __init__(self, data):
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data))}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def opener(sums_digest=None, archive=ARCHIVE, log=None):
    digest = sums_digest or hashlib.sha256(archive).hexdigest()

    def _open(url, timeout=60.0):
        if log is not None:
            log.append(url)
        if url.endswith("sha256sum.txt"):
            return FakeResponse(("%s  ./%s\n%s  ./other.tgz\n"
                                 % (digest, NAME, "0" * 64)).encode())
        return FakeResponse(archive)
    return _open


def fake_unpack(archive, target):
    os.makedirs(os.path.join(target, "bin"))
    with open(os.path.join(target, "bin", "ollama"), "w") as fh:
        fh.write("#!/bin/sh\n")


class InstallTests(unittest.TestCase):

    def setUp(self):
        self.target = os.path.join(tempfile.mkdtemp(prefix="ai-paladin-oll-"),
                                   "ollama")
        self.out = io.StringIO()

    def tearDown(self):
        shutil.rmtree(os.path.dirname(self.target), ignore_errors=True)

    def console(self, **kw):
        return setup_cmd.Console(stream=self.out, **kw)

    def run_install(self, console, **kw):
        with mock.patch.object(setup_cmd, "remote_size", lambda *a: len(ARCHIVE)):
            return setup_cmd.install_ollama(self.target, console,
                                            unpack=fake_unpack,
                                            machine="x86_64", **kw)

    def test_installs_for_this_user_after_a_yes(self):
        urls = []
        ok = self.run_install(self.console(assume_yes=True),
                              opener=opener(log=urls))
        self.assertTrue(ok)
        self.assertTrue(os.path.isfile(os.path.join(self.target, "bin", "ollama")))
        text = self.out.getvalue()
        self.assertIn("no sudo", text)
        self.assertIn("Checksum matches", text)
        self.assertTrue(all(u.startswith("https://github.com/ollama/ollama/")
                            for u in urls), urls)
        # the downloaded archive is not left behind
        self.assertEqual(sorted(os.listdir(self.target)), ["bin"])

    def test_nothing_is_fetched_without_a_yes(self):
        urls = []
        # not a terminal and no --yes: the answer is no
        with mock.patch.object(sys, "stdin", io.StringIO()):
            ok = self.run_install(self.console(), opener=opener(log=urls))
        self.assertFalse(ok)
        self.assertEqual(urls, [])
        self.assertFalse(os.path.exists(self.target))
        self.assertIn("administrator", self.out.getvalue())

    def test_dry_run_fetches_nothing(self):
        urls = []
        ok = self.run_install(self.console(dry_run=True, assume_yes=True),
                              opener=opener(log=urls))
        self.assertFalse(ok)
        self.assertEqual(urls, [])
        self.assertIn("would ask", self.out.getvalue())

    def test_checksum_mismatch_installs_nothing(self):
        ok = self.run_install(self.console(assume_yes=True),
                              opener=opener(sums_digest="a" * 64))
        self.assertFalse(ok)
        self.assertIn("CHECKSUM MISMATCH", self.out.getvalue())
        self.assertFalse(os.path.exists(os.path.join(self.target, "bin")))

    def test_archive_missing_from_the_checksum_list_installs_nothing(self):
        def _open(url, timeout=60.0):
            return FakeResponse(b"deadbeef  ./something-else\n")
        ok = self.run_install(self.console(assume_yes=True), opener=_open)
        self.assertFalse(ok)
        self.assertIn("not listed", self.out.getvalue())

    def test_unknown_processor_is_said_plainly(self):
        ok = setup_cmd.install_ollama(self.target, self.console(assume_yes=True),
                                      unpack=fake_unpack, machine="riscv64")
        self.assertFalse(ok)
        self.assertIn("riscv64", self.out.getvalue())

    def test_missing_zstd_is_explained_before_any_download(self):
        urls = []
        with mock.patch.object(setup_cmd, "can_unpack", lambda: False):
            ok = setup_cmd.install_ollama(self.target,
                                          self.console(assume_yes=True),
                                          opener=opener(log=urls),
                                          machine="x86_64")
        self.assertFalse(ok)
        self.assertEqual(urls, [])
        self.assertIn("zstd", self.out.getvalue())

    def test_sealed_node_is_detected_from_policy(self):
        # A pre-v0.5.0 policy (no posture_schema): its sealed 'sovereign'
        # is read as 'off-grid', and still downloads nothing.
        modes = [{"id": "sovereign", "seal_egress": True}, {"id": "slow"}]
        self.assertEqual(setup_cmd.sealed_by_policy(
            {"defaults": {"lock_mode": "sovereign"}, "modes": modes}), "off-grid")
        self.assertIsNone(setup_cmd.sealed_by_policy(
            {"defaults": {"lock_mode": "slow"}, "modes": modes}))
        self.assertIsNone(setup_cmd.sealed_by_policy({"modes": modes}))

    def test_v050_postures_both_download_nothing(self):
        modes = [{"id": "off-grid", "seal_egress": True},
                 {"id": "sovereign", "block_bigai": True}, {"id": "slow"}]
        for lock in ("off-grid", "sovereign"):
            with self.subTest(lock=lock):
                self.assertEqual(setup_cmd.sealed_by_policy(
                    {"posture_schema": 2, "defaults": {"lock_mode": lock},
                     "modes": modes}), lock)
        self.assertIsNone(setup_cmd.sealed_by_policy(
            {"posture_schema": 2, "defaults": {"lock_mode": "slow"},
             "modes": modes}))


class OllamaServiceTests(unittest.TestCase):

    def test_serve_env_is_loopback_and_sets_the_cache_type(self):
        env = ollama_service.serve_env("q8_0", base={"PATH": "/bin"})
        self.assertEqual(env["OLLAMA_HOST"], "127.0.0.1:11434")
        self.assertEqual(env["OLLAMA_KV_CACHE_TYPE"], "q8_0")
        self.assertEqual(env["OLLAMA_FLASH_ATTENTION"], "1")
        env = ollama_service.serve_env("f16", base={"OLLAMA_KV_CACHE_TYPE": "q4_0"})
        self.assertNotIn("OLLAMA_KV_CACHE_TYPE", env)

    def test_never_starts_beside_a_system_service(self):
        self.assertIsNone(ollama_service.startable(
            {"service_loaded": True, "binary": "/usr/local/bin/ollama"}))
        self.assertEqual(ollama_service.startable(
            {"service_loaded": False, "managed_binary": "/h/ollama",
             "binary": "/usr/bin/ollama"}), "/h/ollama")
        self.assertIsNone(ollama_service.startable({"service_loaded": False}))

    def proc_tree(self, argv, environ):
        root = tempfile.mkdtemp(prefix="ai-paladin-proc-")
        self.addCleanup(shutil.rmtree, root, True)
        os.makedirs(os.path.join(root, "4242"))
        os.makedirs(os.path.join(root, "self"))
        with open(os.path.join(root, "4242", "cmdline"), "wb") as fh:
            fh.write(b"\0".join(a.encode() for a in argv) + b"\0")
        with open(os.path.join(root, "4242", "environ"), "wb") as fh:
            fh.write(b"\0".join(e.encode() for e in environ) + b"\0")
        return root

    def test_cache_type_is_read_from_the_running_process(self):
        root = self.proc_tree(["/usr/local/bin/ollama", "serve"],
                              ["PATH=/bin", "OLLAMA_KV_CACHE_TYPE=q4_0"])
        got = ollama_service.kv_in_force({}, proc_root=root)
        self.assertEqual(got["type"], "q4_0")
        self.assertIn("process", got["source"])
        root = self.proc_tree(["/usr/local/bin/ollama", "serve"], ["PATH=/bin"])
        self.assertEqual(ollama_service.kv_in_force({}, root)["type"], "f16")

    def test_cache_type_falls_back_to_the_service_settings(self):
        root = self.proc_tree(["/bin/bash"], [])
        got = ollama_service.kv_in_force(
            {"service_active": True,
             "service_env": {"OLLAMA_KV_CACHE_TYPE": "q8_0"}}, root)
        self.assertEqual(got["type"], "q8_0")
        self.assertIn("systemctl", got["source"])

    def test_unknown_is_reported_as_unknown(self):
        root = self.proc_tree(["/bin/bash"], [])
        self.assertEqual(ollama_service.kv_in_force({}, root)["type"], "unknown")

    def test_system_service_setting_needs_sudo_and_is_never_applied(self):
        how = ollama_service.how_to_apply("q8_0", {"service_loaded": True})
        self.assertTrue(how["needs_sudo"])
        self.assertFalse(how["automatic"])
        self.assertTrue(any("OLLAMA_KV_CACHE_TYPE=q8_0" in c
                            for c in how["commands"]))
        self.assertFalse(ollama_service.restart("q8_0"))   # not ours

    def test_start_gives_up_on_a_binary_that_cannot_run(self):
        def popen(*a, **k):
            raise OSError("no such file")
        self.assertFalse(ollama_service.start("/nope/ollama", popen=popen))
        self.assertFalse(ollama_service.ours())


class HookTests(unittest.TestCase):
    """An agent does not start a download; a person does."""

    def test_agent_cannot_run_setup_or_pull_a_model(self):
        cmds = config_layers.load_whole("commands.yaml")[0]
        pkgs = config_layers.load_whole("packages.yaml")[0]
        cred = monitors.credential_globs()
        ws = os.path.realpath(tempfile.mkdtemp(prefix="ai-paladin-ws-"))
        with mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": ws}):
            for cmd in ("ai-paladin setup --yes", "ollama pull qwen3:0.6b",
                        "cd /tmp && ai-paladin  setup"):
                with self.assertRaises(Refused, msg=cmd):
                    evaluate({"tool_name": "Bash",
                              "tool_input": {"command": cmd},
                              "session_id": "s-setup", "cwd": ws},
                             cmds, pkgs, cred)


if __name__ == "__main__":
    unittest.main()
