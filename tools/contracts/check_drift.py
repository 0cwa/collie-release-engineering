#!/usr/bin/env python3
"""Verify cross-repository contract pins across local Collie checkouts.

Checks pinned contract manifests in collieim-android against their upstream
producer repositories (such as 0cwa/colliesocket) so silent fixture drift is
caught automatically without editing any checkout.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from typing import Any


CONTRACTS = (
    {
        "name": "colliesocket-pairing-v1",
        "consumer": "collieim-android",
        "manifest": "app/src/test/resources/colliesocket-pairing-v1/copy-manifest.json",
        "producer": "colliesocket",
        "producer_prefix": "contracts/pairing/v1",
    },
    {
        "name": "colliesocket-encrypted-push-v4",
        "consumer": "collieim-android",
        "manifest": "app/src/test/resources/colliesocket-encrypted-push-v4/copy-manifest.json",
        "producer": "colliesocket",
        "producer_prefix": "contracts/encrypted-push/v4",
    },
)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def verify_manifest_against_consumer(consumer_root: Path, manifest_rel: str) -> tuple[dict[str, Any] | None, list[str]]:
    errors: list[str] = []
    manifest_path = consumer_root / manifest_rel
    if not manifest_path.is_file():
        return None, [f"missing manifest: {manifest_path}"]
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return None, [f"unreadable manifest {manifest_path}: {exc}"]
    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        return manifest, [f"{manifest_rel}: manifest has no files list"]
    base_dir = manifest_path.parent
    for entry in files:
        rel = entry.get("path")
        expected = entry.get("sha256")
        if not isinstance(rel, str) or not isinstance(expected, str):
            errors.append(f"{manifest_rel}: malformed file entry {entry!r}")
            continue
        target = base_dir / rel
        if not target.is_file():
            errors.append(f"{manifest_rel}: missing pinned file {rel}")
            continue
        actual = sha256_bytes(target.read_bytes())
        if actual != expected:
            errors.append(f"{manifest_rel}: hash mismatch for {rel} (expected {expected}, got {actual})")
    return manifest, errors


def verify_manifest_against_producer(
    producer_root: Path, producer_prefix: str, manifest: dict[str, Any]
) -> list[str]:
    errors: list[str] = []
    rev = manifest.get("source_revision")
    if not isinstance(rev, str) or not rev:
        return ["manifest missing source_revision"]
    # Verify the pinned commit exists in the producer repository and its files match byte-for-byte.
    check_rev = subprocess.run(
        ["git", "-C", str(producer_root), "cat-file", "-e", f"{rev}^{{commit}}"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    if check_rev.returncode != 0:
        return [f"producer {producer_root.name} does not contain pinned revision {rev}"]
    for entry in manifest.get("files", []):
        rel = entry["path"]
        expected = entry["sha256"]
        spec = f"{rev}:{producer_prefix}/{rel}"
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
    return errors


def check_all(dev_root: Path) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for item in CONTRACTS:
        consumer_root = dev_root / item["consumer"]
        producer_root = dev_root / item["producer"]
        if not consumer_root.is_dir():
            results.append({"contract": item["name"], "status": "SKIPPED", "errors": [f"missing {consumer_root}"]})
            continue
        manifest, errors = verify_manifest_against_consumer(consumer_root, item["manifest"])
        if manifest and not errors and producer_root.is_dir():
            errors.extend(verify_manifest_against_producer(producer_root, item["producer_prefix"], manifest))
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
    args = parser.parse_args(argv)
    results = check_all(args.dev_root)
    if args.json:
        print(json.dumps({"schema": 1, "results": results}, indent=2))
    else:
        for res in results:
            detail = "; ".join(res["errors"]) if res["errors"] else "manifest and producer hashes match"
            print(f"{res['status']} {res['contract']}: {detail}")
    return 1 if any(r["status"] == "DRIFT" for r in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
