"""Tests for tools/ci/check_public_hygiene.py."""
import contextlib
import io
from pathlib import Path
import subprocess
import tempfile
import unittest

from tools.ci import check_public_hygiene as hygiene


class PublicHygieneTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.git("init", "-q", "-b", "main")
        self.write("README.md", "Public readme\n")
        self.commit("Initial commit")
        self.git("switch", "-q", "-c", "feature")

    def git(self, *args):
        identity = [
            "-c", "user.name=Test",
            "-c", "user.email=test@example.invalid",
            "-c", "commit.gpgsign=false",
        ]
        subprocess.run(["git", "-C", str(self.root), *identity, *args], check=True, stdout=subprocess.DEVNULL)

    def write(self, rel, content):
        target = self.root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")

    def commit(self, msg):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", msg)

    def test_rejects_new_root_file_and_allows_allowlisted(self):
        self.write("STRAY.md", "oops\n")
        self.commit("Add stray root file")
        problems = hygiene.check_repo(self.root, base="main")
        self.assertEqual(len(problems), 1)
        self.assertIn("STRAY.md: new top-level file", problems[0])
        self.assertEqual(hygiene.check_repo(self.root, base="main", allowed_root_files={"STRAY.md"}), [])

    def test_rejects_stray_media_outside_allowlist_and_allows_docs(self):
        self.write("tooling/review-shot.png", b"\x89PNG\r\n\x1a\n")
        self.write("docs/diagram.png", b"\x89PNG\r\n\x1a\n")
        self.commit("Add screenshots")
        problems = hygiene.check_repo(self.root, base="main")
        self.assertEqual(len(problems), 1)
        self.assertIn("tooling/review-shot.png: media/log artifact", problems[0])

    def test_forbid_pattern_catches_text_and_skips_binary(self):
        self.write("docs/note.md", "References SECRET_PROJECT_NAME here\n")
        self.write("docs/blob.bin", b"\x00SECRET_PROJECT_NAME\x00")
        self.commit("Add docs")
        problems = hygiene.check_repo(self.root, base="main", forbid_patterns=[r"secret_project_name"])
        self.assertEqual(len(problems), 1)
        self.assertIn("docs/note.md:1", problems[0])

    def test_cli_exit_codes(self):
        self.write("docs/clean.md", "All clean\n")
        self.commit("Clean doc")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(hygiene.main(["--root", str(self.root), "--base", "main"]), 0)
        self.write("ROOT_JUNK.txt", "junk\n")
        self.commit("Add junk")
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(hygiene.main(["--root", str(self.root), "--base", "main"]), 1)


if __name__ == "__main__":
    unittest.main()
