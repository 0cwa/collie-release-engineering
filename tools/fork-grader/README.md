# Canonical Collie fork grader

Single zero-dependency Python 3.12+ implementation of the `shadow-v1` fork grader,
hotspot checker, provenance dossier generator, historical replay backtester, and
vendoring verifier. All scripts rely only on the Python standard library (`tomllib`,
`hashlib`, etc.) and the `git` CLI, so vendored copies run offline inside downstream
repositories.

## Files

| File | Vendored | Role |
| --- | --- | --- |
| `fork_grader_config.py` | Yes | Loads and validates `fork_grader.toml` (override with `FORK_GRADER_CONFIG`). |
| `check_upstream_hotspots.py` | Yes | Checks edits against busy upstream files (recorded merges or verified `fork_bases`). |
| `rebase_baselines.py` | Yes | Recovers verified `fork_base` or unverified `reachable_release` baselines. |
| `fork_footprint.py` | Yes | Builds provenance dossiers, entanglement reports, PR comments, and `validate-run`. |
| `rebase_grade.py` | Yes | Grades additional upstream integration cost (`S`–`F`, advisory `shadow-v1`). |
| `backtest_rebase_grade.py` | Yes | Replays accepted PRs against later upstream revisions and summarizes outcomes. |
| `verify_vendored.py` | Yes | Standalone SHA-256 verifier for downstream CI. |
| `sync_vendor.py` | No | Maintainer CLI that copies the engine into a downstream repo and updates `[vendor]`. |

## `fork_grader.toml` schema

Place `fork_grader.toml` next to the vendored scripts in `<repo>/tooling/ci/`.

```toml
repo_label = "Collie Desktop"
fork_owned_label = "Collie-owned"
comment_marker = "<!-- collie-desktop-fork-footprint -->"
user_agent = "collie-desktop-fork-footprint"
policy_check_name = "Fork footprint (advisory)"
reasons_env = "COLLIE_PR_BODY"
docs_ref = "docs/SOFT-FORK-ARCHITECTURE.md"              # optional
provenance_prefix = "collie"                             # optional
localization_advice = "keep strings in fork-owned files" # optional

[upstreams.signal]
repository = "signalapp/Signal-Desktop"
display_name = "Signal Desktop"
# Literal prefix or regex with capture group 1. Defaults to "Upstream: <repository>".
trailers = [
    "^Upstream: signalapp/Signal-Desktop[ \\t]+(.+)$",
    "^Signal-Upstream:[ \\t]+(.+)$",
]
fork_bases = ["01e59719454fec204b3f7902fb663d68419848c9"]

[[upstreams.signal.pins]]
ref = "v8.39.0-alpha.1"
commit = "01e59719454fec204b3f7902fb663d68419848c9"

[hotspot]
primary_lineage = "signal"
source_suffixes = [".ts", ".tsx", ".js", ".jsx", ".css"]
generated_path_regex = "^(?:.+/)?pnpm-lock\\.yaml$"
fork_owned_prefixes = ["tooling/", "docs/", ".github/"]
fork_owned_paths = []
decision_regex = "\\b(?:if|switch|for|while|catch)\\s*\\(|\\bcase\\s|&&|\\|\\||\\?\\?"
days = 180
min_commits = 6
max_busy_hunks = 3
max_other_hunks = 6
max_replaced = 9

[paths]
runtime_suffixes = [".ts", ".tsx", ".js", ".jsx", ".json"]
runtime_exclude_prefixes = ["docs/", "tooling/", ".github/", "test/"]
localization_regex = "^_locales/[^/]+/messages\\.json$"  # optional
test_regex = "[._]test\\.|\\.stories\\."                 # optional
non_code_advice_prefixes = ["fastlane/"]                 # "keep fork text in one block; don't extract code."
non_code_advice_paths = ["README.md"]
lockfile_paths = ["gradle/verification-metadata.xml"]    # "regenerate, don't hand-merge."
lockfile_names = ["Cargo.lock", "pnpm-lock.yaml"]
security_regex = "(trust|credential|secret|crypto)"      # optional

# Table ([paths.domain_hints.D1]) or array of tables ([[paths.domain_hints]]).
# The final entry is the catch-all and upgrade-seam bucket.
[paths.domain_hints.D1]
title = "IPC and sandbox"
keywords = ["ipc", "sandbox"]

[paths.domain_hints.D6]
title = "Signal Desktop merge seams and shared files"
keywords = [""]

[vendor]
source_repo = "0cwa/collie-release-engineering"
commit = "0123456789abcdef0123456789abcdef01234567"

[vendor.files]
"backtest_rebase_grade.py" = "<sha256>"
"check_upstream_hotspots.py" = "<sha256>"
"fork_footprint.py" = "<sha256>"
"fork_grader_config.py" = "<sha256>"
"rebase_baselines.py" = "<sha256>"
"rebase_grade.py" = "<sha256>"
"verify_vendored.py" = "<sha256>"
```

