#!/usr/bin/env python3
"""Deterministic hygiene checks for public Collie repositories.

Enforces three prose rules mechanically:
1. No new top-level files added at the repository root (when --base is given).
2. No forbidden identifiers in tracked text files (via --forbid-pattern).
3. No stray screenshots, videos, or log transcripts added outside allowlisted paths.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import subprocess
import sys


MEDIA_OR_LOG_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp4", ".webm", ".log")
DEFAULT_ALLOWED_MEDIA_PREFIXES = (
    "docs/",
    "fastlane/",
    "images/",
    "assets/",
    "static/",
    "app/src/main/res/",
    "app/src/test/",
    "app/src/androidTest/",
    "desktop/ui/",
    "tests/",
)


def git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ).stdout


def check_repo(
    root: Path,
    *,
    base: str | None = None,
    forbid_patterns: list[str] | None = None,
    allowed_root_files: set[str] | None = None,
    allowed_media_prefixes: tuple[str, ...] = DEFAULT_ALLOWED_MEDIA_PREFIXES,
) -> list[str]:
    problems: list[str] = []
    allowed_root = allowed_root_files or set()
    tracked = [p for p in git(root, "ls-files", "-z").split("\0") if p]

    if base:
        added = [
            p
            for p in git(root, "diff", "--no-renames", "--diff-filter=A", "--name-only", f"{base}..HEAD").splitlines()
            if p
        ]
        for path in added:
            if "/" not in path and path not in allowed_root:
                problems.append(
                    f"{path}: new top-level file at repository root; place under docs/, tooling/, or .github/"
                )
            lower = path.lower()
            if lower.endswith(MEDIA_OR_LOG_SUFFIXES) and not path.startswith(allowed_media_prefixes):
                problems.append(
                    f"{path}: media/log artifact outside allowlisted directories ({', '.join(allowed_media_prefixes)})"
                )

    compiled = [re.compile(pat, re.IGNORECASE) for pat in (forbid_patterns or [])]
    if compiled:
        scan_paths = (
            [
                p
                for p in git(root, "diff", "--no-renames", "--diff-filter=AM", "--name-only", f"{base}..HEAD").splitlines()
                if p
            ]
            if base
            else tracked
        )
        for rel in scan_paths:
            file_path = root / rel
            if not file_path.is_file() or file_path.is_symlink():
                continue
            raw = file_path.read_bytes()
            if b"\x00" in raw[:8192]:
                continue
            text = raw.decode("utf-8", errors="replace")
            for idx, line in enumerate(text.splitlines(), start=1):
                for regex in compiled:
                    if regex.search(line):
                        problems.append(f"{rel}:{idx}: matches forbidden pattern {regex.pattern!r}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--base", help="Compare HEAD against this base ref for added/modified file checks.")
    parser.add_argument("--forbid-pattern", action="append", default=[], help="Case-insensitive regex to forbid.")
    parser.add_argument("--allow-root-file", action="append", default=[], help="Allowlisted top-level filename.")
    args = parser.parse_args(argv)
    problems = check_repo(
        args.root.resolve(),
        base=args.base,
        forbid_patterns=args.forbid_pattern,
        allowed_root_files=set(args.allow_root_file),
    )
    for problem in problems:
        print(problem, file=sys.stderr)
    if not problems:
        print("Public repository hygiene check passed.")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
