"""Unit tests for tools/contracts/check_drift.py."""
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from tools.contracts import check_drift


class ContractDriftTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.producer = self.root / "colliesocket"
        self.consumer = self.root / "collieim-android"
        self.producer.mkdir()
        self.consumer.mkdir()
        self.git(self.producer, "init", "-q", "-b", "main")
        payload = b'{"version":1}\n'
        self.digest = hashlib.sha256(payload).hexdigest()
        target = self.producer / "contracts/pairing/v1/offer.schema.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
        self.git(self.producer, "add", "-A")
        self.git(self.producer, "commit", "-q", "-m", "Add pairing contract")
        self.rev = subprocess.check_output(
            ["git", "-C", str(self.producer), "rev-parse", "HEAD"], text=True
        ).strip()

        cdir = self.consumer / "app/src/test/resources/colliesocket-pairing-v1"
        cdir.mkdir(parents=True, exist_ok=True)
        (cdir / "offer.schema.json").write_bytes(payload)
        self.manifest_rel = "app/src/test/resources/colliesocket-pairing-v1/copy-manifest.json"
        (cdir / "copy-manifest.json").write_text(
            json.dumps({
                "manifest_version": 1,
                "contract_version": "pairing/v1",
                "source_repository": "0cwa/colliesocket",
                "source_revision": self.rev,
                "files": [{"path": "offer.schema.json", "sha256": self.digest}],
            }),
            encoding="utf-8",
        )

    def git(self, repo: Path, *args: str) -> None:
        subprocess.run(
            ["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=t@invalid", "-c", "commit.gpgsign=false", *args],
            check=True,
            stdout=subprocess.DEVNULL,
        )

    def test_matching_consumer_and_producer_passes(self):
        manifest, errors = check_drift.verify_manifest_against_consumer(self.consumer, self.manifest_rel)
        self.assertEqual(errors, [])
        self.assertEqual(
            check_drift.verify_manifest_against_producer(self.producer, "contracts/pairing/v1", manifest),
            [],
        )

    def test_tampered_consumer_file_fails(self):
        (self.consumer / "app/src/test/resources/colliesocket-pairing-v1/offer.schema.json").write_bytes(b"tampered")
        _, errors = check_drift.verify_manifest_against_consumer(self.consumer, self.manifest_rel)
        self.assertEqual(len(errors), 1)
        self.assertIn("hash mismatch", errors[0])

    def test_unknown_producer_revision_fails(self):
        manifest, _ = check_drift.verify_manifest_against_consumer(self.consumer, self.manifest_rel)
        manifest["source_revision"] = "0" * 40
        errors = check_drift.verify_manifest_against_producer(self.producer, "contracts/pairing/v1", manifest)
        self.assertEqual(len(errors), 1)
        self.assertIn("does not contain pinned revision", errors[0])


if __name__ == "__main__":
    unittest.main()
