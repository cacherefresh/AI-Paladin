"""
Reviewed edits and the editor's project folder.

Run from ai-paladin/:  python3 -m unittest tests.test_edits_workspace -v

The property under test: the router proposes and never writes, and a
proposal is only shown for a place an edit may land.
"""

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

from ai_paladin.nodes import edits                           # noqa: E402
from ai_paladin.router import classifier                     # noqa: E402

SRC = "def add(a, b):\n    return a - b\n\n\ndef twice(x):\n    return x * 2\n"


def block(path, search, replace):
    return ("<<<<<<< SEARCH %s\n%s=======\n%s>>>>>>> REPLACE\n"
            % (path, search, replace))


class EditTests(unittest.TestCase):

    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix="ai-paladin-proj-"))
        self.outside = os.path.realpath(tempfile.mkdtemp(prefix="ai-paladin-out-"))
        os.makedirs(os.path.join(self.root, "pkg"))
        self.file = os.path.join(self.root, "pkg", "calc.py")
        with open(self.file, "w", encoding="utf-8") as fh:
            fh.write(SRC)
        with open(os.path.join(self.outside, "secret.py"), "w") as fh:
            fh.write("x = 1\n")
        edits._proposals.clear()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)
        shutil.rmtree(self.outside, ignore_errors=True)

    def snapshot(self):
        out = {}
        for base in (self.root, self.outside):
            for d, _, files in os.walk(base):
                for f in files:
                    p = os.path.join(d, f)
                    with open(p, "rb") as fh:
                        out[p] = fh.read()
        return out

    def rejected(self, path, search="", replace="x\n", rule=None):
        with self.assertRaises(edits.Rejected) as ctx:
            edits.validate({"path": path, "search": search, "replace": replace},
                           self.root)
        if rule:
            self.assertEqual(ctx.exception.rule, rule, ctx.exception.reason)

    # -- parsing ----------------------------------------------------------
    def test_parse_finds_blocks_and_ignores_prose(self):
        text = ("Here is the fix.\n\n"
                + block("pkg/calc.py", "    return a - b\n", "    return a + b\n")
                + "\nAnd a new file:\n\n" + block("pkg/new.py", "", "X = 1\n"))
        got = edits.parse(text)
        self.assertEqual([b["path"] for b in got], ["pkg/calc.py", "pkg/new.py"])
        self.assertEqual(got[0]["replace"], "    return a + b\n")
        self.assertEqual(edits.parse("no edits here ======="), [])
        self.assertIn("[proposed edit to pkg/calc.py", edits.strip_blocks(text))

    # -- the central property ----------------------------------------------
    def test_proposing_writes_nothing(self):
        before = self.snapshot()
        text = (block("pkg/calc.py", "    return a - b\n", "    return a + b\n")
                + block("pkg/new.py", "", "X = 1\n")
                + block("../%s/secret.py" % os.path.basename(self.outside),
                        "x = 1\n", "x = 2\n"))
        out = edits.propose(text, self.root, "t-1")
        self.assertEqual(len(out["proposed"]), 2)
        self.assertEqual(len(out["rejected"]), 1)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(os.path.exists(os.path.join(self.root, "pkg", "new.py")))

    def test_module_never_opens_a_file_for_writing(self):
        with open(edits.__file__, encoding="utf-8") as fh:
            src = fh.read()
        for needle in ('"w"', "'w'", '"wb"', '"a"', "os.replace", "os.rename",
                       "os.remove", "shutil", "write_text", ".write("):
            self.assertNotIn(needle, src, needle)

    # -- a good proposal ----------------------------------------------------
    def test_proposal_carries_diff_hashes_and_new_content(self):
        p = edits.validate({"path": "pkg/calc.py",
                            "search": "    return a - b\n",
                            "replace": "    return a + b\n"}, self.root)
        self.assertFalse(p["new_file"])
        self.assertIn("-    return a - b", p["diff"])
        self.assertIn("+    return a + b", p["diff"])
        self.assertEqual((p["added"], p["removed"]), (1, 1))
        self.assertEqual(p["after"], SRC.replace("a - b", "a + b"))
        self.assertEqual(len(p["before_sha256"]), 64)

    def test_new_file(self):
        p = edits.validate({"path": "pkg/new.py", "search": "",
                            "replace": "X = 1\n"}, self.root)
        self.assertTrue(p["new_file"])
        self.assertEqual(p["before_sha256"], "")

    # -- where an edit may not land ------------------------------------------
    def test_paths_outside_the_project_are_refused(self):
        for path in ("../x.py", "pkg/../../x.py", "/etc/passwd", "~/x.py",
                     os.path.join(self.outside, "secret.py"), ""):
            self.rejected(path, rule="out-of-scope-path")

    def test_symlink_out_of_the_project_is_refused(self):
        os.symlink(self.outside, os.path.join(self.root, "link"))
        self.rejected("link/secret.py", "x = 1\n", "x = 2\n",
                      rule="out-of-scope-path")

    def test_credential_paths_are_refused(self):
        os.makedirs(os.path.join(self.root, ".ssh"))
        for path in (".env", "pkg/.env", ".env.production", ".ssh/config",
                     ".aws/credentials"):
            self.rejected(path, rule="credential-path-access")

    def test_write_scope_deny_and_guard_files_are_refused(self):
        self.rejected(".git/objects/ab/cdef", rule="backup-tamper")
        self.rejected("backup/db.sql", rule="backup-tamper")
        self.rejected(".claude/settings.json", rule="hook-tamper")
        self.rejected(".claude/settings.local.json", rule="hook-tamper")

    # -- matching ------------------------------------------------------------
    def test_search_must_match_exactly_once(self):
        self.rejected("pkg/calc.py", "    return a * b\n", rule="no-match")
        self.rejected("pkg/calc.py", "    return ", rule="ambiguous-edit")
        self.rejected("pkg/calc.py", "", rule="ambiguous-edit")       # exists
        self.rejected("pkg/missing.py", "x\n", rule="no-match")
        self.rejected("pkg/calc.py", "    return a - b\n",
                      "    return a - b\n", rule="no-change")

    def test_binary_and_oversized_are_refused(self):
        with open(os.path.join(self.root, "blob.bin"), "wb") as fh:
            fh.write(b"\xff\xfe\x00\x01")
        self.rejected("blob.bin", "x", rule="not-text")
        self.rejected("pkg/new.py", "", "x" * (edits.MAX_NEW_BYTES + 1),
                      rule="edit-too-large")

    def test_two_blocks_for_one_file_show_only_the_first(self):
        text = (block("pkg/calc.py", "    return a - b\n", "    return a + b\n")
                + block("pkg/calc.py", "    return x * 2\n", "    return x + x\n"))
        out = edits.propose(text, self.root, "t-2")
        self.assertEqual(len(out["proposed"]), 1)
        self.assertEqual(out["rejected"][0]["rule"], "ambiguous-edit")

    # -- outcome reporting -----------------------------------------------------
    def test_result_is_recorded_once_and_only_for_a_real_proposal(self):
        out = edits.propose(block("pkg/calc.py", "    return a - b\n",
                                  "    return a + b\n"), self.root, "t-3")
        eid = out["proposed"][0]["id"]
        self.assertEqual(edits.record_result(eid, "accepted")["outcome"], "accepted")
        for bad in ((eid, "rejected"), ("nope", "accepted"), (eid, "applied")):
            with self.assertRaises(ValueError):
                edits.record_result(*bad)


