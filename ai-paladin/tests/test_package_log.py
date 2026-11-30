"""
The package log (v0.5.0): the install-command parser, the dependency-file
reader, reading a version back from disk, packages.jsonl, and the hook
writing to it without changing what it decides.

Run from ai-paladin/:  python3 -m unittest tests.test_package_log -v

Nothing here runs a package manager or reaches the network.
"""

import json
import os
import sys
import tempfile
import unittest
from unittest import mock

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
os.environ.setdefault("AI_PALADIN_LOG_DIR",
                      tempfile.mkdtemp(prefix="ai-paladin-test-"))

from ai_paladin import hook                                  # noqa: E402
from ai_paladin.bus import packages                          # noqa: E402
from ai_paladin.security import installed, manifests         # noqa: E402
from ai_paladin.security import package_commands as pc       # noqa: E402


def found(command):
    """[(manager, ecosystem, name, version, spec)] for packages, and
    ("manifest" | "source", manager, value) for the rest."""
    out = []
    for f in pc.find(command, env={}, cwd="/nonexistent"):
        if f["kind"] == "package":
            out.append((f["manager"], f["ecosystem"], f["name"], f["version"],
                        f["spec"]))
        else:
            out.append((f["kind"], f["manager"], f.get("path") or f["source"]))
    return out


