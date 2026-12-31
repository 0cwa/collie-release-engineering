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


class LiveReplayAndCouplingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.repo, self.git, self.write, self.commit = _git_repo(self.root)
        self.addCleanup(patch.stopall)
        patch.object(fp, "REPO", self.repo).start()
        patch.object(hot, "REPO_DIR", self.repo).start()

        # Upstream baseline includes TS, Kotlin/Java, and Rust modules.
        self.write("ts/shared/util.ts", "export function helper() { return 1; }\nexport const line2 = 2;\n")
        self.write("ts/shared/index.ts", "export * from './util';\n")
        self.write("ts/preexisting.ts", "export const pre = 'base';\nexport const keep = 1;\n")
        self.write("ts/unrelated.ts", "export const u = 1;\n")
        self.write("app/src/main/java/org/thoughtcrime/securesms/util/TextSecurePreferences.java", "package org.thoughtcrime.securesms.util;\npublic class TextSecurePreferences {}\n")
        self.write("app/src/main/kotlin/dev/notune/transcribe/api/TranscribeApi.kt", "package dev.notune.transcribe.api\ninterface TranscribeApi\n")
        self.write("crates/core/src/crypto/mod.rs", "pub mod keys;\n")
        self.write("crates/core/src/config.rs", "pub const MODE: &str = \"a\";\n")
        self.upstream_base = self.commit("upstream v8.39.0", date="2026-12-01T10:00:00+00:00")

        # Fork branch diverges on preexisting.ts (creates a pre-existing conflict vs waiting upstream).
        self.git("checkout", "-b", "fork-main", self.upstream_base)
        self.write("ts/preexisting.ts", "export const pre = 'fork';\nexport const keep = 1;\n")
        self.fork_base = self.commit("fork pre-existing edit", date="2026-12-02T10:00:00+00:00")

        # Waiting upstream modifies preexisting.ts and shared/util.ts and TextSecurePreferences.java.
        self.git("checkout", "-b", "upstream-waiting", self.upstream_base)
        self.write("ts/preexisting.ts", "export const pre = 'upstream-next';\nexport const keep = 1;\n")
        self.write("ts/shared/util.ts", "export function helper() { return 42; }\nexport const line2 = 2;\n")
        self.write(
            "app/src/main/java/org/thoughtcrime/securesms/util/TextSecurePreferences.java",
            "package org.thoughtcrime.securesms.util;\npublic class TextSecurePreferences { public static final int V = 2; }\n",
        )
        self.waiting_sha = self.commit("upstream v8.40.0", date="2026-12-10T10:00:00+00:00")

        cfg_text = (
            SINGLE_CONFIG_TEMPLATE.format(
                fork_bases=f'"{self.upstream_base}"',
                pins_block=_make_pins_block("signal", [("v8.39.0", self.upstream_base)]),
            )
            .replace(
                'source_suffixes = [".ts", ".js", ".css"]',
                'source_suffixes = [".ts", ".tsx", ".js", ".kt", ".java", ".rs"]',
            )
            .replace(
                'runtime_suffixes = [".ts", ".js", ".json"]',
                'runtime_suffixes = [".ts", ".tsx", ".js", ".kt", ".java", ".rs", ".json"]',
            )
        )
        self.config_path = _write_config(self.root, cfg_text)
        patch.dict(os.environ, {fg_config.CONFIG_ENV: str(self.config_path)}).start()
        self.cfg = fg_config.load_config()

    def test_parse_waiting_upstreams_and_cli_override(self):
        sha1 = "a" * 40
        sha2 = "b" * 40
        parsed = grade.parse_waiting_upstreams(
            entries=[f"signal=v8.41.0@{sha2}"],
            env_value=f"signal=v8.40.0@{sha1}, molly={sha1}",
        )
        self.assertEqual(parsed["signal"], ("v8.41.0", sha2))
        self.assertEqual(parsed["molly"], (sha1[:12], sha1))
        self.assertEqual(grade.parse_waiting_upstreams([], ""), {})
        for bad in ("no-equals", "BAD=abc1234", "signal=not-hex", "signal=v1@"):
            with self.assertRaises(ValueError, msg=bad):
                grade.parse_waiting_upstreams([bad])

    def test_live_replay_uses_net_body_lines_for_replacements_and_removals(self):
        self.git("checkout", "-b", "pr/replace", self.fork_base)
        self.write("ts/preexisting.ts", "first\nsecond\nthird\nexport const keep = 1;\n")
        base = self.commit("grow inherited conflict")
        waiting = {"signal": ("v8.40.0", self.waiting_sha)}
        for text, added, removed, message in (
            ("short", 2, 4, "2 fewer measured conflict lines overall"),
            ("replacement", 2, 2, "conflict text changed with no net change in measured lines"),
            ("export const pre = 'base';", 0, 2, "2 fewer measured conflict lines overall"),
        ):
            with self.subTest(text=text):
                self.write("ts/preexisting.ts", text + "\nexport const keep = 1;\n")
                head = self.commit("replace or remove conflict")
                report = grade.analyze(fp, base, head, config=self.cfg, waiting_upstreams=waiting)
                entry = report["live_replay"]["signal"]
                self.assertEqual((entry["added_conflict_lines"], entry["removed_conflict_lines"]), (added, removed))
                self.assertIn(message, "\n".join(grade.live_replay_lines(report, config=self.cfg)))
                self.assertEqual(report["grade"], grade.analyze(fp, base, head, config=self.cfg)["grade"])
                base = head

    def test_live_replay_conflict_clean_and_preexisting(self):
        waiting = {"signal": ("v8.40.0", self.waiting_sha)}

        # 1) PR adding a real merge conflict against waiting upstream.
        self.git("checkout", "-b", "pr/conflict", self.fork_base)
        self.write("ts/shared/util.ts", "export function helper() { return 999; }\nexport const line2 = 2;\n")
        head_conflict = self.commit("edit shared/util.ts")
        report_conflict = grade.analyze(fp, self.fork_base, head_conflict, config=self.cfg, waiting_upstreams=waiting)
        live = report_conflict["live_replay"]["signal"]
        self.assertEqual(live["status"], "ok")
        self.assertEqual(live["ref"], "v8.40.0")
        self.assertEqual(live["commit"], self.waiting_sha)
        self.assertEqual(live["base_conflict_count"], 1)
        self.assertEqual(live["head_conflict_count"], 2)
        self.assertEqual(live["added_conflict_paths"], ["ts/shared/util.ts"])
        self.assertEqual((live["added_conflict_lines"], live["removed_conflict_lines"]), (2, 0))
        rendered_conflict = "\n".join(grade.render(report_conflict, fp.inline_code, config=self.cfg))
        self.assertIn(
            "- Waiting Signal Desktop v8.40.0: this PR adds 1 conflicting file (`ts/shared/util.ts`).",
            rendered_conflict,
        )

        # 2) PR touching unrelated file -> pre-existing conflict must NOT false-positive!
        self.git("checkout", "-b", "pr/clean", self.fork_base)
        self.write("ts/unrelated.ts", "export const u = 2;\n")
        head_clean = self.commit("edit unrelated.ts")
        report_clean = grade.analyze(fp, self.fork_base, head_clean, config=self.cfg, waiting_upstreams=waiting)
        live_clean = report_clean["live_replay"]["signal"]
        self.assertEqual(live_clean["status"], "ok")
        self.assertEqual(live_clean["base_conflict_count"], 1)
        self.assertEqual(live_clean["head_conflict_count"], 1)
        self.assertEqual(live_clean["added_conflict_paths"], [])
        self.assertEqual(live_clean["added_conflict_lines"], 0)
        rendered_clean = "\n".join(grade.render(report_clean, fp.inline_code, config=self.cfg))
        self.assertIn("- Waiting Signal Desktop v8.40.0: 0 added conflicts measured.", rendered_clean)

        # 3) PR adding conflict lines in the already-conflicting file.
        self.git("checkout", "-b", "pr/more-lines", self.fork_base)
        self.write("ts/preexisting.ts", "export const pre = 'fork-expanded';\nexport const extra = 99;\nexport const keep = 1;\n")
        head_more = self.commit("expand preexisting conflict")
        report_more = grade.analyze(fp, self.fork_base, head_more, config=self.cfg, waiting_upstreams=waiting)
        live_more = report_more["live_replay"]["signal"]
        self.assertEqual(live_more["status"], "ok")
        self.assertEqual(live_more["added_conflict_paths"], [])
        rendered_more = "\n".join(grade.render(report_more, fp.inline_code, config=self.cfg))
        self.assertEqual((live_more["added_conflict_lines"], live_more["removed_conflict_lines"]), (3, 2))
        self.assertIn("1 more measured conflict line overall.", rendered_more)

        # 4) Missing commit or already-ancestor commit falls back silently.
        missing = {"signal": ("v9.0.0", "f" * 40)}
        ancestor = {"signal": ("v8.39.0", self.upstream_base)}
        for ignored in (missing, ancestor, None, {}):
            rep = grade.analyze(fp, self.fork_base, head_clean, config=self.cfg, waiting_upstreams=ignored)
            self.assertNotIn("live_replay", rep)
            rendered = "\n".join(grade.render(rep, fp.inline_code, config=self.cfg))
            self.assertNotIn("- Waiting ", rendered)

        # 5) Replay failure degrades cleanly to status="unavailable" without crashing pr_markdown.
        with patch.object(grade, "merge_tree_conflicts", side_effect=RuntimeError("boom")), \
             patch("sys.stderr", io.StringIO()):
            rep_err = grade.analyze(fp, self.fork_base, head_clean, config=self.cfg, waiting_upstreams=waiting)
            self.assertEqual(rep_err["live_replay"]["signal"]["status"], "unavailable")
            ent = fp.entanglement(self.fork_base, head_clean, history_ref=self.fork_base, config=self.cfg)
            md = fp.pr_markdown(ent, config=self.cfg, waiting_upstreams=waiting)
            self.assertIn("live conflict replay unavailable", md)

        # 6) Cap >5 conflicting paths to 5 + "and M more".
        many_paths = [f"ts/f{i}.ts" for i in range(7)]
        rendered_many = "\n".join(grade.live_replay_lines({
            "lineage_names": {"signal": "Signal Desktop"},
            "live_replay": {
                "signal": {
                    "ref": "v8.40.0",
                    "commit": self.waiting_sha,
                    "added_conflict_paths": many_paths,
                    "added_conflict_lines": 10,
                    "status": "ok",
                }
            },
        }, fp.inline_code, config=self.cfg))
        self.assertIn("7 conflicting files", rendered_many)
        self.assertIn("and 2 more", rendered_many)

        # 7) Behind-base PR must compare against origin (merge-base), not advanced base.
        self.git("checkout", "-b", "fork-main-advanced", self.fork_base)
        self.write("ts/preexisting.ts", "export const pre = 'upstream-next';\nexport const keep = 1;\n")
        base_advanced = self.commit("resolve preexisting conflict on base branch")
        report_behind = grade.analyze(fp, base_advanced, head_clean, config=self.cfg, waiting_upstreams=waiting)
        live_behind = report_behind["live_replay"]["signal"]
        self.assertEqual(report_behind["origin"], self.fork_base)
        self.assertEqual(live_behind["status"], "ok")
        self.assertEqual(live_behind["base_conflict_count"], 1)
        self.assertEqual(live_behind["head_conflict_count"], 1)
        self.assertEqual(live_behind["added_conflict_paths"], [])
        self.assertEqual(live_behind["added_conflict_lines"], 0)

    def test_owned_file_coupling_jvm_ts_rust_and_ungraded_invariance(self):
        self.git("checkout", "-b", "pr/owned-coupling", self.fork_base)
        self.write(
            "ts/collie/feature.ts",
            "import {\n  helper,\n} from '../shared/util.js';\n"
            "import { x } from '../shared';\n"
            "import { external } from 'some-npm-pkg';\n"
            "export const run = () => [helper(), x, external];\n",
        )
        self.write(
            "app/src/main/kotlin/im/collie/CollieFeature.kt",
            "package im.collie\n"
            "import android.os.Bundle\n"
            "import org.thoughtcrime.securesms.util.TextSecurePreferences\n"
            "import dev.notune.transcribe.api.*\n"
            "class CollieFeature\n",
        )
        self.write(
            "crates/core/src/collie_ext.rs",
            "use std::fmt;\n"
            "use crate::crypto::keys;\n"
            "pub fn mode() -> &'static str { crate::config::MODE }\n",
        )
        head = self.commit("add collie-owned files importing upstream modules")

        expected_modules = sorted([
            "ts/shared/util.ts",
            "ts/shared/index.ts",
            "app/src/main/java/org/thoughtcrime/securesms/util/TextSecurePreferences.java",
            "app/src/main/kotlin/dev/notune/transcribe/api/TranscribeApi.kt",
            "crates/core/src/crypto/mod.rs",
            "crates/core/src/config.rs",
        ])

        # Without waiting upstream.
        rep_no_wait = grade.analyze(fp, self.fork_base, head, config=self.cfg)
        self.assertEqual(rep_no_wait["owned_coupling"]["owned_files"], 3)
        self.assertEqual(rep_no_wait["owned_coupling"]["upstream_modules"], expected_modules)
        self.assertEqual(rep_no_wait["owned_coupling"]["changed_in_waiting"], {})
        rendered_no_wait = "\n".join(grade.render(rep_no_wait, fp.inline_code, config=self.cfg))
        self.assertIn(
            "- Owned-file coupling (ungraded): 3 Collie-owned files import 6 upstream modules.",
            rendered_no_wait,
        )

        # With waiting upstream changing 2 of those imported modules.
        waiting = {"signal": ("v8.40.0", self.waiting_sha)}
        rep_wait = grade.analyze(fp, self.fork_base, head, config=self.cfg, waiting_upstreams=waiting)
        changed = rep_wait["owned_coupling"]["changed_in_waiting"]["signal"]
        self.assertEqual(changed, [
            "app/src/main/java/org/thoughtcrime/securesms/util/TextSecurePreferences.java",
            "ts/shared/util.ts",
        ])
        rendered_wait = "\n".join(grade.render(rep_wait, fp.inline_code, config=self.cfg))
        self.assertIn(
            "- Owned-file coupling (ungraded): 3 Collie-owned files import 6 upstream modules, "
            "2 of them changed in waiting Signal Desktop v8.40.0 "
            "(`app/src/main/java/org/thoughtcrime/securesms/util/TextSecurePreferences.java`, `ts/shared/util.ts`).",
            rendered_wait,
        )

        # Grade itself is strictly unaffected by owned_coupling.
        self.assertEqual(rep_wait["grade"], rep_no_wait["grade"])
        self.assertEqual(rep_wait["reasons"], rep_no_wait["reasons"])
        self.assertEqual(rep_wait["lineages"], rep_no_wait["lineages"])
        self.assertEqual(rep_wait["drivers"], rep_no_wait["drivers"])

        # Compare against a PR with the same count of owned files and zero upstream imports.
        self.git("checkout", "-b", "pr/owned-decoupled", self.fork_base)
        self.write("ts/collie/feature.ts", "export const run = () => 1;\n")
        self.write("app/src/main/kotlin/im/collie/CollieFeature.kt", "package im.collie\nclass CollieFeature\n")
        self.write("crates/core/src/collie_ext.rs", "pub fn mode() -> u32 { 1 }\n")
        head_decoupled = self.commit("add decoupled collie-owned files")
        rep_decoupled = grade.analyze(fp, self.fork_base, head_decoupled, config=self.cfg)
        self.assertEqual(rep_decoupled["owned_coupling"]["upstream_modules"], [])
        self.assertEqual(rep_decoupled["grade"], rep_no_wait["grade"])
        self.assertEqual(rep_decoupled["reasons"], rep_no_wait["reasons"])
        self.assertNotIn("Owned-file coupling", "\n".join(grade.render(rep_decoupled, fp.inline_code, config=self.cfg)))

        # Waiting upstream that changes 0 imported modules.
        self.git("checkout", "-b", "upstream-waiting-other", self.upstream_base)
        self.write("ts/unrelated.ts", "export const u = 99;\n")
        other_waiting = self.commit("unrelated upstream update")
        rep_zero = grade.analyze(
            fp, self.fork_base, head, config=self.cfg, waiting_upstreams={"signal": ("v8.40.1", other_waiting)}
        )
        self.assertEqual(rep_zero["owned_coupling"]["changed_in_waiting"]["signal"], [])
        rendered_zero = "\n".join(grade.render(rep_zero, fp.inline_code, config=self.cfg))
        self.assertIn(
            "- Owned-file coupling (ungraded): 3 Collie-owned files import 6 upstream modules (0 changed in waiting Signal Desktop v8.40.1).",
            rendered_zero,
        )

    def test_jvm_class_wildcard_and_rust_braced_imports(self):
        all_paths = {
            "app/src/main/java/org/thoughtcrime/securesms/util/TextSecurePreferences.java",
            "app/src/main/kotlin/dev/notune/transcribe/api/TranscribeApi.kt",
            "crates/core/src/crypto/mod.rs",
            "crates/core/src/config.rs",
        }
        jvm_index = grade._build_jvm_indexes(all_paths)
        jvm_matches = grade._match_jvm_imports(
            "import static org.thoughtcrime.securesms.util.TextSecurePreferences.*\n"
            "import dev.notune.transcribe.api.TranscribeApi.*\n",
            *jvm_index,
        )
        self.assertEqual(
            jvm_matches,
            {
                "app/src/main/java/org/thoughtcrime/securesms/util/TextSecurePreferences.java",
                "app/src/main/kotlin/dev/notune/transcribe/api/TranscribeApi.kt",
            },
        )

        rust_matches = grade._match_rust_imports(
            "use crate::{self, crypto::keys, config::MODE};\n",
            "crates/core/src/collie_ext.rs",
            all_paths,
        )
        self.assertEqual(
            rust_matches,
            {
                "crates/core/src/crypto/mod.rs",
                "crates/core/src/config.rs",
            },
        )

    def test_cli_flags_and_env_var_on_rebase_grade_and_pr_report(self):
        self.git("checkout", "-b", "pr/cli-replay", self.fork_base)
        self.write("ts/shared/util.ts", "export function helper() { return 777; }\nexport const line2 = 2;\n")
        head = self.commit("conflict via cli")

        stdout_grade = io.StringIO()
        with patch("sys.stdout", stdout_grade):
            grade.main(["--base", self.fork_base, "--head", head, "--json", "--waiting-upstream", f"signal=v8.40.0@{self.waiting_sha}"])
        data = json.loads(stdout_grade.getvalue())
        self.assertEqual(data["live_replay"]["signal"]["added_conflict_paths"], ["ts/shared/util.ts"])

        stdout_fp = io.StringIO()
        with patch.dict(os.environ, {grade.WAITING_UPSTREAM_ENV: f"signal=v8.40.0@{self.waiting_sha}"}), \
             patch("sys.stdout", stdout_fp):
            rc = fp.main(["pr-report", "--base", self.fork_base, "--head", head, "--markdown"])
        self.assertEqual(rc, 0)
        self.assertIn("Waiting Signal Desktop v8.40.0: this PR adds 1 conflicting file (`ts/shared/util.ts`).", stdout_fp.getvalue())

    def test_round2_cleanups_trailing_newline_and_lockfile_advice(self):
        self.assertFalse(hasattr(fg_config, "LOCKFILE_ADVICE"))
        fake_sha = "1234567890abcdef1234567890abcdef12345678"
        with self.assertRaises(ValueError):
            sync_vendor.render_vendor_section("0cwa/collie-release-engineering\n", fake_sha, {})
        with self.assertRaises(ValueError):
            sync_vendor.render_vendor_section("0cwa/collie-release-engineering", fake_sha + "\n", {})
        with tempfile.TemporaryDirectory() as raw:
            cfg_dir = Path(raw)
            ci_dir = cfg_dir / "tooling" / "ci"
            ci_dir.mkdir(parents=True)
            cfg_path = ci_dir / "fork_grader.toml"
            cfg_path.write_text(
                SINGLE_CONFIG_TEMPLATE.format(fork_bases="", pins_block=""),
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                sync_vendor.sync_vendor(
                    cfg_dir,
                    canonical_dir=GRADER_DIR,
                    commit=fake_sha,
                    source_repo="0cwa/collie-release-engineering\n",
                )
            cfg_path = cfg_dir / "fork_grader.toml"
            cfg_path.write_text(
                f'[vendor]\ncommit = "{fake_sha}\\n"\n[vendor.files]\n'
                + "\n".join(f'"{name}" = "{"a" * 64}"' for name in sorted(verify_vendored.CANONICAL_FILES))
                + "\n",
                encoding="utf-8",
            )
            problems = verify_vendored.verify(cfg_path)
            self.assertTrue(any("vendor.commit" in p for p in problems))

            cfg_path.write_text(
                f'[vendor]\ncommit = "{fake_sha}"\n[vendor.files]\n'
                + "\n".join(
                    f'"{name}" = "{"a" * 64}\\n"' if name == "rebase_grade.py" else f'"{name}" = "{"a" * 64}"'
                    for name in sorted(verify_vendored.CANONICAL_FILES)
                )
                + "\n",
                encoding="utf-8",
            )
            problems = verify_vendored.verify(cfg_path)
            self.assertTrue(any("invalid sha256" in p for p in problems))

    def test_owned_runtime_paths_includes_fork_owned_prefixes_and_excludes_non_runtime(self):
        cfg_text = (
            SINGLE_CONFIG_TEMPLATE.format(
                fork_bases=f'"{self.upstream_base}"',
                pins_block=_make_pins_block("signal", [("v8.39.0", self.upstream_base)]),
            )
            .replace(
                'source_suffixes = [".ts", ".js", ".css"]',
                'source_suffixes = [".ts", ".tsx", ".js", ".kt", ".java", ".rs"]',
            )
            .replace(
                'fork_owned_prefixes = ["tooling/", "docs/", ".github/"]',
                'fork_owned_prefixes = ["tooling/", "docs/", ".github/", "collieglot/", "speechdog/", "colliesocket/"]',
            )
            .replace(
                'runtime_suffixes = [".ts", ".js", ".json"]',
                'runtime_suffixes = [".ts", ".tsx", ".js", ".kt", ".java", ".rs", ".xml", ".json"]',
            )
            .replace(
                'generated_path_regex = "^(?:.+/)?pnpm-lock\\\\.yaml$"',
                'generated_path_regex = "^(?:.+/)?(?:pnpm-lock\\\\.yaml|.*/generated/.*)$"',
            )
            .replace(
                'localization_regex = "^_locales/[^/]+/messages\\\\.json$"',
                'localization_regex = "(?:^_locales/[^/]+/messages\\\\.json$|/res/values[^/]*/strings\\\\.xml$)"',
            )
        )
        cfg_path = _write_config(self.root, cfg_text)
        cfg = fg_config.load_config(cfg_path)

        self.git("checkout", "-b", "pr/fork-owned-runtime", self.fork_base)
        # Runtime files inside fork_owned_prefixes -> MUST be included.
        self.write(
            "collieglot/src/main/kotlin/TranslateBridge.kt",
            "package im.collie.glot\n"
            "import org.thoughtcrime.securesms.util.TextSecurePreferences\n"
            "class TranslateBridge\n",
        )
        self.write(
            "colliesocket/src/client.rs",
            "pub fn ping() -> u32 { 1 }\n",
        )
        # Non-runtime / excluded / generated files -> MUST be excluded from owned_runtime.
        self.write("tooling/ci/helper.ts", "export const tool = 1;\n")
        self.write("docs/design.md", "# doc\n")
        self.write("collieglot/src/main/README.md", "# module readme\n")
        self.write("collieglot/src/main/TranslateBridge.test.ts", "export const t = 1;\n")
        self.write("collieglot/src/main/res/values/strings.xml", "<resources/>\n")
        self.write(
            "collieglot/src/main/generated/GeneratedBridge.kt",
            "package im.collie.glot\nimport dev.notune.transcribe.api.*\nclass GeneratedBridge\n",
        )
        self.write("_locales/en/messages.json", '{"k": {"message": "v"}}\n')
        head = self.commit("add fork-owned runtime and non-runtime files")

        report = grade.analyze(fp, self.fork_base, head, config=cfg)
        self.assertEqual(report["generated"], 1)
        self.assertEqual(report["owned_runtime"], 2)
        self.assertEqual(report["owned_coupling"]["owned_files"], 2)
        self.assertEqual(
            report["owned_coupling"]["upstream_modules"],
            ["app/src/main/java/org/thoughtcrime/securesms/util/TextSecurePreferences.java"],
        )
        self.assertEqual(report["grade"], "A+")

    def test_dossiers_cleans_prefixed_stale_files_without_touching_unrelated_domains(self):
        dossier_dir = self.root / "stale-dossiers"
        dossier_dir.mkdir()
        stale_targets = [
            "d1.md",
            "d1.json",
            "d1-files-001.json",
            "d1-2.md",
            "d1-001.diff",
            "d1-signal-abcdef1234-001.diff",
        ]
        unrelated_keep = [
            "d10.md",
            "d10-files-001.json",
            "d2-files-001.json",
            "d1_notes.md",
            "d1.txt",
            "custom-notes.md",
        ]
        for name in stale_targets + unrelated_keep:
            (dossier_dir / name).write_text("stale\n", encoding="utf-8")

        fp.dossiers(self.fork_base, dossier_dir, config=self.cfg)

        # Regenerated current files for d1 exist, while stale suffixed/old files are gone.
        self.assertTrue((dossier_dir / "d1.md").is_file())
        self.assertNotEqual((dossier_dir / "d1.md").read_text(encoding="utf-8"), "stale\n")
        for gone in ("d1.json", "d1-files-001.json", "d1-2.md", "d1-001.diff", "d1-signal-abcdef1234-001.diff"):
            self.assertFalse((dossier_dir / gone).exists(), msg=f"{gone} should have been cleaned")
        for kept in unrelated_keep:
            self.assertTrue((dossier_dir / kept).is_file(), msg=f"{kept} should not have been deleted")
            self.assertEqual((dossier_dir / kept).read_text(encoding="utf-8"), "stale\n")

    def test_live_replay_preserves_and_renders_unknown_paths(self):
        # Create a real inherited modify/delete conflict: upstream deletes a file that fork modifies.
        self.git("checkout", "-b", "moddel-base", self.upstream_base)
        self.write("ts/mod_del.ts", "export const v = 1;\n")
        base_with_file = self.commit("upstream base with mod_del.ts", date="2026-12-01T12:00:00+00:00")

        self.git("checkout", "-b", "moddel-fork", base_with_file)
        self.write("ts/mod_del.ts", "export const v = 2;\n")
        fork_origin = self.commit("fork edits mod_del.ts", date="2026-12-02T12:00:00+00:00")

        self.git("checkout", "-b", "moddel-waiting", base_with_file)
        (self.repo / "ts/mod_del.ts").unlink()
        self.write("ts/shared/util.ts", "export function helper() { return 42; }\nexport const line2 = 2;\n")
        waiting_del = self.commit("upstream deletes mod_del.ts and edits util.ts", date="2026-12-10T12:00:00+00:00")

        cfg_text = (
            SINGLE_CONFIG_TEMPLATE.format(
                fork_bases=f'"{base_with_file}"',
                pins_block=_make_pins_block("signal", [("v8.39.0", base_with_file)]),
            )
            .replace(
                'source_suffixes = [".ts", ".js", ".css"]',
                'source_suffixes = [".ts", ".tsx", ".js"]',
            )
        )
        cfg = fg_config.load_config(_write_config(self.root, cfg_text))
        waiting = {"signal": ("v8.40.0", waiting_del)}

        # Case 1: PR modifies the inherited modify/delete file (0 added paths, 0 added lines, 1 unknown path).
        self.git("checkout", "-b", "pr/moddel-only", fork_origin)
        self.write("ts/mod_del.ts", "export const v = 3;\nexport const extra = 4;\n")
        head_moddel = self.commit("further edit mod_del.ts")

        rep = grade.analyze(fp, fork_origin, head_moddel, config=cfg, waiting_upstreams=waiting)
        live = rep["live_replay"]["signal"]
        self.assertEqual(live["status"], "ok")
        self.assertEqual(live["added_conflict_paths"], [])
        self.assertEqual(live["added_conflict_lines"], 0)
        self.assertEqual(live["unknown_paths"], ["ts/mod_del.ts"])

        rendered = "\n".join(grade.render(rep, fp.inline_code, config=cfg))
        self.assertNotIn("0 added conflicts measured", rendered)
        self.assertIn(
            "- Waiting Signal Desktop v8.40.0: 1 conflict could not be measured (`ts/mod_del.ts`).",
            rendered,
        )

        # Case 2: PR also adds a new conflicting file -> both added path and unknown count are rendered.
        self.write("ts/shared/util.ts", "export function helper() { return 999; }\nexport const line2 = 2;\n")
        head_both = self.commit("also conflict on shared/util.ts")
        rep_both = grade.analyze(fp, fork_origin, head_both, config=cfg, waiting_upstreams=waiting)
        live_both = rep_both["live_replay"]["signal"]
        self.assertEqual(live_both["added_conflict_paths"], ["ts/shared/util.ts"])
        self.assertEqual(live_both["unknown_paths"], ["ts/mod_del.ts"])
        rendered_both = "\n".join(grade.render(rep_both, fp.inline_code, config=cfg))
        self.assertIn(
            "- Waiting Signal Desktop v8.40.0: this PR adds 1 conflicting file (`ts/shared/util.ts`); "
            "1 conflict could not be measured.",
            rendered_both,
        )

        # Case 2b: PR resolves the inherited modify/delete conflict by deleting the file ->
        # removed_path must NOT appear in unknown_paths and renders "0 added conflicts measured".
        self.git("checkout", "-b", "pr/moddel-resolved", fork_origin)
        (self.repo / "ts/mod_del.ts").unlink()
        head_resolved = self.commit("remove mod_del.ts to resolve inherited conflict")
        rep_resolved = grade.analyze(fp, fork_origin, head_resolved, config=cfg, waiting_upstreams=waiting)
        live_resolved = rep_resolved["live_replay"]["signal"]
        self.assertEqual(live_resolved["status"], "ok")
        self.assertEqual(live_resolved["base_conflict_count"], 1)
        self.assertEqual(live_resolved["head_conflict_count"], 0)
        self.assertEqual(live_resolved["added_conflict_paths"], [])
        self.assertEqual(live_resolved["added_conflict_lines"], 0)
        self.assertEqual(live_resolved["unknown_paths"], [])
        rendered_resolved = "\n".join(grade.render(rep_resolved, fp.inline_code, config=cfg))
        self.assertIn("- Waiting Signal Desktop v8.40.0: 0 added conflicts measured.", rendered_resolved)
        self.assertNotIn("could not be measured", rendered_resolved)

        # Case 3: Pluralization for multiple unknown conflicts and added-lines + unknown combination.
        rendered_plural = "\n".join(grade.live_replay_lines({
            "lineage_names": {"signal": "Signal Desktop"},
            "live_replay": {
                "signal": {
                    "ref": "v8.40.0",
                    "commit": waiting_del,
                    "added_conflict_paths": [],
                    "added_conflict_lines": 0,
                    "unknown_paths": ["ts/a.bin", "ts/b.bin"],
                    "status": "ok",
                }
            },
        }, fp.inline_code, config=cfg))
        self.assertIn(
            "- Waiting Signal Desktop v8.40.0: 2 conflicts could not be measured (`ts/a.bin`, `ts/b.bin`).",
            rendered_plural,
        )
        entry = {
            "ref": "v8.40.0",
            "commit": waiting_del,
            "added_conflict_paths": [],
            "added_conflict_lines": 5,
            "unknown_paths": ["ts/a.bin"],
            "status": "ok",
        }
        report = {"lineage_names": {"signal": "Signal Desktop"}, "live_replay": {"signal": entry}}
        # A legacy report gives only gross additions, so the direction is unknown.
        self.assertIn(
            "- Waiting Signal Desktop v8.40.0: conflict lines changed, net change unknown; "
            "1 conflict could not be measured.",
            grade.live_replay_lines(report, fp.inline_code, config=cfg),
        )
        entry["removed_conflict_lines"] = 6
        self.assertIn(
            "- Waiting Signal Desktop v8.40.0: 1 fewer measured conflict line overall; "
            "1 conflict could not be measured.",
            grade.live_replay_lines(report, fp.inline_code, config=cfg),
        )

    def test_untrailered_upstream_merge_warning_and_no_false_positives(self):
        # 1. Start from a recorded trailered upstream merge M1 (upstream U1 = self.upstream_base).
        self.git("checkout", "--orphan", "mt-main")
        self.git("rm", "-rf", ".")
        self.write("README.md", "fork root\n")
        self.commit("fork root", date="2026-12-01T00:00:00+00:00")
        self.git(
            "merge", "--allow-unrelated-histories", "--no-ff", self.upstream_base,
            "-m", "Merge Signal v8.39.0\n\nUpstream: signalapp/Signal-Desktop v8.39.0\n",
        )
        m1 = self.git("rev-parse", "HEAD")

        # 2. Normal 2-parent feature PR merge descending from M1 -> must NOT warn.
        self.git("checkout", "-b", "feat/normal-pr", m1)
        self.write("ts/unrelated.ts", "export const u = 10;\n")
        self.commit("feature work", date="2026-12-03T10:00:00+00:00")
        self.git("checkout", "mt-main")
        self.git("merge", "--no-ff", "feat/normal-pr", "-m", "Merge pull request #10 from fork/normal-pr")
        after_normal_pr = self.git("rev-parse", "HEAD")

        self.assertEqual(fp.untrailered_upstream_merges(after_normal_pr, config=self.cfg), [])
        rep_clean = grade.analyze(fp, m1, after_normal_pr, config=self.cfg)
        self.assertNotIn("untrailered_upstream_merges", rep_clean)
        self.assertFalse(any("untrailered" in note for note in rep_clean["confidence_notes"]))

        # 3. Untrailered 2-parent upstream merge (wrapped in a GitHub PR merge, just like Collie-Desktop a9b77531c).
        self.git("checkout", "-b", "sync/untrailered", after_normal_pr)
        self.git(
            "merge", "--no-ff", "-X", "ours", self.waiting_sha,
            "-m", "Sync Signal Desktop v8.40.0\n\nForgot the trailer.\n",
        )
        untrailered_sha = self.git("rev-parse", "HEAD")
        self.git("checkout", "mt-main")
        self.git("merge", "--no-ff", "sync/untrailered", "-m", "Merge pull request #11 from fork/sync-untrailered")
        main_with_untrailered = self.git("rev-parse", "HEAD")

        # Subsequent normal PR after the untrailered merge.
        self.git("checkout", "-b", "feat/after-untrailered", main_with_untrailered)
        self.write("ts/unrelated.ts", "export const u = 11;\n")
        pr_head = self.commit("normal PR after untrailered merge", date="2026-12-11T10:00:00+00:00")

        # Detected both directly on the untrailered commit and after PR-merge wrapping.
        for target_ref in (untrailered_sha, main_with_untrailered, pr_head):
            flagged = fp.untrailered_upstream_merges(target_ref, config=self.cfg)
            self.assertEqual([item["commit"] for item in flagged], [untrailered_sha])
            self.assertEqual(flagged[0]["kind"], "signal")
            self.assertEqual(flagged[0]["after_merge"], m1)

        # Surfaces in rebase_grade confidence_notes and JSON.
        rep_warn = grade.analyze(fp, main_with_untrailered, pr_head, config=self.cfg)
        self.assertEqual(rep_warn["confidence"], "low")
        self.assertTrue(
            any(untrailered_sha[:12] in note and "untrailered" in note for note in rep_warn["confidence_notes"]),
            rep_warn["confidence_notes"],
        )
        self.assertEqual(
            [item["commit"] for item in rep_warn["untrailered_upstream_merges"]],
            [untrailered_sha],
        )
        rendered_grade = "\n".join(grade.render(rep_warn, fp.inline_code, config=self.cfg))
        self.assertIn(f"merge {untrailered_sha[:12]} looks like an untrailered Signal Desktop upstream merge", rendered_grade)

        # Surfaces in fork_footprint entanglement JSON/markdown and pr_markdown advisory output.
        ent = fp.entanglement(main_with_untrailered, pr_head, history_ref=main_with_untrailered, config=self.cfg)
        self.assertEqual([item["commit"] for item in ent["untrailered_upstream_merges"]], [untrailered_sha])
        ent_md = fp.markdown(ent)
        self.assertIn("Untrailered upstream merges (warning)", ent_md)
        self.assertIn(untrailered_sha[:12], ent_md)
        pr_md = fp.pr_markdown(ent, config=self.cfg)
        self.assertIn("Two-parent merges missing an upstream trailer", pr_md)
        self.assertIn(untrailered_sha[:12], pr_md)

        # 4. A subsequent properly trailered upstream merge clears the warning.
        self.git("checkout", "-b", "upstream-v41", self.waiting_sha)
        self.write("ts/shared/util.ts", "export function helper() { return 43; }\nexport const line2 = 2;\n")
        u_next = self.commit("upstream v8.41.0", date="2026-12-12T10:00:00+00:00")

        self.git("checkout", "mt-main")
        self.git(
            "merge", "--no-ff", "-X", "ours", u_next,
            "-m", "Merge Signal Desktop v8.41.0\n\nSignal-Upstream: v8.41.0\n",
        )
        main_with_trailered = self.git("rev-parse", "HEAD")
        self.assertEqual(fp.untrailered_upstream_merges(main_with_trailered, config=self.cfg), [])

        self.git("checkout", "-b", "feat/after-trailered", main_with_trailered)
        self.write("ts/unrelated.ts", "export const u = 12;\n")
        clean_head = self.commit("normal PR after trailered merge", date="2026-12-13T10:00:00+00:00")
        rep_cleared = grade.analyze(fp, main_with_trailered, clean_head, config=self.cfg)
        self.assertNotIn("untrailered_upstream_merges", rep_cleared)
        self.assertFalse(any("untrailered" in note for note in rep_cleared["confidence_notes"]))

        # 5. Multi-lineage markdown formatting and 5-entry cap on confidence_notes.
        multi_md = fp.markdown({
            **ent,
            "untrailered_upstream_merges": [{
                "commit": untrailered_sha,
                "after_merge": m1,
                "kind": "signal",
                "lineages": ["signal", "molly"],
            }],
        })
        self.assertIn("lineage `signal/molly`", multi_md)

        many_untrailered = [
            {"commit": f"{i:040x}", "after_merge": m1, "kind": "signal", "lineages": ["signal"]}
            for i in range(1, 8)
        ]
        with patch.object(fp, "untrailered_upstream_merges", return_value=many_untrailered):
            rep_capped = grade.analyze(fp, main_with_trailered, clean_head, config=self.cfg)
        untrailered_notes = [n for n in rep_capped["confidence_notes"] if "untrailered" in n]
        self.assertEqual(len(untrailered_notes), 6)
        self.assertIn("and 2 more untrailered upstream merges", untrailered_notes[-1])


if __name__ == "__main__":
    unittest.main()
