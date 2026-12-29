import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout

from tools.contracts import check_drift


def _init_git_repo(repo: Path) -> None:
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@collie.invalid"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)


def _commit_all(repo: Path, msg: str) -> str:
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", msg], check=True)
    return subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()


class ContractDriftTest(unittest.TestCase):
    def _make_pair(self, tmp: Path) -> tuple[Path, Path, str]:
        consumer = tmp / "collieim-android"
        producer = tmp / "colliesocket"
        producer.mkdir(parents=True)
        _init_git_repo(producer)

        specs = [
            ("contracts/encrypted-push/v3", "app/src/test/resources/colliesocket-contract-v3", False),
            ("contracts/pairing/v1", "app/src/test/resources/colliesocket-pairing-v1", True),
            ("contracts/encrypted-push/v4", "app/src/test/resources/colliesocket-encrypted-push-v4", True),
            ("contracts/backup-offer/v1", "app/src/test/resources/colliesocket-backup-offer-v1", True),
        ]
        payload = b'{"ok":true}\n'
        digest = check_drift.sha256_bytes(payload)
        for p_pref, _, _ in specs:
            f = producer / p_pref / "schema.json"
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(payload)
        rc_v2_producer = producer / "contracts/remote-control/v2/fixtures/vectors.json"
        rc_v2_producer.parent.mkdir(parents=True, exist_ok=True)
        rc_v2_producer.write_bytes(payload)
        rev = _commit_all(producer, "initial contracts")

        for _, c_dir, with_rev in specs:
            base = consumer / c_dir
            base.mkdir(parents=True, exist_ok=True)
            (base / "schema.json").write_bytes(payload)
            manifest = {"files": [{"path": "schema.json", "sha256": digest}]}
            if with_rev:
                manifest["source_revision"] = rev
            else:
                (base / "PIN.txt").write_text(f"CollieSocket v3 contract pin: {rev}.\n", encoding="utf-8")
            (base / "copy-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        rc_v2_consumer = consumer / "app/src/test/resources/colliesocket-remote-control-v2/vectors.json"
        rc_v2_consumer.parent.mkdir(parents=True, exist_ok=True)
        rc_v2_consumer.write_bytes(payload)
        return consumer, producer, rev

    def test_clean_pair_passes_end_to_end(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            self._make_pair(tmp)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = check_drift.main(["--dev-root", str(tmp), "--json"])
            self.assertEqual(rc, 0, buf.getvalue())
            data = json.loads(buf.getvalue())
            self.assertTrue(all(r["status"] == "OK" for r in data["results"]))

    def test_missing_consumer_or_producer_fails_closed(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = check_drift.main(["--dev-root", str(tmp)])
            self.assertEqual(rc, 1)
            self.assertIn("MISSING", buf.getvalue())

            # --allow-missing exits 0 cleanly for offline runs without sibling checkouts.
            buf_allow = io.StringIO()
            with redirect_stdout(buf_allow):
                rc_allow = check_drift.main(["--dev-root", str(tmp), "--allow-missing"])
            self.assertEqual(rc_allow, 0)
            self.assertIn("MISSING", buf_allow.getvalue())

            # Consumer present, producer absent -> must still fail closed (DRIFT).
            consumer, producer, _ = self._make_pair(tmp)
            for p in sorted(producer.rglob("*"), reverse=True):
                if p.is_file() or p.is_symlink():
                    p.unlink()
                else:
                    p.rmdir()
            producer.rmdir()
            results = check_drift.check_all(tmp)
            self.assertTrue(all(r["status"] == "DRIFT" for r in results))
            self.assertTrue(any("missing producer checkout" in e for e in results[0]["errors"]))

    def test_malformed_json_and_path_traversal_fail_closed(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            for raw in ("[]", "null", "{bad json", json.dumps({"files": [None]})):
                manifest_path = tmp / "copy-manifest.json"
                manifest_path.write_text(raw, encoding="utf-8")
                _, errors = check_drift.verify_manifest_against_consumer(tmp, "copy-manifest.json")
                self.assertTrue(errors, f"expected errors for {raw!r}")

            bad_rel = json.dumps({"files": [{"path": "../escape.json", "sha256": "a" * 64}]})
            (tmp / "copy-manifest.json").write_text(bad_rel, encoding="utf-8")
            _, errors = check_drift.verify_manifest_against_consumer(tmp, "copy-manifest.json")
            self.assertTrue(any("unsafe relative path" in e for e in errors))

    def test_unlisted_file_and_hash_mismatch_and_producer_ahead_detected(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            consumer, producer, _ = self._make_pair(tmp)

            # Unlisted file in consumer directory.
            extra = consumer / "app/src/test/resources/colliesocket-pairing-v1/extra.json"
            extra.write_text("{}", encoding="utf-8")
            res = {r["contract"]: r for r in check_drift.check_all(tmp)}
            self.assertEqual(res["colliesocket-pairing-v1"]["status"], "DRIFT")
            self.assertTrue(any("unlisted file" in e for e in res["colliesocket-pairing-v1"]["errors"]))
            extra.unlink()

            # Producer moves ahead of consumer pin on main.
            (producer / "contracts/encrypted-push/v4/schema.json").write_bytes(b'{"ok":false}\n')
            _commit_all(producer, "update v4 schema")
            res = {r["contract"]: r for r in check_drift.check_all(tmp)}
            self.assertEqual(res["colliesocket-encrypted-push-v4"]["status"], "DRIFT")
            self.assertTrue(any("ahead of pin" in e for e in res["colliesocket-encrypted-push-v4"]["errors"]))

    def test_backup_offer_and_remote_control_v2_drift_detected(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            consumer, producer, _ = self._make_pair(tmp)

            # Unlisted file in remote-control-v2 consumer directory fails closed.
            extra_rc = consumer / "app/src/test/resources/colliesocket-remote-control-v2/extra.json"
            extra_rc.write_text("{}", encoding="utf-8")
            res = {r["contract"]: r for r in check_drift.check_all(tmp)}
            self.assertEqual(res["colliesocket-remote-control-v2"]["status"], "DRIFT")
            self.assertTrue(any("unlisted file" in e for e in res["colliesocket-remote-control-v2"]["errors"]))
            extra_rc.unlink()

            # Producer change on remote-control-v2 vectors.json fails closed.
            (producer / "contracts/remote-control/v2/fixtures/vectors.json").write_bytes(b'{"ok":false}\n')
            # Producer change on backup-offer-v1 also fails closed as ahead of pin.
            (producer / "contracts/backup-offer/v1/schema.json").write_bytes(b'{"ok":false}\n')
            _commit_all(producer, "update backup-offer and remote-control-v2")
            res = {r["contract"]: r for r in check_drift.check_all(tmp)}
            self.assertEqual(res["colliesocket-backup-offer-v1"]["status"], "DRIFT")
            self.assertTrue(any("ahead of pin" in e for e in res["colliesocket-backup-offer-v1"]["errors"]))
            self.assertEqual(res["colliesocket-remote-control-v2"]["status"], "DRIFT")
            self.assertTrue(any("hash mismatch" in e for e in res["colliesocket-remote-control-v2"]["errors"]))


if __name__ == "__main__":
    unittest.main()
