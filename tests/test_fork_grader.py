# Copyright 2026 Collie contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Unit and end-to-end tests for the canonical zero-dependency fork grader."""
from __future__ import annotations

import base64
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import MagicMock, patch


REPO_ROOT = Path(__file__).resolve().parents[1]
GRADER_DIR = REPO_ROOT / "tools" / "fork-grader"
if str(GRADER_DIR) not in sys.path:
    sys.path.insert(0, str(GRADER_DIR))

import backtest_rebase_grade as backtest  # noqa: E402
import check_upstream_hotspots as hot  # noqa: E402
import fork_footprint as fp  # noqa: E402
import fork_grader_config as fg_config  # noqa: E402
import rebase_baselines as baselines  # noqa: E402
import rebase_grade as grade  # noqa: E402
import sync_vendor  # noqa: E402
import verify_vendored  # noqa: E402


SINGLE_CONFIG_TEMPLATE = """\
# Single-upstream test configuration (preserve this comment)
repo_label = "Collie Desktop"
fork_owned_label = "Collie-owned"
comment_marker = "<!-- collie-desktop-fork-footprint -->"
user_agent = "collie-desktop-fork-footprint"
policy_check_name = "Fork footprint (advisory)"
reasons_env = "COLLIE_PR_BODY"
docs_ref = "docs/SOFT-FORK-ARCHITECTURE.md"

[upstreams.signal]
repository = "signalapp/Signal-Desktop"
display_name = "Signal Desktop"
trailers = [
    "^Upstream: signalapp/Signal-Desktop[ \\\\t]+(.+)$",
    "Signal-Upstream:",
]
fork_bases = [{fork_bases}]

{pins_block}

[hotspot]
primary_lineage = "signal"
source_suffixes = [".ts", ".js", ".css"]
generated_path_regex = "^(?:.+/)?pnpm-lock\\\\.yaml$"
fork_owned_prefixes = ["tooling/", "docs/", ".github/"]
fork_owned_paths = []
decision_regex = "\\\\b(?:if|switch|for|while|catch)\\\\s*\\\\(|&&|\\\\|\\\\|"
days = 180
min_commits = 2
max_busy_hunks = 2
max_other_hunks = 4
max_replaced = 6

[paths]
runtime_suffixes = [".ts", ".js", ".json"]
runtime_exclude_prefixes = ["docs/", "tooling/", ".github/", "test/"]
localization_regex = "^_locales/[^/]+/messages\\\\.json$"
test_regex = "[._]test\\\\."
non_code_advice_prefixes = ["fastlane/"]
non_code_advice_paths = ["README.md"]
lockfile_paths = ["gradle/verification-metadata.xml"]
lockfile_names = ["Cargo.lock", "pnpm-lock.yaml"]
security_regex = "(trust|credential|secret|crypto|ipc|sandbox)"

[paths.domain_hints.D1]
title = "IPC and sandbox"
keywords = ["ipc", "sandbox"]

[paths.domain_hints.D6]
title = "Signal Desktop merge seams"
keywords = [""]
"""

DUAL_CONFIG_TEMPLATE = """\
repo_label = "Collie"
fork_owned_label = "Collie-owned"
comment_marker = "<!-- collie-fork-footprint -->"
user_agent = "collie-fork-footprint"
policy_check_name = "Fork footprint (advisory)"
reasons_env = "COLLIE_PR_BODY"

[upstreams.signal]
repository = "signalapp/Signal-Android"
display_name = "Signal"
fork_bases = []

[[upstreams.signal.pins]]
ref = "v8.19.2"
commit = "{signal_pin}"

[upstreams.molly]
repository = "mollyim/mollyim-android"
display_name = "Molly"
fork_bases = []

[hotspot]
primary_lineage = "signal"
source_suffixes = [".java", ".kt"]
generated_path_regex = "^(?:gradle/verification-metadata\\\\.xml|.*/src/[^/]+/generated/.*)$"
fork_owned_prefixes = ["tooling/", "docs/", ".github/"]
fork_owned_paths = []
days = 180
min_commits = 2
max_busy_hunks = 2
max_other_hunks = 4
max_replaced = 6

[paths]
runtime_suffixes = [".java", ".kt", ".xml", ".json"]
runtime_exclude_prefixes = ["docs/", "tooling/", ".github/", "fastlane/"]
localization_regex = "/res/values[^/]*/(?:strings|plurals)[0-9]*\\\\.xml$"
test_regex = "/src/(?:test|androidTest|testFixtures)/"
non_code_advice_prefixes = ["fastlane/"]
non_code_advice_paths = ["README.md"]
lockfile_paths = ["gradle/verification-metadata.xml"]
lockfile_names = ["Cargo.lock"]
security_regex = "(trust|credential|secret|crypto|permission)"

[[paths.domain_hints]]
id = "D1"
title = "Push and relay"
keywords = ["push", "relay"]

[[paths.domain_hints]]
id = "D6"
title = "Signal and Molly merge seams"
keywords = [""]
"""


def _write_config(tmp: Path, text: str) -> Path:
    path = tmp / "fork_grader.toml"
    path.write_text(text, encoding="utf-8")
    return path


def _make_pins_block(lineage: str, pins: list[tuple[str, str]]) -> str:
    blocks = []
    for ref, oid in pins:
        blocks.append(f'[[upstreams.{lineage}.pins]]\nref = "{ref}"\ncommit = "{oid}"')
    return "\n\n".join(blocks)


