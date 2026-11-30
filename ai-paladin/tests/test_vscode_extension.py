"""
The VS Code extension: its manifest, and its edit handling.

Run from ai-paladin/:  python3 -m unittest tests.test_vscode_extension -v

The edit handling is JavaScript; vscode/ai-paladin/test/extension.test.js
runs it against a stand-in for the editor. That part is skipped when `node`
is not installed.
"""

import json
import shutil
import subprocess
import unittest
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
EXT = _REPO / "vscode" / "ai-paladin"


class ManifestTests(unittest.TestCase):

    def setUp(self):
        self.pkg = json.loads((EXT / "package.json").read_text(encoding="utf-8"))

    def test_side_bar_view_and_commands_are_declared(self):
        c = self.pkg["contributes"]
        self.assertEqual(c["viewsContainers"]["activitybar"][0]["id"], "aiPaladin")
        view = c["views"]["aiPaladin"][0]
        self.assertEqual((view["id"], view["type"]), ("aiPaladin.chat", "webview"))
        declared = {x["command"] for x in c["commands"]}
        src = (EXT / "extension.js").read_text(encoding="utf-8")
        for cmd in declared:
            self.assertIn('registerCommand("%s"' % cmd, src, cmd)

    def test_files_the_marketplace_needs_are_present(self):
        for rel in (self.pkg["icon"], "LICENSE", "README.md",
                    self.pkg["contributes"]["viewsContainers"]["activitybar"][0]["icon"]):
            self.assertTrue((EXT / rel).is_file(), rel)
        self.assertIn("repository", self.pkg)
        self.assertEqual(self.pkg["publisher"], "cacherefresh")
        self.assertIn("cacherefresh", self.pkg["keywords"])
        self.assertIn("ℂacheℝefresh", self.pkg["displayName"])

    def test_licence_copy_matches_the_repository_licence(self):
        self.assertEqual((EXT / "LICENSE").read_bytes(),
                         (_REPO / "LICENSE").read_bytes())

    def test_walkthrough_steps_have_their_pages_and_commands(self):
        walk = self.pkg["contributes"]["walkthroughs"][0]
        self.assertEqual(walk["id"], "aiPaladin.start")
        declared = {x["command"] for x in self.pkg["contributes"]["commands"]}
        src = (EXT / "extension.js").read_text(encoding="utf-8")
        self.assertIn('"%s.%s#%s"' % (self.pkg["publisher"], self.pkg["name"],
                                      walk["id"]), src)
        for step in walk["steps"]:
            self.assertTrue((EXT / step["media"]["markdown"]).is_file(), step["id"])
            cmd = step["description"].split("(command:")[1].split(")")[0]
            self.assertIn(cmd, declared)

    def test_commands_that_run_a_program_cannot_be_set_by_a_workspace(self):
        """A cloned repository's .vscode/settings.json must not choose what
        Install or Start run, or where the side bar points."""
        props = self.pkg["contributes"]["configuration"]["properties"]
        for key in ("aiPaladin.command", "aiPaladin.installCommand",
                    "aiPaladin.endpoint"):
            self.assertEqual(props[key].get("scope"), "machine", key)

    def test_nothing_in_the_extension_uses_sudo(self):
        src = (EXT / "extension.js").read_text(encoding="utf-8")
        code = "\n".join(ln for ln in src.splitlines()
                         if not ln.strip().startswith(("*", "//", "/*")))
        self.assertNotIn("sudo ", code.replace("without sudo", "")
                         .replace("no sudo", "").replace("No sudo", ""))

    def test_untrusted_workspaces_are_limited(self):
        self.assertEqual(
            self.pkg["capabilities"]["untrustedWorkspaces"]["supported"], "limited")

    def test_no_posture_changing_command(self):
        """The extension shows the posture; it has no command to change it."""
        titles = " ".join(x["title"].lower()
                          for x in self.pkg["contributes"]["commands"])
        for word in ("seal", "lift", "posture", "sovereign", "off-grid"):
            self.assertNotIn(word, titles)


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class EditHandlingTests(unittest.TestCase):

    def test_edits_are_applied_only_on_accept(self):
        out = subprocess.run(["node", str(EXT / "test" / "extension.test.js")],
                             capture_output=True, text=True, timeout=120)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)


if __name__ == "__main__":
    unittest.main()