Multiple lineages (for example `signal` and `molly`) are supported by adding
additional `[upstreams.<key>]` tables and setting `hotspot.primary_lineage`.

## Vendoring into a downstream repository

From `collie-release-engineering`:

```sh
python3 tools/fork-grader/sync_vendor.py --target-repo /path/to/downstream
```

Use `--commit <sha>` to record an explicit canonical commit SHA instead of
`git rev-parse HEAD`. The script copies the seven runtime files into
`<target-repo>/tooling/ci/` and updates only `[vendor]` and `[vendor.files]` in
`<target-repo>/tooling/ci/fork_grader.toml`, leaving all other sections and
comments untouched.

## Verifying vendored copies in CI

In the downstream repository:

```sh
python3 tooling/ci/verify_vendored.py
```

Pass `--canonical-dir /path/to/collie-release-engineering/tools/fork-grader` to
also confirm each vendored file matches a canonical checkout byte-for-byte.
The verifier exits `0` when all hashes match and `1` on any missing file,
symlink, invalid filename, or SHA-256 mismatch.

## Waiting-upstream replay and owned-file coupling (advisory)

Both `rebase_grade.py` and `fork_footprint.py pr-report` accept optional
waiting-upstream commits to measure live merge conflicts added by a PR before
an upstream release lands:

```sh
python3 tooling/ci/rebase_grade.py --base <base> --head <head> \
  --waiting-upstream signal=v8.40.0@<sha>
```

The flag is repeatable and accepts `LINEAGE=REF@SHA` or `LINEAGE=SHA`. CI
workflows can supply comma-separated entries via `FORK_GRADER_WAITING_UPSTREAM`
(also read by `fork_footprint.py validate-run`). Missing commits or commits
already reachable from the merge base fall back silently to `shadow-v1` alone.
Errors during `git merge-tree --write-tree` degrade to `"status": "unavailable"`
in the JSON report's `"live_replay"` object. Unmeasurable conflicts (such as
inherited modify/delete or binary conflicts) are recorded in `"unknown_paths"`
and reported explicitly instead of `"0 added conflicts measured"`.

For PRs that add or modify fork-owned runtime files (`.kt`, `.java`, `.kts`,
`.ts`, `.tsx`, `.mts`, `.cts`, `.js`, `.jsx`, `.mjs`, `.cjs`, `.rs`)—including
runtime files under `fork_owned_prefixes`, while excluding
`runtime_exclude_prefixes`, generated files, tests, and localization files—the
grader also records an ungraded `"owned_coupling"` summary (`owned_files`,
`upstream_modules`, `changed_in_waiting`) using static stdlib regexes against
the upstream baseline trees. It never alters the `shadow-v1` grade.

Two-parent merges after a lineage's latest recorded upstream merge whose second
parent advances that upstream lineage without descending from the last recorded
fork merge—and that lack a configured upstream trailer—are flagged in
`rebase_grade.py`'s `confidence_notes` / `"untrailered_upstream_merges"` and in
`fork_footprint.py` entanglement and PR reports so stale baselines are visible.
