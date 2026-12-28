#!/usr/bin/env python3
"""Verify cross-repository contract pins across local Collie checkouts.

Checks pinned contract manifests (and unmanifested direct vector fixtures such
as colliesocket-remote-control-v2) in collieim-android against their upstream
producer repositories (such as 0cwa/colliesocket) so silent fixture drift,
unlisted files, or missing checkouts fail closed without editing any checkout.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Any


HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
HEX40_RE = re.compile(r"^[0-9a-f]{40}$")

CONTRACTS = (
    {
        "name": "colliesocket-contract-v3",
        "consumer": "collieim-android",
        "manifest": "app/src/test/resources/colliesocket-contract-v3/copy-manifest.json",
        "pin_file": "PIN.txt",
        "producer": "colliesocket",
        "producer_prefix": "contracts/encrypted-push/v3",
        "require_full_producer_tree": True,
    },
    {
        "name": "colliesocket-pairing-v1",
        "consumer": "collieim-android",
        "manifest": "app/src/test/resources/colliesocket-pairing-v1/copy-manifest.json",
        "producer": "colliesocket",
        "producer_prefix": "contracts/pairing/v1",
        "require_full_producer_tree": False,
    },
    {
        "name": "colliesocket-encrypted-push-v4",
        "consumer": "collieim-android",
        "manifest": "app/src/test/resources/colliesocket-encrypted-push-v4/copy-manifest.json",
        "producer": "colliesocket",
        "producer_prefix": "contracts/encrypted-push/v4",
        "require_full_producer_tree": True,
    },
    {
        "name": "colliesocket-backup-offer-v1",
        "consumer": "collieim-android",
        "manifest": "app/src/test/resources/colliesocket-backup-offer-v1/copy-manifest.json",
        "producer": "colliesocket",
        "producer_prefix": "contracts/backup-offer/v1",
        "require_full_producer_tree": True,
    },
    {
        # Direct vector copy without copy-manifest.json; verify vectors.json
        # against producer origin/main and reject unlisted consumer files.
        "name": "colliesocket-remote-control-v2",
        "consumer": "collieim-android",
        "consumer_dir": "app/src/test/resources/colliesocket-remote-control-v2",
        "direct_files": {
            "vectors.json": "contracts/remote-control/v2/fixtures/vectors.json",
        },
        "producer": "colliesocket",
    },
)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def is_safe_rel_path(rel: str) -> bool:
    if not rel or rel.startswith("/") or "\\" in rel:
        return False
    parts = rel.split("/")
    return all(part not in ("", ".", "..") for part in parts)


def verify_manifest_against_consumer(
    consumer_root: Path, manifest_rel: str, *, allowed_metadata_files: set[str] | None = None
) -> tuple[dict[str, Any] | None, list[str]]:
    errors: list[str] = []
    manifest_path = consumer_root / manifest_rel
    if not manifest_path.is_file() or manifest_path.is_symlink():
        return None, [f"missing manifest: {manifest_path}"]
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return None, [f"unreadable manifest {manifest_path}: {exc}"]
    if not isinstance(manifest, dict):
        return None, [f"{manifest_rel}: manifest root must be a JSON object"]
    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        return manifest, [f"{manifest_rel}: manifest has no files list"]

    base_dir = manifest_path.parent
    manifest_name = manifest_path.name
    pinned_paths: set[str] = set()
    for entry in files:
        if not isinstance(entry, dict):
            errors.append(f"{manifest_rel}: malformed file entry {entry!r}")
            continue
        rel = entry.get("path")
        expected = entry.get("sha256")
        if not isinstance(rel, str) or not isinstance(expected, str):
            errors.append(f"{manifest_rel}: malformed file entry {entry!r}")
            continue
        if not is_safe_rel_path(rel):
            errors.append(f"{manifest_rel}: unsafe relative path {rel!r}")
            continue
        if not HEX64_RE.fullmatch(expected):
            errors.append(f"{manifest_rel}: invalid sha256 for {rel}: {expected!r}")
            continue
        if rel in pinned_paths:
            errors.append(f"{manifest_rel}: duplicate pinned file {rel}")
            continue
        pinned_paths.add(rel)

        target = base_dir / rel
        if target.is_symlink() or not target.is_file():
            errors.append(f"{manifest_rel}: missing or symlinked pinned file {rel}")
            continue
        try:
            target.resolve().relative_to(base_dir.resolve())
        except ValueError:
            errors.append(f"{manifest_rel}: path escapes manifest directory {rel}")
            continue
        actual = sha256_bytes(target.read_bytes())
        if actual != expected:
            errors.append(f"{manifest_rel}: hash mismatch for {rel} (expected {expected}, got {actual})")

    # Verify inventory completeness: no unlisted extra files under base_dir.
    metadata_names = {manifest_name} | (allowed_metadata_files or set())
    if base_dir.is_dir():
        for path in sorted(base_dir.rglob("*")):
            if path.is_dir() and not path.is_symlink():
                continue
            rel_actual = path.relative_to(base_dir).as_posix()
            if rel_actual in metadata_names:
                continue
            if rel_actual not in pinned_paths:
                errors.append(f"{manifest_rel}: unlisted file in consumer directory: {rel_actual}")
    return manifest, errors


def _producer_main_ref(producer_root: Path) -> str | None:
    for ref in ("origin/main", "HEAD"):
        res = subprocess.run(
            ["git", "-C", str(producer_root), "rev-parse", "--verify", f"{ref}^{{commit}}"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip()
    return None


def _read_pin_revision(base_dir: Path, pin_file: str) -> str | None:
    pin_path = base_dir / pin_file
    if not pin_path.is_file() or pin_path.is_symlink():
        return None
    text = pin_path.read_text(encoding="utf-8")
    match = re.search(r"pin:\s*([0-9a-f]{40})\b", text, re.IGNORECASE)
    return match.group(1).lower() if match else None


def verify_manifest_against_producer(
    producer_root: Path,
    producer_prefix: str,
    manifest: dict[str, Any],
    *,
    pinned_revision: str | None = None,
    require_full_producer_tree: bool = True,
) -> list[str]:
    errors: list[str] = []
    main_commit = _producer_main_ref(producer_root)
    if not main_commit:
        return [f"producer {producer_root.name} has no resolvable main/HEAD commit"]

    rev = manifest.get("source_revision") or pinned_revision
    if not isinstance(rev, str) or not HEX40_RE.fullmatch(rev):
        return [f"manifest missing valid 40-hex source_revision (got {rev!r})"]
    check_rev = subprocess.run(
        ["git", "-C", str(producer_root), "cat-file", "-e", f"{rev}^{{commit}}"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    if check_rev.returncode != 0:
        return [f"producer {producer_root.name} does not contain pinned revision {rev}"]
    anc = subprocess.run(
        ["git", "-C", str(producer_root), "merge-base", "--is-ancestor", rev, main_commit],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if anc.returncode != 0:
        errors.append(
            f"producer {producer_root.name} pinned revision {rev} is not an ancestor of {main_commit}"
        )
    target_rev = rev

    # Verify every pinned file matches producer byte-for-byte at target_rev.
    pinned_paths: set[str] = set()
    for entry in manifest.get("files", []):
        if not isinstance(entry, dict):
            continue
        rel = entry.get("path")
        expected = entry.get("sha256")
        if not isinstance(rel, str) or not isinstance(expected, str):
            continue
        pinned_paths.add(rel)
        spec = f"{target_rev}:{producer_prefix}/{rel}"
        blob = subprocess.run(
            ["git", "-C", str(producer_root), "cat-file", "blob", spec],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        if blob.returncode != 0:
            errors.append(f"producer {producer_root.name} missing {spec}")
            continue
        actual = sha256_bytes(blob.stdout)
        if actual != expected:
            errors.append(f"producer {producer_root.name} {spec} hash mismatch (manifest {expected}, git {actual})")

    # Check producer tree inventory completeness when the consumer pins the full contract tree.
    if require_full_producer_tree:
        ls_tree = subprocess.run(
            ["git", "-C", str(producer_root), "ls-tree", "-r", "--name-only", f"{target_rev}:{producer_prefix}"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        if ls_tree.returncode != 0:
            errors.append(f"producer {producer_root.name} missing tree {target_rev}:{producer_prefix}")
        else:
            producer_files = {
                line.strip()
                for line in ls_tree.stdout.splitlines()
                if line.strip() and line.strip() != "copy-manifest.json"
            }
            unpinned = sorted(producer_files - pinned_paths)
            for extra in unpinned:
                errors.append(f"producer {producer_root.name} {producer_prefix}/{extra} is not listed in copy-manifest.json")

    # Detect producer-ahead drift: any diff in producer_prefix between target_rev and main_commit.
    if target_rev != main_commit:
        diff = subprocess.run(
            ["git", "-C", str(producer_root), "diff", "--name-only", target_rev, main_commit, "--", producer_prefix],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        if diff.returncode == 0 and diff.stdout.strip():
            changed = ", ".join(diff.stdout.strip().splitlines())
            errors.append(
                f"producer {producer_root.name} ahead of pin {target_rev[:12]} at {main_commit[:12]} in {changed}"
            )
    return errors


def verify_direct_files_against_consumer(
    consumer_root: Path, consumer_dir_rel: str, direct_files: dict[str, str]
) -> list[str]:
    errors: list[str] = []
    base_dir = consumer_root / consumer_dir_rel
    if base_dir.is_symlink() or not base_dir.is_dir():
        return [f"missing consumer contract directory: {base_dir}"]

    expected_paths: set[str] = set()
    for rel in direct_files:
        if not is_safe_rel_path(rel):
            errors.append(f"{consumer_dir_rel}: unsafe relative path {rel!r}")
            continue
        expected_paths.add(rel)
        target = base_dir / rel
        if target.is_symlink() or not target.is_file():
            errors.append(f"{consumer_dir_rel}: missing or symlinked direct file {rel}")
            continue
        try:
            target.resolve().relative_to(base_dir.resolve())
        except ValueError:
            errors.append(f"{consumer_dir_rel}: path escapes contract directory {rel}")

    for path in sorted(base_dir.rglob("*")):
        if path.is_dir() and not path.is_symlink():
            continue
        rel_actual = path.relative_to(base_dir).as_posix()
        if rel_actual not in expected_paths:
            errors.append(f"{consumer_dir_rel}: unlisted file in consumer directory: {rel_actual}")
    return errors


def verify_direct_files_against_producer(
    producer_root: Path, consumer_root: Path, consumer_dir_rel: str, direct_files: dict[str, str]
) -> list[str]:
    errors: list[str] = []
    main_commit = _producer_main_ref(producer_root)
    if not main_commit:
        return [f"producer {producer_root.name} has no resolvable main/HEAD commit"]

    base_dir = consumer_root / consumer_dir_rel
    for consumer_rel, producer_rel in direct_files.items():
        if not is_safe_rel_path(consumer_rel) or not is_safe_rel_path(producer_rel):
            errors.append(f"{consumer_dir_rel}: unsafe relative mapping {consumer_rel!r} -> {producer_rel!r}")
            continue
        target = base_dir / consumer_rel
        if target.is_symlink() or not target.is_file():
            continue
        spec = f"{main_commit}:{producer_rel}"
        blob = subprocess.run(
            ["git", "-C", str(producer_root), "cat-file", "blob", spec],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        if blob.returncode != 0:
            errors.append(f"producer {producer_root.name} missing {spec}")
            continue
        consumer_hash = sha256_bytes(target.read_bytes())
        producer_hash = sha256_bytes(blob.stdout)
        if consumer_hash != producer_hash:
            errors.append(
                f"producer {producer_root.name} {spec} hash mismatch (consumer {consumer_hash}, git {producer_hash})"
            )
    return errors


def check_all(dev_root: Path) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for item in CONTRACTS:
        consumer_root = dev_root / item["consumer"]
        producer_root = dev_root / item["producer"]
        if not consumer_root.is_dir():
            results.append({
                "contract": item["name"],
                "status": "MISSING",
                "errors": [f"missing consumer checkout {consumer_root}"],
            })
            continue
        if "direct_files" in item:
            errors = verify_direct_files_against_consumer(
                consumer_root, item["consumer_dir"], item["direct_files"]
            )
            if not producer_root.is_dir():
                errors.append(f"missing producer checkout {producer_root}")
            elif not errors:
                errors.extend(
                    verify_direct_files_against_producer(
                        producer_root, consumer_root, item["consumer_dir"], item["direct_files"]
                    )
                )
        else:
            pin_file = item.get("pin_file")
            allowed_meta = {pin_file} if isinstance(pin_file, str) else set()
            manifest, errors = verify_manifest_against_consumer(
                consumer_root, item["manifest"], allowed_metadata_files=allowed_meta
            )
            pinned_rev = None
            if isinstance(pin_file, str):
                pinned_rev = _read_pin_revision((consumer_root / item["manifest"]).parent, pin_file)
            if not producer_root.is_dir():
                errors.append(f"missing producer checkout {producer_root}")
            elif manifest and not errors:
                errors.extend(
                    verify_manifest_against_producer(
                        producer_root,
                        item["producer_prefix"],
                        manifest,
                        pinned_revision=pinned_rev,
                        require_full_producer_tree=bool(item.get("require_full_producer_tree", True)),
                    )
                )
        results.append({
            "contract": item["name"],
            "status": "OK" if not errors else "DRIFT",
            "errors": errors,
        })
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dev-root", type=Path, default=Path(__file__).resolve().parents[3])
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--allow-missing",
        action="store_true",
        help="Exit 0 when checkouts are missing (otherwise missing checkouts fail closed).",
    )
    args = parser.parse_args(argv)
    results = check_all(args.dev_root)
    if args.json:
        print(json.dumps({"schema": 1, "results": results}, indent=2))
    else:
        for res in results:
            detail = "; ".join(res["errors"]) if res["errors"] else "manifest and producer hashes match"
            print(f"{res['status']} {res['contract']}: {detail}")
    failing = {"DRIFT"} if args.allow_missing else {"DRIFT", "MISSING"}
    return 1 if any(r["status"] in failing for r in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
