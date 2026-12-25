#!/usr/bin/env python3
# Copyright 2026 Collie contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Vendor the canonical Collie fork-grader engine into a downstream repository.

Copies the canonical runtime scripts into ``<target-repo>/tooling/ci/`` and
updates only the ``[vendor]`` / ``[vendor.files]`` section of
``<target-repo>/tooling/ci/fork_grader.toml`` without modifying any other TOML
sections or comments.
"""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tomllib


SOURCE_REPO = "0cwa/collie-release-engineering"
CANONICAL_FILES = (
    "fork_grader_config.py",
    "check_upstream_hotspots.py",
    "rebase_baselines.py",
    "fork_footprint.py",
    "rebase_grade.py",
    "backtest_rebase_grade.py",
    "verify_vendored.py",
)
HEX_OID_RE = re.compile(r"^[0-9a-f]{40,64}$")
TABLE_HEADER_RE = re.compile(r"^\s*\[{1,2}\s*([^\]]+?)\s*\]{1,2}\s*(?:#.*)?$")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def resolve_canonical_commit(canonical_dir: Path, explicit: str | None) -> str:
    if explicit:
        commit = explicit.strip().lower()
        if not HEX_OID_RE.match(commit):
            raise ValueError(f"--commit must be a 40-64 hex commit SHA, got {explicit!r}")
        return commit
    commit = subprocess.check_output(
        ["git", "-C", str(canonical_dir), "rev-parse", "HEAD"],
        text=True,
        stderr=subprocess.PIPE,
    ).strip().lower()
    if not HEX_OID_RE.match(commit):
        raise ValueError(f"unexpected commit SHA from git rev-parse HEAD: {commit!r}")
    return commit


def render_vendor_section(source_repo: str, commit: str, hashes: dict[str, str]) -> str:
    lines = [
        "[vendor]",
        f'source_repo = "{source_repo}"',
        f'commit = "{commit}"',
        "",
        "[vendor.files]",
    ]
    for name in sorted(hashes):
        lines.append(f'"{name}" = "{hashes[name]}"')
    return "\n".join(lines) + "\n"


def replace_vendor_section(toml_text: str, section_text: str) -> str:
    """Replace ``[vendor]`` and any ``[vendor.*]`` tables while preserving all else."""
    lines = toml_text.splitlines(keepends=True)
    kept: list[str] = []
    skipping = False
    for line in lines:
        match = TABLE_HEADER_RE.match(line)
        if match:
            table_name = match.group(1).strip()
            if table_name == "vendor" or table_name.startswith("vendor."):
                skipping = True
                continue
            skipping = False
        if not skipping:
            kept.append(line)

    prefix = "".join(kept).rstrip("\n")
    updated = (prefix + "\n\n" if prefix else "") + section_text
    # Sanity-check that the resulting document is valid TOML.
    tomllib.loads(updated)
    return updated


def sync_vendor(
    target_repo: Path,
    *,
    canonical_dir: Path | None = None,
    commit: str | None = None,
    source_repo: str = SOURCE_REPO,
    target_subdir: str = "tooling/ci",
) -> dict[str, str]:
    canon = (canonical_dir or Path(__file__).resolve().parent).resolve()
    target = target_repo.resolve()
    dest_dir = target / target_subdir
    config_path = dest_dir / "fork_grader.toml"
    if not config_path.is_file():
        raise FileNotFoundError(f"missing downstream config: {config_path}")

    resolved_commit = resolve_canonical_commit(canon, commit)
    original_toml = config_path.read_text(encoding="utf-8")
    tomllib.loads(original_toml)

    dest_dir.mkdir(parents=True, exist_ok=True)
    hashes: dict[str, str] = {}
    for name in CANONICAL_FILES:
        src = canon / name
        if not src.is_file():
            raise FileNotFoundError(f"missing canonical file: {src}")
        dst = dest_dir / name
        shutil.copyfile(src, dst)
        shutil.copymode(src, dst)
        hashes[name] = sha256_file(dst)

    updated_toml = replace_vendor_section(
        original_toml,
        render_vendor_section(source_repo, resolved_commit, hashes),
    )
    config_path.write_text(updated_toml, encoding="utf-8")
    return hashes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--target-repo", type=Path, required=True, help="Path to downstream repository checkout")
    parser.add_argument("--commit", help="Canonical commit SHA to record (defaults to git rev-parse HEAD)")
    parser.add_argument(
        "--canonical-dir",
        type=Path,
        default=Path(__file__).resolve().parent,
        help="Path to canonical tools/fork-grader/ directory",
    )
    parser.add_argument("--source-repo", default=SOURCE_REPO, help="Canonical source repository name")
    args = parser.parse_args(argv)
    try:
        hashes = sync_vendor(
            args.target_repo,
            canonical_dir=args.canonical_dir,
            commit=args.commit,
            source_repo=args.source_repo,
        )
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"sync_vendor: {exc}", file=sys.stderr)
        return 1
    print(f"Synced {len(hashes)} canonical fork-grader files into {args.target_repo.resolve() / 'tooling/ci'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
