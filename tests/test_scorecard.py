import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

from tools.ci import scorecard


class ScorecardTest(unittest.TestCase):
    def test_summarize_repo_computes_reverts_percentiles_and_nightly_including_timeouts(self):
        raw = {
            "pulls": [
                {"title": "Add feature", "merged_at": "2026-12-15T10:00:00Z"},
                {"title": 'Revert "Broken thing"', "merged_at": "2026-12-15T11:00:00Z"},
                {"title": None, "merged_at": "2026-12-15T11:30:00Z"},
                {"title": "Unmerged draft", "merged_at": None},
            ],
            "runs": [
                {
                    "status": "completed",
                    "event": "pull_request",
                    "conclusion": "success",
                    "run_started_at": "2026-12-15T10:00:00Z",
                    "updated_at": "2026-12-15T10:10:00Z",
                },
                {
                    "status": "completed",
                    "event": "pull_request",
                    "conclusion": "failure",
                    "run_started_at": "2026-12-15T11:00:00Z",
                    "updated_at": "2026-12-15T11:30:00Z",
                },
                {
                    "status": "completed",
                    "event": "pull_request",
                    "conclusion": "success",
                    "run_started_at": "not-a-timestamp",
                    "updated_at": "2026-12-15T11:30:00Z",
                },
            ],
            "scheduled_runs": [
                {"status": "completed", "event": "schedule", "name": "Nightly property verification", "conclusion": "success"},
                {"status": "completed", "event": "schedule", "name": "Nightly property verification", "conclusion": "timed_out"},
                {"status": "completed", "event": "schedule", "name": "Publish F-Droid feeds", "conclusion": "failure"},
            ],
            "issues": [
                {"title": "Nightly property verification failure"},
                {"title": None},
                {"title": "Nightly PR", "pull_request": {}},
            ],
            "agents_md_lines": 27,
        }
        row = scorecard.summarize_repo("0cwa/Collie-Desktop", raw)
        self.assertEqual(row["merged_prs_sampled"], 3)
        self.assertEqual(row["reverts"], 1)
        self.assertAlmostEqual(row["revert_rate_pct"], 33.33)
        self.assertEqual(row["pr_median_min"], 10.0)
        self.assertEqual(row["pr_p95_min"], 30.0)
        # Timed-out nightly run counts in denominator; non-nightly feeds cron is excluded.
        self.assertEqual(row["nightly_runs"], 2)
        self.assertEqual(row["nightly_pass_pct"], 50.0)
        self.assertEqual(row["open_nightly_issues"], 1)
        self.assertEqual(row["agents_md_lines"], 27)

    def test_empty_merged_prs_reports_none_revert_rate(self):
        row = scorecard.summarize_repo("0cwa/collie-howl", {"pulls": [], "runs": [], "issues": []})
        self.assertIsNone(row["revert_rate_pct"])
        md = scorecard.format_markdown([row])
        self.assertIn("| n/a |", md)

    def test_collect_repo_records_api_errors_without_crashing(self):
        def failing_get(endpoint: str):
            raise subprocess.CalledProcessError(1, ["gh", "api", endpoint])

        raw = scorecard.collect_repo("0cwa/collie-howl", 10, get=failing_get)
        self.assertGreaterEqual(len(raw["errors"]), 4)
        self.assertIsNone(raw["issues"])
        row = scorecard.summarize_repo("0cwa/collie-howl", raw)
        self.assertIsNone(row["open_nightly_issues"])
        self.assertEqual(row["errors"], raw["errors"])

    def test_main_snapshot_rejects_malformed_json(self):
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "bad.json"
            bad.write_text("[]", encoding="utf-8")
            err = io.StringIO()
            with redirect_stderr(err):
                rc = scorecard.main(["--snapshot", str(bad)])
            self.assertEqual(rc, 1)

            good = Path(td) / "snap.json"
            good.write_text(json.dumps({"0cwa/collie-howl": {"pulls": [], "runs": [], "issues": []}}), encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                rc = scorecard.main(["--snapshot", str(good), "--json"])
            self.assertEqual(rc, 0)
            parsed = json.loads(out.getvalue())
            self.assertEqual(parsed["schema"], 1)

    def test_scorecard_includes_all_ten_public_repositories(self):
        self.assertEqual(len(scorecard.REPOSITORIES), 10)
        self.assertIn("0cwa/SpeechDog", scorecard.REPOSITORIES)
        self.assertIn("0cwa/Collieglot", scorecard.REPOSITORIES)


if __name__ == "__main__":
    unittest.main()