class ParserTests(unittest.TestCase):

    def test_every_manager(self):
        cases = {
            "pip install requests==2.32.3":
                [("pip", "PyPI", "requests", "2.32.3", None)],
            "pip3 install flask":
                [("pip", "PyPI", "flask", None, None)],
            "python3 -m pip install 'urllib3>=2,<3'":
                [("pip", "PyPI", "urllib3", None, ">=2,<3")],
            "pipx install black==24.1.0":
                [("pipx", "PyPI", "black", "24.1.0", None)],
            "uv pip install django":
                [("uv", "PyPI", "django", None, None)],
            "uv add 'httpx==0.27.0'":
                [("uv", "PyPI", "httpx", "0.27.0", None)],
            "poetry add pendulum@^3":
                [("poetry", "PyPI", "pendulum", None, "^3")],
            "npm install lodash@4.17.20":
                [("npm", "npm", "lodash", "4.17.20", None)],
            "npm i @scope/pkg@^1.2":
                [("npm", "npm", "@scope/pkg", None, "^1.2")],
            "pnpm add left-pad@1.3.0":
                [("pnpm", "npm", "left-pad", "1.3.0", None)],
            "yarn add react":
                [("yarn", "npm", "react", None, None)],
            "cargo add serde@1.0.200":
                [("cargo", "crates.io", "serde", "1.0.200", None)],
            "cargo install ripgrep --version 14.1.0":
                [("cargo", "crates.io", "ripgrep", "14.1.0", None)],
            "go get golang.org/x/net@v0.17.0":
                [("go", "Go", "golang.org/x/net", "v0.17.0", None)],
            "go install example.com/tool@latest":
                [("go", "Go", "example.com/tool", None, "latest")],
            "gem install rails -v 7.0.4":
                [("gem", "RubyGems", "rails", "7.0.4", None)],
            "apt install curl":
                [("apt", "apt", "curl", None, None)],
            "apt-get -y install openssl=3.0.2-0ubuntu1":
                [("apt-get", "apt", "openssl", "3.0.2-0ubuntu1", None)],
            "dnf install -y httpd":
                [("dnf", "dnf", "httpd", None, None)],
            "yum install nginx":
                [("yum", "dnf", "nginx", None, None)],
            "zypper in nginx":
                [("zypper", "zypper", "nginx", None, None)],
            "apk add curl=8.5.0-r0":
                [("apk", "apk", "curl", "8.5.0-r0", None)],
            "pacman -S --noconfirm vim":
                [("pacman", "pacman", "vim", None, None)],
            "brew install wget":
                [("brew", "brew", "wget", None, None)],
            "snap install core":
                [("snap", "snap", "core", None, None)],
            "flatpak install org.example.App":
                [("flatpak", "flatpak", "org.example.App", None, None)],
        }
        for command, want in cases.items():
            with self.subTest(command=command):
                self.assertEqual(found(command), want)

    def test_several_packages_in_one_command(self):
        self.assertEqual(
            found("pip install requests==2.32.3 flask 'pkg[extra]==1.0'"),
            [("pip", "PyPI", "requests", "2.32.3", None),
             ("pip", "PyPI", "flask", None, None),
             ("pip", "PyPI", "pkg", "1.0", None)])

    def test_only_an_exact_pin_is_a_version(self):
        for spec in ("requests>=2", "requests~=2.3", "requests==2.*",
                     "requests<3"):
            with self.subTest(spec=spec):
                self.assertIsNone(found("pip install '%s'" % spec)[0][3])
        self.assertIsNone(found("npm i lodash@latest")[0][3])
        self.assertIsNone(found("cargo add serde@1")[0][3])     # ^1 to cargo

    def test_wrappers_and_nested_shells(self):
        want = [("pip", "PyPI", "x", "1.0", None)]
        for command in ("sudo -E pip install x==1.0",
                        "FOO=1 env BAR=2 pip install x==1.0",
                        "bash -c 'pip install x==1.0'",
                        "sh -c \"bash -c 'pip install x==1.0'\"",
                        "eval 'pip install x==1.0'",
                        "echo $(pip install x==1.0)",
                        "cd /tmp && pip install x==1.0 || true",
                        "python3 -c \"import os; os.system('pip install x==1.0')\""):
            with self.subTest(command=command):
                self.assertEqual(found(command), want)

    def test_a_nested_install_is_reported_once(self):
        self.assertEqual(len(found("bash -c 'npm i a@1.0.0 && cargo add b'")), 2)

    def test_installs_from_a_file_name_the_file(self):
        self.assertEqual(found("pip install -r requirements.txt"),
                         [("manifest", "pip", "requirements.txt")])
        self.assertEqual(found("npm ci"), [("manifest", "npm",
                                            "package-lock.json")])
        self.assertEqual(found("npm install"), [("manifest", "npm",
                                                 "package-lock.json")])
        self.assertEqual(found("poetry install"), [("manifest", "poetry",
                                                    "poetry.lock")])

    def test_urls_and_paths_are_sources_not_package_names(self):
        self.assertEqual(found("pip install git+https://example.com/x.git ./local"),
                         [("source", "pip", "git+https://example.com/x.git"),
                          ("source", "pip", "./local")])

    def test_option_values_are_not_packages(self):
        self.assertEqual(
            found("pip install --index-url https://example.com/simple -t out x==1"),
            [("pip", "PyPI", "x", "1", None)])
        self.assertEqual(found("apt-get install -o Dpkg::Use-Pty=0 curl"),
                         [("apt-get", "apt", "curl", None, None)])

    def test_commands_that_install_nothing(self):
        for command in ("ls -la", "pip download x", "pip list", "npm test",
                        "pacman -Ss vim", "pacman -Q", "apt update",
                        "cargo build", "go build ./...", "echo pip install x",
                        "", "git commit -m 'pip install x'"):
            with self.subTest(command=command):
                self.assertEqual(found(command), [])

    def test_a_command_it_cannot_read_is_not_an_error(self):
        for command in ("pip install 'unterminated", "pip install $(", "\x00",
                        "bash -c", "pip install " + "a" * 5000):
            with self.subTest(command=command[:30]):
                self.assertIsInstance(pc.find(command), list)


