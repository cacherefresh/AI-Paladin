"""
`ai-paladin --help` lists the first-run commands, and --version matches
the VERSION file.

Run from ai-paladin/:  python3 -m unittest tests.test_cli_help -v
"""

import contextlib
import io
import sys
import unittest
from pathlib import Path

_AI_PALADIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_AI_PALADIN))

from ai_paladin import cli                                          # noqa: E402

VERSION = (_AI_PALADIN.parent / "VERSION").read_text().strip()


def _out(args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            cli.main(args)
        except SystemExit as e:
            assert e.code == 0, e.code
    return buf.getvalue()


class HelpTest(unittest.TestCase):

    def test_version_prints_name_and_version(self):
        self.assertEqual(_out(["--version"]).strip(), "ai-paladin " + VERSION)

    def test_help_lists_each_command(self):
        text = _out(["--help"])
        for line in ("ai-paladin --version", "ai-paladin --help",
                     "ai-paladin-hook --status", "ai-paladin doctor",
                     "ai-paladin setup --dry-run", "ai-paladin setup ",
                     "ai-paladin uninstall"):
            with self.subTest(line=line):
                self.assertIn("\n  " + line, text)

    def test_help_says_dry_run_downloads_nothing_and_no_sudo(self):
        text = " ".join(_out(["--help"]).split())
        self.assertIn("downloads nothing", text)
        self.assertIn("say yes", text)
        self.assertIn("without sudo", text)


if __name__ == "__main__":
    unittest.main()