class WorkspaceTests(unittest.TestCase):

    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix="ai-paladin-ws-"))
        self.saved = dict(classifier.CORPORA)

    def tearDown(self):
        classifier.CORPORA.clear()
        classifier.CORPORA.update(self.saved)
        classifier._INDEX_CACHE.pop("workspace", None)
        shutil.rmtree(self.root, ignore_errors=True)

    def test_registered_folder_becomes_the_workspace_corpus(self):
        with open(os.path.join(self.root, "a.py"), "w") as fh:
            fh.write("print(1)\n")
        spec = classifier.register_workspace(self.root)
        self.assertEqual(spec["id"], "workspace")
        self.assertFalse(spec["safe"])
        self.assertEqual(classifier.list_corpus_files("workspace"), ["a.py"])
        self.assertEqual(classifier.read_corpus_file("workspace", "a.py"),
                         "print(1)\n")

    def test_folders_too_broad_or_private_are_refused(self):
        home = os.path.expanduser("~")
        for root in ("/", "/etc", home, os.path.join(home, ".ssh"),
                     os.path.join(home, ".config", "ai-paladin"),
                     "relative/path", "", None, "/no/such/folder/anywhere"):
            with self.assertRaises(ValueError, msg=root):
                classifier.register_workspace(root)
        self.assertNotIn("workspace", classifier.CORPORA)

    def test_reading_cannot_leave_the_folder_by_path_or_symlink(self):
        outside = os.path.realpath(tempfile.mkdtemp(prefix="ai-paladin-out-"))
        self.addCleanup(shutil.rmtree, outside, True)
        with open(os.path.join(outside, "secret.py"), "w") as fh:
            fh.write("TOKEN = 1\n")
        os.symlink(os.path.join(outside, "secret.py"),
                   os.path.join(self.root, "link.py"))
        classifier.register_workspace(self.root)
        rel = os.path.relpath(os.path.join(outside, "secret.py"), self.root)
        self.assertEqual(classifier.read_corpus_file("workspace", rel), "")
        self.assertEqual(classifier.read_corpus_file("workspace", "link.py"), "")

    def test_a_huge_tree_is_capped(self):
        for i in range(12):
            with open(os.path.join(self.root, "f%02d.py" % i), "w") as fh:
                fh.write("x\n")
        classifier.register_workspace(self.root)
        with mock.patch.dict(classifier.CORPORA["workspace"], {"max_files": 5}):
            self.assertEqual(len(classifier.list_corpus_files("workspace")), 5)


if __name__ == "__main__":
    unittest.main()