class ManifestTests(unittest.TestCase):

    def deps(self, name, text):
        return {(d["name"], d["version"], d["spec"])
                for d in manifests.parse_text(name, text)}

    def test_requirements(self):
        text = ("# comment\nrequests==2.32.3\nflask>=3  # why\n"
                "-r other.txt\n-e .\ngit+https://example.com/x.git\n"
                "pkg[extra]==1.0 ; python_version > '3.8'\n"
                "hashed==2.0 --hash=sha256:abc\n")
        self.assertEqual(self.deps("requirements-dev.txt", text),
                         {("requests", "2.32.3", None), ("flask", None, ">=3"),
                          ("pkg", "1.0", None), ("hashed", "2.0", None)})

    def test_pyproject(self):
        text = ('[project]\ndependencies = ["requests==2.32.3", "flask>=3"]\n'
                '[project.optional-dependencies]\ndev = ["pytest"]\n'
                '[tool.poetry.dependencies]\npython = "^3.12"\n'
                'pendulum = "^3.0"\n')
        self.assertEqual(self.deps("pyproject.toml", text),
                         {("requests", "2.32.3", None), ("flask", None, ">=3"),
                          ("pytest", None, None), ("pendulum", None, "^3.0")})

    def test_lockfiles_give_exact_versions(self):
        self.assertEqual(self.deps("poetry.lock",
                                   '[[package]]\nname = "idna"\nversion = "3.7"\n'),
                         {("idna", "3.7", None)})
        self.assertEqual(self.deps("Cargo.lock",
                                   '[[package]]\nname = "serde"\nversion = "1.0.200"\n'),
                         {("serde", "1.0.200", None)})
        lock = json.dumps({"lockfileVersion": 3, "packages": {
            "": {"name": "app"},
            "node_modules/lodash": {"version": "4.17.20"},
            "node_modules/@s/x": {"version": "1.0.0"},
            "node_modules/a/node_modules/b": {"version": "2.0.0"}}})
        self.assertEqual(self.deps("package-lock.json", lock),
                         {("lodash", "4.17.20", None), ("@s/x", "1.0.0", None),
                          ("b", "2.0.0", None)})
        self.assertEqual(
            self.deps("go.mod", "module example.com/m\n\ngo 1.22\n\nrequire (\n"
                      "\tgolang.org/x/net v0.17.0\n\texample.com/y v1.2.3 // indirect\n)\n"
                      "require example.com/z v0.1.0\n"),
            {("golang.org/x/net", "v0.17.0", None),
             ("example.com/y", "v1.2.3", None), ("example.com/z", "v0.1.0", None)})
        self.assertEqual(
            self.deps("Gemfile.lock", "GEM\n  remote: https://example.com/\n"
                      "  specs:\n    rack (2.2.3)\n      dep (>= 1)\n"
                      "    nokogiri (1.15.0-x86_64-linux)\n\nPLATFORMS\n  ruby\n"),
            {("rack", "2.2.3", None), ("nokogiri", "1.15.0", None)})

    def test_package_json_ranges_are_not_versions(self):
        text = json.dumps({"dependencies": {"a": "1.2.3", "b": "^1.2.3"},
                           "devDependencies": {"c": "latest"}})
        self.assertEqual(self.deps("package.json", text),
                         {("a", "1.2.3", None), ("b", None, "^1.2.3"),
                          ("c", None, "latest")})

    def test_cargo_toml(self):
        text = ('[dependencies]\nserde = "1.0"\nexact = "=0.4.1"\n'
                'local = { path = "../x" }\nfeat = { version = "2", features = ["a"] }\n')
        self.assertEqual(self.deps("Cargo.toml", text),
                         {("serde", None, "1.0"), ("exact", "0.4.1", None),
                          ("feat", None, "2")})

    def test_malformed_or_unknown_files_give_nothing(self):
        self.assertEqual(manifests.parse_text("package.json", "{not json"), [])
        self.assertEqual(manifests.parse_text("pyproject.toml", "[broken"), [])
        self.assertEqual(manifests.parse_text("README.md", "requests==1"), [])
        self.assertFalse(manifests.is_dependency_file("src/app.py"))
        self.assertTrue(manifests.is_dependency_file("web/yarn.lock"))

    def test_diff_says_what_an_edit_changes(self):
        before = "requests==2.31.0\nflask==3.0.0\nold==1.0\n"
        after = "requests==2.32.3\nflask==3.0.0\nnew==0.1\n"
        got = {(d["change"], d["name"], d["was_version"], d["version"])
               for d in manifests.diff("requirements.txt", before, after)}
        self.assertEqual(got, {("changed", "requests", "2.31.0", "2.32.3"),
                               ("added", "new", None, "0.1"),
                               ("removed", "old", "1.0", None)})
        self.assertEqual(manifests.diff("notes.txt", before, after), [])
        self.assertEqual(manifests.diff("requirements.txt", after, after), [])


