import contextlib
import importlib.util
import io
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("parity_report", ROOT / "tools/parity/report.py")
report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(report)

CONFIG = """
schema = 1
[clients.android]
repository = "example/android"
checkout = "unused"
catalog = "tooling/layers.toml"
paths = "tooling/features.toml"
source = ["app/"]
since = 2000-01-01
[clients.desktop]
repository = "example/desktop"
checkout = "unused"
catalog = "tooling/layers.toml"
source = ["ts/"]
since = 2000-01-01
"""
ANDROID = """
[layers.hubs]
kind = "feature"
about = "Hubs"
edition = "beta"
[layers.old-hubs]
alias_of = "hubs"
[layers.usb]
kind = "feature"
about = "USB lock"
edition = "stable"
[layers.ci]
kind = "infra"
about = "CI"
"""
DESKTOP = """
[layers.hubs]
kind = "feature"
about = "Hubs"
paths = ["ts/hubs/**"]
[layers.mask]
kind = "feature"
about = "Mask the number"
marker = { file = "ts/Settings.tsx", text = "revealed" }
"""


class Repository:
    def __init__(self, root, catalog):
        self.root = root
        root.mkdir()
        self.git("init", "-q", "-b", "main")
        self.commit("Base", {"tooling/layers.toml": catalog, "ts/Settings.tsx": "plain\n"})

    def git(self, *args):
        identity = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false"]
        subprocess.run(["git", "-C", self.root, *identity, *args], check=True, stdout=subprocess.DEVNULL)

    def commit(self, message, files):
        for name, text in files.items():
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_text(text, encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)

    def pull(self, number, title, commits):
        self.git("switch", "-q", "-c", f"pr-{number}")
        for message, files in commits:
            self.commit(message, files)
        self.git("switch", "-q", "main")
        self.git("merge", "-q", "--no-ff", "-m", f"Merge pull request #{number} from example/pr-{number}\n\n{title}",
                 f"pr-{number}")

    def publish(self):
        self.git("update-ref", report.REVISION, "main")


class ParityReportTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.android = Repository(self.root / "android", ANDROID)
        self.android.commit("Paths", {"tooling/features.toml": '[features.hubs]\npaths = ["app/Hub*.kt"]\n'})
        self.desktop = Repository(self.root / "desktop", DESKTOP)
        self.desktop.commit("Hub", {"ts/hubs/Hub.tsx": "hub"})

    def run_report(self, *args, extra=""):
        self.android.publish()
        self.desktop.publish()
        config = self.root / "parity.toml"
        config.write_text(CONFIG + extra, encoding="utf-8")
        output, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            status = report.main(["--no-fetch", "--config", str(config), "--checkout", f"android={self.android.root}",
                                  "--checkout", f"desktop={self.desktop.root}", *args])
        return status, output.getvalue() + errors.getvalue()

    def test_reports_shared_and_missing_features(self):
        status, text = self.run_report()
        self.assertEqual(status, 0)
        self.assertIn("## Missing on android (1)\n\n- `mask`: Mask the number (desktop)", text)
        self.assertIn("## Missing on desktop (1)\n\n- `usb`: USB lock (android)", text)
        self.assertIn("| `hubs` | Beta | Yes |  |", text)
        self.assertNotIn("`ci`", text)

    def test_a_reason_removes_a_gap_until_the_feature_arrives(self):
        extra = '[[not_needed]]\nclient = "desktop"\nreason = "Android events"\nfeatures = ["usb"]\n'
        status, text = self.run_report(extra=extra)
        self.assertEqual(status, 0)
        self.assertIn("## Missing on desktop (0)", text)
        self.desktop.commit("USB", {"tooling/layers.toml": DESKTOP + '[layers.usb]\nkind = "feature"\nabout = "USB"\n'})
        status, text = self.run_report(extra=extra)
        self.assertEqual(status, 1)
        self.assertIn("not_needed: desktop now has usb", text)

    def test_flags_decisions_about_features_that_no_longer_exist(self):
        status, text = self.run_report(extra=(
            '[areas]\nandroid = ["gone"]\n[[not_needed]]\nclient = "desktop"\nreason = "x"\nfeatures = ["lost"]\n'
            '[[difference]]\nclient = "desktop"\nfeature = "usb"\nnote = "x"\n'))
        self.assertEqual(status, 1)
        for problem in ("android has no feature called gone", "no app has lost", "desktop has no feature called usb"):
            self.assertIn(problem, text)

    def test_flags_shared_files_that_differ_or_are_gone(self):
        extra = '[[shared_file]]\nabout = "Cases"\nandroid = "app/cases.json"\ndesktop = "ts/cases.json"\n'
        self.assertIn("shared file is gone", self.run_report(extra=extra)[1])
        self.android.commit("Cases", {"app/cases.json": "1"})
        self.desktop.commit("Cases", {"ts/cases.json": "1"})
        self.assertEqual(self.run_report(extra=extra)[0], 0)
        self.desktop.commit("Change cases", {"ts/cases.json": "2"})
        status, text = self.run_report(extra=extra)
        self.assertEqual(status, 1)
        self.assertIn("shared file differs", text)

    def test_history_follows_trailers_aliases_paths_and_markers(self):
        self.android.pull(1, "By old trailer", [("One", {"app/a.kt": "1"}), ("Two\n\nLayer: old-hubs", {"app/b.kt": "1"})])
        self.android.pull(2, "By path", [("Edit", {"app/HubEditor.kt": "1"})])
        self.android.pull(3, "Unrelated", [("Edit", {"app/deep/HubNot.kt": "1"})])
        self.desktop.pull(4, "By nested path", [("Edit", {"ts/hubs/deep/Row.tsx": "1"})])
        self.desktop.pull(5, "Add mask", [("Edit", {"ts/Settings.tsx": "revealed\n"})])
        self.desktop.pull(6, "Other settings edit", [("Edit", {"ts/Settings.tsx": "revealed\nmore\n"})])
        status, text = self.run_report("--history", "hubs")
        self.assertEqual(status, 0)
        self.assertIn("## android (2 PRs)", text)
        self.assertIn("example/android#1 By old trailer", text)
        self.assertIn("example/android#2 By path", text)
        self.assertIn("example/desktop#4 By nested path", text)
        self.assertIn("## desktop (1 PRs)", text)
        self.assertEqual(self.run_report("--history", "old-hubs")[1], text)
        self.assertIn("## desktop (1 PRs)", self.run_report("--history", "mask")[1])
        self.assertEqual(self.run_report("--history", "nothing")[0], 2)

    def test_unfiled_lists_only_app_changes_without_a_layer(self):
        self.desktop.pull(1, "Loose change", [("Edit", {"ts/loose.ts": "1"})])
        self.desktop.pull(2, "Only a test", [("Edit", {"ts/test-node/loose_test.std.ts": "1"})])
        self.desktop.pull(3, "Only docs", [("Edit", {"docs/a.md": "1"})])
        self.desktop.pull(4, "Filed", [("Edit", {"ts/hubs/New.tsx": "1"})])
        text = self.run_report("--unfiled")[1]
        self.assertIn("## desktop (1 PRs)", text)
        self.assertIn("example/desktop#1 Loose change", text)

    def test_an_app_without_a_catalog_is_named(self):
        self.desktop.git("rm", "-q", "tooling/layers.toml")
        self.desktop.commit("Drop catalog", {})
        status, text = self.run_report()
        self.assertEqual(status, 2)
        self.assertIn("example/desktop main has no tooling/layers.toml", text)


class CommittedConfigTest(unittest.TestCase):
    def test_committed_decisions_are_well_formed(self):
        config = report.load_config()
        self.assertEqual(set(config["clients"]), {"android", "desktop"})
        self.assertTrue(config["shared_file"])

    def test_rejects_unknown_clients_duplicates_and_missing_reasons(self):
        for extra, message in (
            ('[[not_needed]]\nclient = "ios"\nreason = "x"\nfeatures = ["a"]\n', "unknown client ios"),
            ('[[not_needed]]\nclient = "desktop"\nreason = "x"\nfeatures = ["a", "a"]\n', "listed twice"),
            ('[[not_needed]]\nclient = "desktop"\nreason = ""\nfeatures = ["a"]\n', "needs a reason"),
        ):
            with self.subTest(message), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "parity.toml"
                path.write_text(CONFIG + extra, encoding="utf-8")
                with self.assertRaisesRegex(report.ParityError, message):
                    report.load_config(path)


if __name__ == "__main__":
    unittest.main()