def _git_repo(tmp: Path):
    repo = tmp / "repo"
    repo.mkdir()

    def run(*args: str, env: dict[str, str] | None = None) -> str:
        full_env = {**os.environ, **(env or {})}
        return subprocess.check_output(
            ["git", "-C", str(repo), *args],
            text=True,
            stderr=subprocess.PIPE,
            env=full_env,
        ).strip()

    run("init", "-b", "main")
    run("config", "user.name", "Tester")
    run("config", "user.email", "tester@example.invalid")
    run("config", "commit.gpgsign", "false")

    def write(rel: str, content: str) -> None:
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    def commit(message: str, *, date: str | None = None) -> str:
        run("add", "-A")
        env = {"GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date} if date else None
        run("commit", "-m", message, env=env)
        return run("rev-parse", "HEAD")

    return repo, run, write, commit


class ConfigTests(unittest.TestCase):
    def test_single_and_dual_config_loading_and_env_override(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            oid_a = "a" * 40
            oid_b = "b" * 40
            single_path = _write_config(
                tmp,
                SINGLE_CONFIG_TEMPLATE.format(
                    fork_bases=f'"{oid_a}"',
                    pins_block=_make_pins_block("signal", [("v8.39.0-alpha.1", oid_a)]),
                ),
            )
            with patch.dict(os.environ, {fg_config.CONFIG_ENV: str(single_path)}):
                cfg = fg_config.load_config()
            self.assertEqual(cfg.repo_label, "Collie Desktop")
            self.assertEqual(cfg.lineage_keys, ("signal",))
            self.assertEqual(cfg.primary_upstream.display_name, "Signal Desktop")
            self.assertEqual(
                cfg.match_upstream_trailer("Merge\n\nUpstream: signalapp/Signal-Desktop v8.40.0\n"),
                ("signal", "signalapp/Signal-Desktop", "v8.40.0"),
            )
            self.assertEqual(
                cfg.match_upstream_trailer("Merge\n\nSignal-Upstream: v8.40.0-alpha.1\n"),
                ("signal", "signalapp/Signal-Desktop", "v8.40.0-alpha.1"),
            )
            self.assertTrue(cfg.is_generated("pnpm-lock.yaml"))
            self.assertTrue(cfg.is_generated("packages/a/Cargo.lock"))
            self.assertTrue(cfg.is_generated("gradle/verification-metadata.xml"))
            self.assertTrue(cfg.paths.is_non_code_advice("README.md"))
            self.assertTrue(cfg.paths.is_non_code_advice("fastlane/metadata/en-US/title.txt"))
            self.assertFalse(cfg.paths.is_non_code_advice("src/app.ts"))

            dual_path = tmp / "dual.toml"
            dual_path.write_text(DUAL_CONFIG_TEMPLATE.format(signal_pin=oid_b), encoding="utf-8")
            dual = fg_config.load_config(dual_path)
            self.assertEqual(dual.lineage_keys, ("signal", "molly"))
            self.assertEqual(dual.lineage_names, {"signal": "Signal", "molly": "Molly"})
            self.assertEqual([d.id for d in dual.paths.domain_hints], ["D1", "D6"])
            self.assertEqual(
                dual.match_upstream_trailer("Upstream: mollyim/mollyim-android main@1234"),
                ("molly", "mollyim/mollyim-android", "main@1234"),
            )

    def test_invalid_configs_fail_loudly(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            bad_cases = [
                ("missing.toml", None),
                ("bad_toml.toml", "not valid = [toml"),
                ("no_upstreams.toml", 'repo_label = "X"\ncomment_marker = "m"\nuser_agent = "u"\n[hotspot]\n[paths]\n'),
                (
                    "bad_primary.toml",
                    SINGLE_CONFIG_TEMPLATE.format(fork_bases="", pins_block="").replace(
                        'primary_lineage = "signal"', 'primary_lineage = "missing"'
                    ),
                ),
                (
                    "bad_regex_trailer.toml",
                    SINGLE_CONFIG_TEMPLATE.format(fork_bases="", pins_block="").replace(
                        '"^Upstream: signalapp/Signal-Desktop[ \\\\t]+(.+)$"', '"^Upstream: no-capture"'
                    ),
                ),
            ]
            for name, content in bad_cases:
                target = tmp / name
                if content is not None:
                    target.write_text(content, encoding="utf-8")
                with self.assertRaises(fg_config.ConfigError, msg=name):
                    fg_config.load_config(target)


class SingleUpstreamEndToEndTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.repo, self.git, self.write, self.commit = _git_repo(self.root)
        self.addCleanup(patch.stopall)
        patch.object(fp, "REPO", self.repo).start()
        patch.object(hot, "REPO_DIR", self.repo).start()

        # Build upstream commit history where ts/busy.ts is touched twice in window.
        self.write("ts/busy.ts", "export const a = 1;\nexport const b = 2;\nexport const c = 3;\n")
        self.write("ts/quiet.ts", "export function ok() { return 1; }\n")
        self.write("README.md", "upstream intro\nline two\n")
        self.write("pnpm-lock.yaml", "lockfileVersion: 9.0\n")
        self.write("fastlane/metadata/en-US/desc.txt", "upstream desc\n")
        self.write("_locales/en/messages.json", '{"hi": {"message": "Hi"}}\n')
        self.write("tooling/ci/placeholder.py", "# owned\n")
        self.write("docs/note.md", "# doc\n")
        self.pin_only_base = self.commit("upstream base", date="2026-12-01T10:00:00+00:00")

        self.write("ts/busy.ts", "export const a = 1;\nexport const b = 2;\nexport const c = 3;\n// c2\n")
        self.fork_base = self.commit("upstream v8.39.0", date="2026-12-05T10:00:00+00:00")

        self.config_path = _write_config(
            self.root,
            SINGLE_CONFIG_TEMPLATE.format(
                fork_bases=f'"{self.fork_base}"',
                pins_block=_make_pins_block(
                    "signal",
                    [("v8.38.0", self.pin_only_base), ("v8.39.0", self.fork_base)],
                ),
            ),
        )
        patch.dict(os.environ, {fg_config.CONFIG_ENV: str(self.config_path)}).start()
        self.cfg = fg_config.load_config()

    def test_fork_base_fallback_hotspot_and_grade(self):
        # No recorded merges yet; hotspot checker and grader must fall back to fork_base.
        self.git("checkout", "-b", "feat/edit-busy")
        self.write(
            "ts/busy.ts",
            "export const a = 10;\nexport const b = 20;\nexport const c = 30;\n// c2\n// extra1\nif (a) {}\n",
        )
        self.write("README.md", "upstream intro\nfork block line\n")
        self.write("pnpm-lock.yaml", "lockfileVersion: 9.1\n")
        head = self.commit("edit busy, readme, and lockfile")

        out = io.StringIO()
        ok = hot.check(self.fork_base, head, "", out=out, config=self.cfg)
        self.assertTrue(ok)
        self.assertIn("fork-base@", out.getvalue())

        # Push busy.ts over the 2-hunk limit by making 3 separated hunks.
        self.write(
            "ts/busy.ts",
            "export const a = 10;\nexport const b = 2;\nexport const c = 30;\n// c2\n// extra1\nif (a) {}\n",
        )
        head_over = self.commit("spread edits across busy file")
        out_fail = io.StringIO()
        ok_fail = hot.check(self.fork_base, head_over, "", out=out_fail, config=self.cfg)
        self.assertFalse(ok_fail)
        self.assertIn("Hotspot: ts/busy.ts", out_fail.getvalue())

        # Providing a valid comparison block satisfies the check.
        reasons = (
            "Hotspot: ts/busy.ts\n"
            "Choice: Kept the narrow helper hook directly beside the upstream export.\n"
            "Alternative: Extracting a wrapper module adds extra indirection and churn.\n"
            "Compatibility: The small hook stays localized and conflicts remain trivial.\n"
            "Evidence: Focused unit tests verify both upstream and Collie paths pass.\n"
        )
        out_pass = io.StringIO()
        self.assertTrue(hot.check(self.fork_base, head_over, reasons, out=out_pass, config=self.cfg))

        # Rebase grade uses verified fork_base -> authoritative S-F grade + advice.
        report = grade.analyze(fp, self.fork_base, head, config=self.cfg)
        self.assertEqual(report["evidence_status"], "fork_base")
        self.assertIn(report["grade"], grade.GRADES)
        self.assertEqual(report["generated"], 1)
        rendered = "\n".join(grade.render(report, fp.inline_code, config=self.cfg))
        self.assertIn("1 generated file to regenerate, not merge by hand", rendered)
        self.assertIn("keep fork text in one block; don't extract code.", rendered)
        self.assertNotIn("don't extract code..", rendered)
        self.assertEqual(grade.path_advice([{"path": "fastlane/a.txt", "opaque": False, "copied": False, "localization": False, "deleted_file": False, "prior_conflicts": 0, "churn": 0}], config=self.cfg), "keep fork text in one block; don't extract code.")

    def test_unverified_reachable_release_returns_question_mark_estimate(self):
        unverified_cfg_path = _write_config(
            self.root,
            SINGLE_CONFIG_TEMPLATE.format(
                fork_bases="",
                pins_block=_make_pins_block("signal", [("v8.38.0", self.pin_only_base)]),
            ),
        )
        unverified_cfg = fg_config.load_config(unverified_cfg_path)
        rec = baselines.recover(fp, self.fork_base, "signal", config=unverified_cfg)
        self.assertEqual(rec["source"], "reachable_release")

        self.git("checkout", "-b", "feat/tiny")
        self.write("ts/quiet.ts", "export function ok() { return 2; }\n")
        head = self.commit("tiny edit")
        report = grade.analyze(fp, self.fork_base, head, config=unverified_cfg)
        self.assertEqual(report["evidence_status"], "recovered")
        self.assertEqual(report["grade"], "?")
        self.assertIn(report["estimated_grade"], grade.GRADES[grade.GRADES.index("A"):])

    def test_legacy_signal_upstream_trailer_and_single_parent_detection(self):
        self.git("checkout", "-b", "upstream-next", self.fork_base)
        self.write("ts/quiet.ts", "export function ok() { return 1; }\n// upstream change\n")
        self.write("ts/new_ipc.ts", "export const ipcSecret = 'token';\n")
        upstream_next = self.commit("upstream v8.40.0", date="2026-12-10T10:00:00+00:00")

        self.git("checkout", "main")
        self.write("ts/fork_only.ts", "export const fork = true;\n")
        self.commit("fork commit with bogus trailer\n\nSignal-Upstream: v8.40.0-fake\n")

        flagged = fp.suspicious_upstream_trailers("main", base=self.fork_base, config=self.cfg)
        self.assertEqual(len(flagged), 1)
        self.assertEqual(flagged[0]["ref"], "v8.40.0-fake")

        self.git("merge", "--no-ff", upstream_next, "-m", "Merge Signal Desktop\n\nSignal-Upstream: v8.40.0-alpha.1\n")
        merge_sha = self.git("rev-parse", "HEAD")

        merges = fp.upstream_merges(merge_sha, config=self.cfg)
        self.assertEqual(len(merges), 1)
        self.assertEqual(merges[0]["commit"], merge_sha)
        self.assertEqual(merges[0]["ref"], "v8.40.0-alpha.1")

        # Upgrade PR report prints runnable --integrations --history BASE..HEAD command.
        upgrade_grade = grade.analyze(fp, self.fork_base, merge_sha, config=self.cfg)
        self.assertEqual(upgrade_grade["grade"], "?")
        self.assertIn(f"--integrations --history {self.fork_base[:12]}..{merge_sha[:12]}", upgrade_grade["reason"])

        # pr_markdown surfaces suspicious single-parent trailer note.
        ent = fp.entanglement(self.fork_base, merge_sha, history_ref=self.fork_base, config=self.cfg)
        md = fp.pr_markdown(ent, config=self.cfg)
        self.assertIn("Single-parent commits carrying an upstream trailer", md)

    def test_backtest_samples_stops_at_pins_and_outcomes_filter(self):
        # Create an accepted PR merge between fork_base and an upstream upgrade merge.
        self.git("checkout", "-b", "upstream-v40", self.fork_base)
        self.write("ts/busy.ts", "export const a = 999;\nexport const b = 2;\nexport const c = 3;\n// c2\n")
        upstream_v40 = self.commit("upstream v8.40.0", date="2026-12-10T10:00:00+00:00")

        self.git("checkout", "main")
        self.git("checkout", "-b", "pr/101")
        self.write("ts/busy.ts", "export const a = 42;\nexport const b = 2;\nexport const c = 3;\n// c2\n")
        self.commit("pr 101 change")
        self.git("checkout", "main")
        self.git("merge", "--no-ff", "pr/101", "-m", "Merge pull request #101 from fork/pr-101")

        # Add a merge commit BEFORE fork_base? We already sit on fork_base; verify stop_refs include fork_base & upstream parent.
        self.git("merge", "--no-ff", "-s", "ours", upstream_v40, "-m", "Merge Signal v8.40.0\n\nUpstream: signalapp/Signal-Desktop v8.40.0\n")
        upgrade_commit = self.git("rev-parse", "HEAD")

        found = list(backtest.samples(upgrade_commit, per_window=5, windows=1, config=self.cfg))
        self.assertEqual([item["pr"] for item in found], [101])
        self.assertEqual(found[0]["upstream"], upstream_v40)

        # Verify --integrations --history BASE..HEAD works end-to-end via CLI.
        stdout = io.StringIO()
        with patch("sys.stdout", stdout):
            rc = backtest.main(["--integrations", "--history", f"{self.fork_base}..{upgrade_commit}"])
        self.assertEqual(rc, 0)
        line = json.loads(stdout.getvalue().strip())
        self.assertEqual(line["merge"]["commit"], upgrade_commit)

        # Outcome table includes full & fork_base, skips recovered & "?".
        mag_more = {"totals": {"new_paths": 1, "unknown_paths": 0}, "paths": []}
        mag_clean = {"totals": {"new_paths": 0, "unknown_paths": 0}, "paths": []}
        results = [
            {"pr": 1, "lineage": "signal", "upgrade": "u1", "grade": "B", "lineage_grade": "B", "evidence_status": "full", "magnitude": mag_more},
            {"pr": 2, "lineage": "signal", "upgrade": "u1", "grade": "A", "lineage_grade": "A", "evidence_status": "fork_base", "magnitude": mag_clean},
            {"pr": 3, "lineage": "signal", "upgrade": "u1", "grade": "A", "lineage_grade": "A", "evidence_status": "recovered", "magnitude": mag_more},
            {"pr": 4, "lineage": "signal", "upgrade": "u1", "grade": "?", "lineage_grade": "B", "evidence_status": "full", "magnitude": mag_more},
        ]
        table = backtest.outcome_table(results, upgrade_commit)
        self.assertEqual(table["lineages"]["signal"]["grades"], {
            "A": {"measured": 1, "more_work": 0, "unknown": 0},
            "B": {"measured": 1, "more_work": 1, "unknown": 0},
        })


class DualUpstreamEndToEndTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.repo, self.git, self.write, self.commit = _git_repo(self.root)
        self.addCleanup(patch.stopall)
        patch.object(fp, "REPO", self.repo).start()
        patch.object(hot, "REPO_DIR", self.repo).start()

        self.write("app/src/main/Shared.kt", "class Shared { val x = 1 }\n")
        self.write("app/src/main/Push.kt", "class Push { val p = 1 }\n")
        self.write("app/src/main/res/values/strings.xml", "<resources><string name='a'>A</string></resources>\n")
        self.signal_base = self.commit("signal v8.19.2", date="2026-11-01T10:00:00+00:00")

        self.git("checkout", "-b", "molly", self.signal_base)
        self.write("app/src/main/Push.kt", "class Push { val p = 2 }\n")
        self.write("app/src/main/MollyOnly.kt", "class MollyOnly { val m = 1 }\n")
        self.molly_base = self.commit("molly v8.19.2-4", date="2026-11-02T10:00:00+00:00")

        self.git("checkout", "main")
        self.git("merge", "--no-ff", self.signal_base, "-m", "Merge Signal\n\nUpstream: signalapp/Signal-Android v8.19.2\n")
        # Create a recorded Signal merge commit even though signal_base is ancestor via --allow-unrelated or separate branch.
        self.git("checkout", "--orphan", "fork-root")
        self.git("rm", "-rf", ".")
        self.write("README.md", "Collie root\n")
        self.commit("collie root")
        self.git("branch", "-f", "main", "fork-root")
        self.git("checkout", "main")
        self.git(
            "merge", "--allow-unrelated-histories", "--no-ff", self.signal_base,
            "-m", "Merge Signal v8.19.2\n\nUpstream: signalapp/Signal-Android v8.19.2\n",
        )
        self.git(
            "merge", "--no-ff", self.molly_base,
            "-m", "Merge Molly v8.19.2-4\n\nUpstream: mollyim/mollyim-android v8.19.2-4\n\n"
            "Conflicts at merge time:\n- app/src/main/Shared.kt (both modified)\n",
        )
        self.base_head = self.git("rev-parse", "HEAD")

        self.config_path = _write_config(
            self.root,
            DUAL_CONFIG_TEMPLATE.format(signal_pin=self.signal_base),
        )
        patch.dict(os.environ, {fg_config.CONFIG_ENV: str(self.config_path)}).start()
        self.cfg = fg_config.load_config()

    def test_dual_provenance_dossiers_entanglement_and_grade(self):
        self.git("checkout", "-b", "feat/relay")
        self.write("app/src/main/CollieRelay.kt", "class CollieRelay {}\n")
        self.write("app/src/main/Push.kt", "class Push { val p = 3 }\n")
        head = self.commit("add relay and modify push")

        # Secondary upstream (Molly-only) source file must be budgeted in upstream_sources().
        sources = hot.upstream_sources(self.base_head, self.signal_base, config=self.cfg)
        self.assertIn("app/src/main/MollyOnly.kt", sources)
        self.git("checkout", "-b", "feat/molly-only", self.base_head)
        self.write("app/src/main/MollyOnly.kt", "class MollyOnly { val m = 2 }\n")
        molly_head = self.commit("edit molly-only file")
        _, busy_rows = hot.busy_file_edits(self.base_head, molly_head, config=self.cfg)
        self.assertIn("app/src/main/MollyOnly.kt", {row.path for row in busy_rows})
        self.git("checkout", "feat/relay")

        signal_tree = fp.tree_blobs(self.signal_base)
        molly_tree = fp.tree_blobs(self.molly_base)
        head_tree = fp.tree_blobs(head)
        upstream_trees = {"signal": signal_tree, "molly": molly_tree}

        self.assertEqual(fp.provenance("app/src/main/CollieRelay.kt", head_tree, upstream_trees, config=self.cfg), "collie-original")
        self.assertEqual(fp.provenance("app/src/main/Push.kt", head_tree, upstream_trees, config=self.cfg), "collie-modified")
        self.assertEqual(fp.provenance("app/src/main/Shared.kt", head_tree, upstream_trees, config=self.cfg), "signal-inherited")
        self.assertEqual(
            fp.provenance("app/src/main/Push.kt", molly_tree, upstream_trees, config=self.cfg),
            "molly-inherited",
        )
        self.assertEqual(
            fp.provenance(
                "app/src/main/Shared.kt",
                head_tree,
                upstream_trees,
                seam_paths={"app/src/main/Shared.kt": {head_tree["app/src/main/Shared.kt"]}},
                config=self.cfg,
            ),
            "upgrade-seam",
        )

        # Dossiers and entanglement work cleanly for dual upstreams.
        dossier_dir = self.root / "dossiers"
        idx = fp.dossiers(head, dossier_dir, config=self.cfg)
        self.assertTrue((dossier_dir / "INDEX.md").is_file())
        self.assertEqual(idx["provenance_counts"]["collie-original"], 1)
        self.assertEqual(idx["provenance_counts"]["collie-modified"], 1)
        d1_md = (dossier_dir / "d1.md").read_text(encoding="utf-8")
        self.assertNotIn("``", d1_md)
        self.assertIn("- `app/src/main/CollieRelay.kt` — collie-original", d1_md)

        ent = fp.entanglement(self.base_head, head, history_ref=self.base_head, config=self.cfg)
        self.assertEqual(ent["drift_intersection"], ["app/src/main/Push.kt"])

        # Rebase grade reports full dual-lineage evidence.
        report = grade.analyze(fp, self.base_head, head, config=self.cfg)
        self.assertEqual(report["evidence_status"], "full")
        self.assertEqual(set(report["lineages"].keys()), {"signal", "molly"})
        self.assertIn(report["grade"], grade.GRADES)
        rendered = "\n".join(grade.render(report, fp.inline_code, config=self.cfg))
        self.assertIn("Signal v8.19.2", rendered)
        self.assertIn("Molly v8.19.2-4", rendered)


class VendoringTests(unittest.TestCase):
    def test_sync_and_verify_vendored_roundtrip_and_failures(self):
        with tempfile.TemporaryDirectory() as raw:
            target = Path(raw) / "downstream"
            ci_dir = target / "tooling" / "ci"
            ci_dir.mkdir(parents=True)
            config_text = SINGLE_CONFIG_TEMPLATE.format(fork_bases="", pins_block="")
            config_path = ci_dir / "fork_grader.toml"
            config_path.write_text(config_text, encoding="utf-8")

            fake_commit = "1234567890abcdef1234567890abcdef12345678"
            hashes = sync_vendor.sync_vendor(target, canonical_dir=GRADER_DIR, commit=fake_commit)
            self.assertEqual(set(hashes.keys()), set(sync_vendor.CANONICAL_FILES))

            updated_text = config_path.read_text(encoding="utf-8")
            self.assertIn("# Single-upstream test configuration (preserve this comment)", updated_text)
            parsed = tomllib.loads(updated_text)
            self.assertEqual(parsed["vendor"]["commit"], fake_commit)
            self.assertEqual(parsed["vendor"]["files"], hashes)

            # Verify exact pass (with and without --canonical-dir).
            self.assertEqual(verify_vendored.verify(config_path), [])
            self.assertEqual(verify_vendored.verify(config_path, canonical_dir=GRADER_DIR), [])

            # Vendored copy must work standalone without collie-release-engineering on sys.path.
            env = {k: v for k, v in os.environ.items() if k not in (fg_config.CONFIG_ENV, "PYTHONPATH")}
            proc = subprocess.run(
                [sys.executable, str(ci_dir / "verify_vendored.py")],
                cwd=target,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)

            # Tampered file fails verification.
            (ci_dir / "rebase_grade.py").write_text("# tampered\n", encoding="utf-8")
            problems = verify_vendored.verify(config_path)
            self.assertTrue(any("sha256 mismatch" in p for p in problems))

            # Missing file fails verification.
            (ci_dir / "rebase_baselines.py").unlink()
            problems = verify_vendored.verify(config_path)
            self.assertTrue(any("missing vendored file" in p for p in problems))

            # Symlink is rejected.
            (ci_dir / "rebase_baselines.py").symlink_to(GRADER_DIR / "rebase_baselines.py")
            problems = verify_vendored.verify(config_path)
            self.assertTrue(any("symlink" in p for p in problems))

            # Path traversal filename is rejected.
            bad_cfg = ci_dir / "bad.toml"
            bad_cfg.write_text(
                f'[vendor]\ncommit = "{fake_commit}"\n[vendor.files]\n"../evil.py" = "{"0" * 64}"\n',
                encoding="utf-8",
            )
            problems = verify_vendored.verify(bad_cfg)
            self.assertTrue(any("invalid filename" in p for p in problems))

    def test_verify_rejects_omitted_canonical_bad_commit_and_nul_filename(self):
        with tempfile.TemporaryDirectory() as raw:
            target = Path(raw) / "downstream"
            ci_dir = target / "tooling" / "ci"
            ci_dir.mkdir(parents=True)
            config_text = SINGLE_CONFIG_TEMPLATE.format(fork_bases="", pins_block="")
            config_path = ci_dir / "fork_grader.toml"
            config_path.write_text(config_text, encoding="utf-8")
            fake_commit = "1234567890abcdef1234567890abcdef12345678"
            hashes = sync_vendor.sync_vendor(target, canonical_dir=GRADER_DIR, commit=fake_commit)

            # Omitted canonical file (verify_vendored.py itself) is rejected.
            incomplete_lines = [
                config_text,
                "[vendor]",
                f'commit = "{fake_commit}"',
                "[vendor.files]",
                *[f'"{name}" = "{digest}"' for name, digest in sorted(hashes.items()) if name != "verify_vendored.py"],
            ]
            incomplete_cfg = ci_dir / "incomplete.toml"
            incomplete_cfg.write_text("\n".join(incomplete_lines) + "\n", encoding="utf-8")
            problems = verify_vendored.verify(incomplete_cfg)
            self.assertTrue(any("missing canonical file" in p and "verify_vendored.py" in p for p in problems))
            with self.assertRaises(fg_config.ConfigError):
                fg_config.load_config(incomplete_cfg)

            # Bad vendor.commit is rejected.
            bad_commit_cfg = ci_dir / "bad_commit.toml"
            bad_commit_lines = [
                config_text,
                "[vendor]",
                'commit = "not-a-sha"',
                "[vendor.files]",
                *[f'"{name}" = "{digest}"' for name, digest in sorted(hashes.items())],
            ]
            bad_commit_cfg.write_text("\n".join(bad_commit_lines) + "\n", encoding="utf-8")
            problems = verify_vendored.verify(bad_commit_cfg)
            self.assertTrue(any("vendor.commit" in p for p in problems))

            # NUL byte filename is rejected by both verifier and config loader.
            nul_cfg = ci_dir / "nul.toml"
            nul_lines = [
                config_text,
                "[vendor]",
                f'commit = "{fake_commit}"',
                "[vendor.files]",
                *[f'"{name}" = "{digest}"' for name, digest in sorted(hashes.items())],
                f'"evil\\u0000.py" = "{"0" * 64}"',
            ]
            nul_cfg.write_text("\n".join(nul_lines) + "\n", encoding="utf-8")
            problems = verify_vendored.verify(nul_cfg)
            self.assertTrue(any("invalid filename" in p for p in problems))
            with self.assertRaises(fg_config.ConfigError):
                fg_config.load_config(nul_cfg)

    def test_sync_vendor_rejects_symlinks_and_escapes_and_handles_quoted_headers(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            outside = root / "outside"
            outside.mkdir()
            target = root / "downstream"
            ci_dir = target / "tooling" / "ci"
            ci_dir.mkdir(parents=True)
            fake_commit = "1234567890abcdef1234567890abcdef12345678"

            # Escaping target_subdir is rejected.
            with self.assertRaises(ValueError):
                sync_vendor.sync_vendor(target, canonical_dir=GRADER_DIR, commit=fake_commit, target_subdir="../outside")

            # Symlink dest_dir is rejected.
            link_dir = target / "tooling" / "linked_ci"
            link_dir.symlink_to(outside)
            with self.assertRaises(ValueError):
                sync_vendor.sync_vendor(target, canonical_dir=GRADER_DIR, commit=fake_commit, target_subdir="tooling/linked_ci")

            # Symlink config_path is rejected.
            real_cfg = outside / "fork_grader.toml"
            real_cfg.write_text(SINGLE_CONFIG_TEMPLATE.format(fork_bases="", pins_block=""), encoding="utf-8")
            cfg_path = ci_dir / "fork_grader.toml"
            cfg_path.symlink_to(real_cfg)
            with self.assertRaises(ValueError):
                sync_vendor.sync_vendor(target, canonical_dir=GRADER_DIR, commit=fake_commit)
            cfg_path.unlink()

            # Quoted/spaced [vendor] / [vendor.files] with CRLF preserves non-vendor data.
            crlf_cfg = (
                SINGLE_CONFIG_TEMPLATE.format(fork_bases="", pins_block="")
                + '\n[ "vendor" ]\ncommit = "old"\n[ "vendor" . "files" ] # comment\n"x.py" = "0"\n'
            ).replace("\n", "\r\n")
            cfg_path.write_bytes(crlf_cfg.encode("utf-8"))
            orig_non_vendor = {k: v for k, v in tomllib.loads(crlf_cfg).items() if k != "vendor"}
            with self.assertRaises(ValueError):
                sync_vendor.sync_vendor(target, canonical_dir=GRADER_DIR, commit=fake_commit, source_repo='bad"repo')
            sync_vendor.sync_vendor(target, canonical_dir=GRADER_DIR, commit=fake_commit)
            updated_text = cfg_path.read_text(encoding="utf-8")
            self.assertEqual(
                {k: v for k, v in tomllib.loads(updated_text).items() if k != "vendor"},
                orig_non_vendor,
            )

            # Symlink dst file is rejected.
            dst_file = ci_dir / "rebase_grade.py"
            dst_file.unlink()
            dst_file.symlink_to(GRADER_DIR / "rebase_grade.py")
            with self.assertRaises(ValueError):
                sync_vendor.sync_vendor(target, canonical_dir=GRADER_DIR, commit=fake_commit)
            dst_file.unlink()

            # Symlink src file is rejected.
            fake_canon = root / "canon"
            fake_canon.mkdir()
            for name in sync_vendor.CANONICAL_FILES:
                src = fake_canon / name
                if name == "rebase_grade.py":
                    src.symlink_to(GRADER_DIR / name)
                else:
                    src.write_bytes((GRADER_DIR / name).read_bytes())
            with self.assertRaises(ValueError):
                sync_vendor.sync_vendor(target, canonical_dir=fake_canon, commit=fake_commit)


class ValidateWorkflowRunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.repo, self.git, self.write, self.commit = _git_repo(self.root)
        self.addCleanup(patch.stopall)
        patch.object(fp, "REPO", self.repo).start()
        self.config_path = _write_config(self.root, SINGLE_CONFIG_TEMPLATE.format(fork_bases="", pins_block=""))
        self.cfg = fg_config.load_config(self.config_path)
        self.base_sha = "1" * 40
        self.head_sha = "2" * 40
        self.merge_sha = "3" * 40
        self.event = {
            "workflow_run": {
                "id": 77,
                "event": "pull_request",
                "head_repository": {"full_name": "fork-owner/collie"},
                "head_branch": "fix-bug",
                "head_sha": self.head_sha,
            }
        }
        self.meta = {
            "pr_number": 12,
            "run_id": 77,
            "run_head_sha": self.head_sha,
            "base_sha": self.base_sha,
            "head_sha": self.head_sha,
            "merge_sha": self.merge_sha,
        }

    def _mock_response(self, payload):
        resp = MagicMock()
        resp.__enter__.return_value = io.BytesIO(json.dumps(payload).encode("utf-8"))
        resp.__exit__.return_value = False
        return resp

    def test_deleted_fork_repo_none_does_not_crash(self):
        prs = [{
            "number": 12,
            "head": {"sha": self.head_sha, "repo": None},
            "base": {"sha": self.base_sha, "repo": {"full_name": "0cwa/collie"}},
        }]
        with patch.object(fp, "urlopen", return_value=self._mock_response(prs)):
            self.assertIsNone(fp.validate_workflow_run(self.event, self.meta, "0cwa/collie", "tok", config=self.cfg))

    def test_early_base_sha_mismatch_skips_git_fetch(self):
        prs = [{
            "number": 12,
            "head": {"sha": self.head_sha, "repo": {"full_name": "fork-owner/collie"}},
            "base": {"sha": "9" * 40, "repo": {"full_name": "0cwa/collie"}},
        }]
        with patch.object(fp, "urlopen", return_value=self._mock_response(prs)), \
             patch.object(subprocess, "run") as mock_run:
            self.assertIsNone(fp.validate_workflow_run(self.event, self.meta, "0cwa/collie", "tok", config=self.cfg))
            mock_run.assert_not_called()

    def test_conditional_unshallow_flag(self):
        pr_obj = {
            "number": 12,
            "state": "open",
            "head": {"sha": self.head_sha, "repo": {"full_name": "fork-owner/collie"}},
            "base": {"sha": self.base_sha, "repo": {"full_name": "0cwa/collie"}},
        }
        for is_shallow, expect_flag in ((False, False), (True, True)):
            responses = [self._mock_response([pr_obj]), self._mock_response(pr_obj)]
            with patch.object(fp, "urlopen", side_effect=responses), \
                 patch.object(fp, "git", return_value=b"true\n" if is_shallow else b"false\n"), \
                 patch.object(subprocess, "run") as mock_run, \
                 patch.object(subprocess, "check_output", side_effect=[self.merge_sha + "\n", f"{self.base_sha} {self.head_sha}\n"]):
                result = fp.validate_workflow_run(self.event, self.meta, "0cwa/collie", "tok", config=self.cfg)
            self.assertEqual(result, {"pr_number": 12, "base_sha": self.base_sha, "head_sha": self.head_sha})
            fetch_cmd = mock_run.call_args[0][0]
            self.assertEqual("--unshallow" in fetch_cmd, expect_flag)

    def test_validate_workflow_run_rejects_bad_types_and_closed_pr(self):
        self.assertIsNone(fp.validate_workflow_run([], self.meta, "0cwa/collie", "tok", config=self.cfg))
        self.assertIsNone(fp.validate_workflow_run(self.event, [], "0cwa/collie", "tok", config=self.cfg))
        for bad_run_id in (None, True, 0):
            bad_event = {"workflow_run": {**self.event["workflow_run"], "id": bad_run_id}}
            bad_meta = {**self.meta, "run_id": bad_run_id}
            self.assertIsNone(fp.validate_workflow_run(bad_event, bad_meta, "0cwa/collie", "tok", config=self.cfg))
        for bad_pr in (True, 0):
            pr_obj = {
                "number": bad_pr,
                "state": "open",
                "head": {"sha": self.head_sha, "repo": {"full_name": "fork-owner/collie"}},
                "base": {"sha": self.base_sha, "repo": {"full_name": "0cwa/collie"}},
            }
            bad_meta = {**self.meta, "pr_number": bad_pr}
            with patch.object(fp, "urlopen", return_value=self._mock_response([pr_obj])):
                self.assertIsNone(fp.validate_workflow_run(self.event, bad_meta, "0cwa/collie", "tok", config=self.cfg))
        open_pr = {
            "number": 12,
            "state": "open",
            "head": {"sha": self.head_sha, "repo": {"full_name": "fork-owner/collie"}},
            "base": {"sha": self.base_sha, "repo": {"full_name": "0cwa/collie"}},
        }
        closed_pr = {**open_pr, "state": "closed"}
        with patch.object(fp, "urlopen", side_effect=[self._mock_response([open_pr]), self._mock_response(closed_pr)]), \
             patch.object(fp, "git", return_value=b"false\n"), \
             patch.object(subprocess, "run"), \
             patch.object(subprocess, "check_output", side_effect=[self.merge_sha + "\n", f"{self.base_sha} {self.head_sha}\n"]):
            self.assertIsNone(fp.validate_workflow_run(self.event, self.meta, "0cwa/collie", "tok", config=self.cfg))

    def test_sticky_comment_handles_none_body_and_user(self):
        pr_obj = {
            "base": {"sha": self.base_sha},
            "head": {"sha": self.head_sha},
        }
        comments = [
            {"id": 1, "body": None, "user": None},
            {"id": 2, "body": f"{self.cfg.comment_marker}\nold", "user": {"type": "Bot", "login": "github-actions[bot]"}},
        ]
        env = {"GITHUB_TOKEN": "tok", "GITHUB_REPOSITORY": "0cwa/collie", "PR_NUMBER": "12"}
        responses = [
            self._mock_response(pr_obj),
            self._mock_response(comments),
            self._mock_response(pr_obj),
            self._mock_response({"id": 2}),
        ]
        responses[1].__enter__.return_value.headers = {}
        with patch.dict(os.environ, env), patch.object(fp, "urlopen", side_effect=responses):
            result = fp.sticky_comment("body", self.base_sha, self.head_sha, config=self.cfg)
        self.assertEqual(result, {"id": 2})

    def test_post_report_uses_configured_marker(self):
        body = f"{self.cfg.comment_marker}\nBase: `{self.base_sha}`\nHead: `{self.head_sha}`\n"
        encoded = base64.b64encode(body.encode("utf-8")).decode("ascii")
        env = {
            "EXPECTED_REPOSITORY": "0cwa/collie",
            "EXPECTED_PR_NUMBER": "12",
            "EXPECTED_BASE_SHA": self.base_sha,
            "EXPECTED_HEAD_SHA": self.head_sha,
        }
        with patch.dict(os.environ, env), patch.object(fp, "sticky_comment", return_value={"id": 1}) as mock_comment:
            fp.post_report("0cwa/collie", "12", self.base_sha, self.head_sha, encoded, config=self.cfg)
            mock_comment.assert_called_once()
        bad_marker = f"{self.cfg.comment_marker}extra\nBase: `{self.base_sha}`\nHead: `{self.head_sha}`\n"
        bad_encoded = base64.b64encode(bad_marker.encode("utf-8")).decode("ascii")
        with patch.dict(os.environ, env), self.assertRaises(ValueError):
            fp.post_report("0cwa/collie", "12", self.base_sha, self.head_sha, bad_encoded, config=self.cfg)

    def test_help_works_without_config(self):
        env = {k: v for k, v in os.environ.items() if k != fg_config.CONFIG_ENV}
        for mod in (hot, backtest):
            with patch.dict(os.environ, env, clear=True), patch("sys.stdout", io.StringIO()):
                with self.assertRaises(SystemExit) as ctx:
                    mod.main(["--help"])
                self.assertEqual(ctx.exception.code, 0)

    def test_target_policy_matches_checks_checker_config_and_sibling_toml(self):
        here = Path(fp.__file__).resolve().parent
        checker_text = (here / "check_upstream_hotspots.py").read_text(encoding="utf-8")
        config_py_text = (here / "fork_grader_config.py").read_text(encoding="utf-8")
        mapping = {
            "tooling/ci/check_upstream_hotspots.py": checker_text,
            "tooling/ci/fork_grader_config.py": config_py_text,
        }
        with patch.object(fp, "ref_text", side_effect=lambda _base, path: mapping.get(path)):
            self.assertTrue(fp.target_policy_matches("base", config=self.cfg))
            mapping["tooling/ci/fork_grader_config.py"] = "# drifted\n"
            self.assertFalse(fp.target_policy_matches("base", config=self.cfg))

        # When cfg.path is a sibling fork_grader.toml, it must also match base.
        sibling_cfg = MagicMock()
        sibling_path = here / "fork_grader.toml"
        sibling_cfg.path = sibling_path
        mapping["tooling/ci/fork_grader_config.py"] = config_py_text
        mapping["tooling/ci/fork_grader.toml"] = "# drifted toml\n"
        real_is_file = Path.is_file
        real_read_text = Path.read_text
        with patch.object(fp, "ref_text", side_effect=lambda _base, path: mapping.get(path)), \
             patch.object(Path, "is_file", lambda p: True if p == sibling_path else real_is_file(p)), \
             patch.object(Path, "read_text", lambda p, *a, **kw: "# exact toml\n" if p == sibling_path else real_read_text(p, *a, **kw)):
            self.assertFalse(fp.target_policy_matches("base", config=sibling_cfg))
            mapping["tooling/ci/fork_grader.toml"] = "# exact toml\n"
            self.assertTrue(fp.target_policy_matches("base", config=sibling_cfg))


if __name__ == "__main__":
    unittest.main()