class InstalledTests(unittest.TestCase):

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="ai-paladin-inst-"))

    def write(self, rel, text=""):
        p = os.path.join(self.tmp, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
        return p

    def test_pypi_from_a_venv_beside_the_command(self):
        self.write(".venv/lib/python3.12/site-packages/"
                   "Flask_Login-0.6.3.dist-info/METADATA")
        with mock.patch.object(installed, "_home", lambda: self.tmp):
            ver, where = installed.version_of("PyPI", "flask-login", self.tmp, {})
            self.assertEqual(ver, "0.6.3")
            self.assertIn(".venv", where)
            self.assertEqual(installed.version_of("PyPI", "absent-x1", self.tmp,
                                                  {})[0], None)

    def test_pypi_prefers_the_active_virtual_env(self):
        self.write(".venv/lib/python3.12/site-packages/x-1.0.dist-info/METADATA")
        self.write("other/lib/python3.12/site-packages/x-2.0.dist-info/METADATA")
        env = {"VIRTUAL_ENV": os.path.join(self.tmp, "other")}
        with mock.patch.object(installed, "_home", lambda: self.tmp):
            self.assertEqual(installed.version_of("PyPI", "x", self.tmp, env)[0],
                             "2.0")

    def test_npm_from_node_modules_then_the_lockfile(self):
        self.write("node_modules/@s/x/package.json", '{"version": "1.2.3"}')
        self.assertEqual(installed.version_of("npm", "@s/x", self.tmp)[0], "1.2.3")
        self.write("package-lock.json", json.dumps(
            {"packages": {"node_modules/y": {"version": "4.0.0"}}}))
        sub = os.path.join(self.tmp, "src")
        os.makedirs(sub)
        self.assertEqual(installed.version_of("npm", "y", sub)[0], "4.0.0")

    def test_cargo_and_go_from_their_lockfiles(self):
        self.write("Cargo.lock", '[[package]]\nname = "serde"\nversion = "1.0.200"\n')
        self.write("go.mod", "module m\nrequire example.com/z v0.1.0\n")
        self.assertEqual(installed.version_of("crates.io", "serde", self.tmp)[0],
                         "1.0.200")
        self.assertEqual(installed.version_of("Go", "example.com/z", self.tmp)[0],
                         "v0.1.0")

    def test_dpkg_status(self):
        status = self.write("status", (
            "Package: curl\nStatus: install ok installed\nVersion: 8.5.0-2\n\n"
            "Package: gone\nStatus: deinstall ok config-files\nVersion: 1.0\n\n"))
        self.assertEqual(installed.dpkg("curl", status)[0], "8.5.0-2")
        self.assertEqual(installed.dpkg("gone", status)[0], None)
        self.assertEqual(installed.dpkg("curl", "/nonexistent/status")[0], None)

    def test_ecosystems_it_does_not_read_back(self):
        for eco in ("dnf", "brew", "snap", "nope"):
            self.assertEqual(installed.version_of(eco, "x", self.tmp),
                             (None, None))


class _LogCase(unittest.TestCase):
    """packages.jsonl and the pending file in a folder of their own."""

    def setUp(self):
        self.dir = os.path.realpath(tempfile.mkdtemp(prefix="ai-paladin-pkg-"))
        from ai_paladin.nodes import edits
        self.patches = [
            mock.patch.object(packages, "SINK",
                              os.path.join(self.dir, "packages.jsonl")),
            mock.patch.object(packages, "PENDING",
                              os.path.join(self.dir, "packages-pending.json")),
            # no router to ask, and no database: these tests are local
            mock.patch.object(packages, "HOOK_ENDPOINT",
                              os.path.join(self.dir, "hook-endpoint.json")),
            mock.patch.object(edits, "DEPENDENCY_CHECK", None)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()


class LogTests(_LogCase):

    def test_record_format_and_read_back(self):
        rec = packages.record("big-ai", "hook:Bash", "PyPI", "requests",
                              version="2.32.3", command="pip install requests==2.32.3",
                              task_id="s1", outcome="allowed", manager="pip",
                              spec=None)
        for key in ("ts", "source", "via", "ecosystem", "name", "version",
                    "resolved", "command", "task_id", "outcome"):
            self.assertIn(key, rec)
        self.assertNotIn("spec", rec)              # empty extras are left out
        self.assertEqual(packages.read(), [rec])
        self.assertTrue(packages.info()["exists"])

    def test_a_missing_or_damaged_file_reads_as_empty(self):
        self.assertEqual(packages.read(), [])
        with open(packages.SINK, "w", encoding="utf-8") as fh:
            fh.write('{"name": "ok"}\nnot json\n[1, 2]\n')
        self.assertEqual(packages.read(), [{"name": "ok"}])

    def test_writing_never_raises(self):
        with mock.patch.object(packages, "SINK", "/proc/nope/packages.jsonl"):
            rec = packages.record("setup", "setup:ollama", "ollama", "ollama")
        self.assertIs(rec["written"], False)

    def test_inventory_is_what_has_a_version_and_happened(self):
        r = packages.record
        r("big-ai", "hook:Bash", "PyPI", "a", version="1.0", outcome="allowed")
        r("big-ai", "hook:resolved", "PyPI", "a", version="1.0", resolved=True,
          outcome="installed")
        r("big-ai", "hook:Bash", "PyPI", "b", outcome="allowed")       # no version
        r("big-ai", "hook:Bash", "PyPI", "c", version="9", outcome="blocked")
        r("on-prem", "edit:requirements.txt", "PyPI", "d", version="2",
          outcome="rejected")
        r("on-prem", "edit:requirements.txt", "PyPI", "e", version="3",
          outcome="accepted")
        inv = packages.inventory()
        self.assertEqual([(e["name"], e["version"], e["count"]) for e in inv],
                         [("a", "1.0", 2), ("e", "3", 1)])
        self.assertTrue(inv[0]["resolved"])
        self.assertEqual(inv[0]["via"], ["hook:Bash", "hook:resolved"])

    def test_pending_versions_are_read_back_and_logged(self):
        packages.add_pending([
            {"ecosystem": "PyPI", "name": "found", "manager": "pip",
             "cwd": "/w", "venv": "/v", "command": "pip install found",
             "task_id": "s1"},
            {"ecosystem": "PyPI", "name": "notyet", "manager": "pip",
             "cwd": "/w", "venv": "", "command": "pip install notyet",
             "task_id": "s1"}])
        seen = []

        def lookup(eco, name, cwd, env, manager):
            seen.append((name, cwd, env.get("VIRTUAL_ENV")))
            return ("3.1.4", "/v/site") if name == "found" else (None, None)
        written = packages.resolve_pending(lookup)
        self.assertEqual(seen, [("found", "/w", "/v"), ("notyet", "/w", None)])
        self.assertEqual(len(written), 1)
        rec = packages.read()[-1]
        self.assertEqual((rec["name"], rec["version"], rec["resolved"],
                          rec["via"], rec["outcome"], rec["where"]),
                         ("found", "3.1.4", True, "hook:resolved", "installed",
                          "/v/site"))
        self.assertEqual([e["name"] for e in packages.pending()], ["notyet"])

    def test_a_pending_version_is_given_up_after_a_day(self):
        packages.add_pending([{"ecosystem": "PyPI", "name": "never",
                               "manager": "pip", "cwd": "/w"}])
        nothing = lambda *a: (None, None)                       # noqa: E731
        import time
        packages.resolve_pending(nothing, now=time.time() + 60)
        self.assertEqual(len(packages.pending()), 1)
        packages.resolve_pending(nothing,
                                 now=time.time() + packages.PENDING_MAX_AGE + 60)
        self.assertEqual(packages.pending(), [])
        self.assertFalse(os.path.exists(packages.PENDING))

    def test_a_lookup_that_fails_is_not_an_error(self):
        packages.add_pending([{"ecosystem": "PyPI", "name": "x", "cwd": "/w"}])

        def boom(*a):
            raise RuntimeError("disk on fire")
        self.assertEqual(packages.resolve_pending(boom), [])
        self.assertEqual(len(packages.pending()), 1)


class HookLogsPackagesTests(_LogCase):
    """The hook writes the log AFTER deciding, and deciding is unchanged."""

    def setUp(self):
        super().setUp()
        self.ws = os.path.realpath(tempfile.mkdtemp(prefix="ai-paladin-ws-"))
        state = os.path.realpath(tempfile.mkdtemp(prefix="ai-paladin-st-"))
        from ai_paladin import paths
        more = [mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": self.ws}),
                mock.patch.object(paths, "LOG_DIR", state)]
        for p in more:
            p.start()
        self.patches += more
        self.n = 0

    def call(self, command):
        self.n += 1                     # a session each: no fence-probing
        return {"tool_name": "Bash", "tool_input": {"command": command},
                "session_id": "pkg-%d" % self.n, "cwd": self.ws}

    def test_an_allowed_install_is_logged_as_allowed(self):
        ok, _ = hook.decide(self.call("pip install requests==2.32.3"))
        self.assertTrue(ok)
        rec = packages.read()[-1]
        self.assertEqual((rec["source"], rec["via"], rec["ecosystem"],
                          rec["name"], rec["version"], rec["resolved"],
                          rec["outcome"], rec["manager"]),
                         ("big-ai", "hook:Bash", "PyPI", "requests", "2.32.3",
                          False, "allowed", "pip"))
        self.assertEqual(rec["task_id"], "pkg-1")
        self.assertEqual(packages.pending(), [])    # the version was given

    def test_a_refused_install_is_logged_as_blocked_with_the_rule(self):
        ok, msg = hook.decide(self.call("pip install leftpad==1.0"))
        self.assertFalse(ok)                        # not on the allowlist
        rec = packages.read()[-1]
        self.assertEqual((rec["name"], rec["outcome"], rec["rule"]),
                         ("leftpad", "blocked", "packages.yaml"))
        self.assertIn("allowlist", rec["reason"])
        self.assertEqual(packages.pending(), [])

    def test_system_installs_are_logged(self):
        ok, _ = hook.decide(self.call("sudo apt-get install -y curl"))
        rec = packages.read()[-1]
        self.assertEqual((rec["ecosystem"], rec["name"], rec["manager"]),
                         ("apt", "curl", "apt-get"))
        self.assertEqual(rec["outcome"], "allowed" if ok else "blocked")
        if ok:                                      # version read back later
            self.assertEqual([e["name"] for e in packages.pending()], ["curl"])

    def test_the_decision_is_the_same_with_and_without_the_log(self):
        commands = ["pip install requests==2.32.3", "pip install requests",
                    "pip install leftpad==1.0", "npm i lodash@4.17.20",
                    "pip install -r requirements.txt", "apt install curl",
                    "ls -la", "bash -c 'pip install requests==2.32.3'",
                    "cargo add serde", "go get example.com/x@v1.0.0"]
        with_log = [hook.decide(self.call(c)) for c in commands]
        with mock.patch.object(hook, "log_packages",
                               side_effect=AssertionError("not called")), \
                mock.patch.object(hook, "_package_log", lambda *a: None):
            without = [hook.decide(self.call(c)) for c in commands]
        self.assertEqual(with_log, without)

    def test_a_failure_in_the_log_does_not_change_the_decision(self):
        with mock.patch.object(hook, "log_packages",
                               side_effect=RuntimeError("boom")), \
                mock.patch.object(hook, "_resolve_packages",
                                  side_effect=RuntimeError("boom")):
            ok, _ = hook.decide(self.call("pip install requests==2.32.3"))
            self.assertTrue(ok)
            ok, _ = hook.decide(self.call("pip install leftpad==1.0"))
            self.assertFalse(ok)
            ok, _ = hook.decide(self.call("ls"))
            self.assertTrue(ok)

    def test_a_requirements_file_is_read_when_the_hook_refuses_it(self):
        with open(os.path.join(self.ws, "requirements.txt"), "w") as fh:
            fh.write("requests==2.32.3\nflask>=3\n")
        ok, _ = hook.decide(self.call("pip install -r requirements.txt"))
        self.assertFalse(ok)                        # packages.yaml: no -r
        got = {(r["name"], r["version"], r["outcome"]) for r in packages.read()}
        self.assertEqual(got, {("requests", "2.32.3", "blocked"),
                               ("flask", None, "blocked")})

    def test_non_install_commands_write_nothing(self):
        hook.decide(self.call("ls -la"))
        hook.decide({"tool_name": "Read", "tool_input": {"file_path": "x"},
                     "session_id": "r", "cwd": self.ws})
        self.assertEqual(packages.read(), [])

    def test_the_next_hook_call_reads_the_version_back(self):
        packages.add_pending([{"ecosystem": "PyPI", "name": "flask",
                               "manager": "pip", "cwd": self.ws, "venv": "",
                               "command": "pip install flask",
                               "task_id": "pkg-0"}])
        os.makedirs(os.path.join(self.ws, ".venv", "lib", "python3.12",
                                 "site-packages", "flask-3.0.3.dist-info"))
        hook.decide(self.call("ls"))
        rec = packages.read()[-1]
        self.assertEqual((rec["name"], rec["version"], rec["resolved"]),
                         ("flask", "3.0.3", True))

    def test_the_package_log_code_is_guarded_like_the_hook(self):
        for rel in ("ai_paladin/bus/packages.py",
                    "ai_paladin/security/package_commands.py",
                    "ai_paladin/security/manifests.py",
                    "ai_paladin/security/installed.py"):
            self.assertIn(rel, hook.HOOK_CODE)
            self.assertTrue(hook._hook_code_file(os.path.join(_ROOT, rel)), rel)


class EditLogsDependenciesTests(_LogCase):
    """A proposed edit to a dependency file is in the package log: asked
    when proposed, then what the editor reports."""

    def setUp(self):
        super().setUp()
        from ai_paladin.nodes import edits
        self.edits = edits
        self.root = os.path.realpath(tempfile.mkdtemp(prefix="ai-paladin-proj-"))
        with open(os.path.join(self.root, "requirements.txt"), "w") as fh:
            fh.write("requests==2.31.0\nold==1.0\n")
        with open(os.path.join(self.root, "app.py"), "w") as fh:
            fh.write("x = 1\n")
        edits._proposals.clear()
        notify = mock.patch.object(edits.bus, "notify")
        notify.start()
        self.patches.append(notify)

    def block(self, path, search, replace):
        return ("<<<<<<< SEARCH %s\n%s=======\n%s>>>>>>> REPLACE\n"
                % (path, search, replace))

    def test_dependency_changes_are_logged_when_proposed_and_decided(self):
        answer = self.block("requirements.txt", "requests==2.31.0\nold==1.0\n",
                            "requests==2.32.3\nflask>=3\n")
        out = self.edits.propose(answer, self.root, "t1")
        p = out["proposed"][0]
        self.assertEqual({(d["change"], d["name"]) for d in p["dependencies"]},
                         {("changed", "requests"), ("added", "flask"),
                          ("removed", "old")})
        got = {(r["name"], r["version"], r["outcome"], r["change"])
               for r in packages.read()}
        self.assertEqual(got, {("requests", "2.32.3", "asked", "changed"),
                               ("flask", None, "asked", "added")})
        rec = packages.read()[0]
        self.assertEqual((rec["source"], rec["via"], rec["task_id"], rec["edit"]),
                         ("on-prem", "edit:requirements.txt", "t1", p["id"]))
        self.edits.record_result(p["id"], "accepted")
        outcomes = [r["outcome"] for r in packages.read()]
        self.assertEqual(outcomes, ["asked", "asked", "accepted", "accepted"])
        # a proposal alone is not in the inventory; an accepted one is
        self.assertEqual([(e["name"], e["version"]) for e in packages.inventory()],
                         [("requests", "2.32.3")])

    def test_a_rejected_edit_is_logged_as_rejected(self):
        answer = self.block("requirements.txt", "old==1.0\n", "new==0.1\n")
        p = self.edits.propose(answer, self.root, "t2")["proposed"][0]
        self.edits.record_result(p["id"], "rejected")
        self.assertEqual([r["outcome"] for r in packages.read()],
                         ["asked", "rejected"])
        self.assertEqual(packages.inventory(), [])

    def test_an_ordinary_edit_writes_nothing_to_the_package_log(self):
        p = self.edits.propose(self.block("app.py", "x = 1\n", "x = 2\n"),
                               self.root, "t3")["proposed"][0]
        self.assertEqual(p["dependencies"], [])
        self.edits.record_result(p["id"], "accepted")
        self.assertEqual(packages.read(), [])


class SetupLogsDownloadsTests(_LogCase):

    def test_a_confirmed_ollama_install_is_logged(self):
        from ai_paladin import setup_cmd
        import io
        console = setup_cmd.Console(stream=io.StringIO(), assume_yes=True)

        def body(target, console, opener, unpack, machine, asked):
            asked.append("https://example.com/ollama.tar.zst")
            return True
        with mock.patch.object(setup_cmd, "_install_ollama", body):
            self.assertTrue(setup_cmd.install_ollama("/t", console))
        rec = packages.read()[-1]
        self.assertEqual((rec["source"], rec["via"], rec["ecosystem"],
                          rec["name"], rec["outcome"], rec["version"]),
                         ("setup", "setup:ollama", "ollama", "ollama",
                          "installed", None))
        self.assertIn("example.com", rec["command"])

    def test_a_declined_ollama_install_is_not_logged(self):
        from ai_paladin import setup_cmd
        import io
        console = setup_cmd.Console(stream=io.StringIO(), dry_run=True)
        with mock.patch.object(setup_cmd, "remote_size", lambda *a: 10), \
                mock.patch.object(setup_cmd, "can_unpack", lambda: True):
            self.assertFalse(setup_cmd.install_ollama("/nonexistent/t", console,
                                                      machine="x86_64"))
        self.assertEqual(packages.read(), [])

    def test_a_terminal_model_pull_is_logged_with_its_outcome(self):
        from ai_paladin import setup_cmd
        import io
        console = setup_cmd.Console(stream=io.StringIO())
        for ok, want in ((True, "installed"), (False, "failed")):
            with mock.patch.object(setup_cmd, "_pull", lambda *a, _ok=ok: _ok):
                self.assertEqual(setup_cmd.pull("granite4:micro", console,
                                                "http://127.0.0.1:1"), ok)
            recs = packages.read()[-2:]
            self.assertEqual([r["outcome"] for r in recs], ["accepted", want])
            self.assertEqual((recs[1]["ecosystem"], recs[1]["name"],
                              recs[1]["via"]),
                             ("ollama-model", "granite4:micro", "setup:model"))

    def test_a_dashboard_model_download_is_logged_when_it_finishes(self):
        from ai_paladin.server import downloads
        with downloads._lock:
            downloads._pulls["m:1b"] = {
                "model": "m:1b", "status": "", "completed": 0, "total": 0,
                "done": False, "ok": None, "error": ""}
        try:
            with mock.patch.object(downloads.bus, "notify"), \
                    mock.patch.object(downloads.bots, "forget"):
                downloads.run("m:1b", stream=lambda tag: iter(
                    [{"status": "success"}]))
                downloads.run("m:1b", stream=lambda tag: iter(
                    [{"error": "no such model"}]))
        finally:
            downloads._pulls.clear()
        recs = packages.read()
        self.assertEqual([(r["name"], r["outcome"]) for r in recs],
                         [("m:1b", "installed"), ("m:1b", "failed")])
        self.assertEqual(recs[1]["reason"], "no such model")


class MetricsListsTheLogTests(unittest.TestCase):

    def test_the_metrics_file_list_names_the_package_log(self):
        from ai_paladin.bus import metrics
        names = [f["name"] for f in metrics.files()]
        self.assertIn("packages.jsonl", names)


if __name__ == "__main__":
    unittest.main()
