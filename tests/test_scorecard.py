"""Unit tests for tools/ci/scorecard.py."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from tools.ci import scorecard


class ScorecardTest(unittest.TestCase):
    def test_summarize_repo_computes_reverts_percentiles_and_nightly_rate(self):
        raw = {
            "pulls": [
                {"title": "Add check", "merged_at": "2026-12-15T10:00:00Z"},
                {"title": 'Revert "Add check"', "merged_at": "2026-12-15T11:00:00Z"},
                {"title": "Unmerged draft", "merged_at": None},
            ],
            "runs": [
                {
                    "status": "completed",
                    "event": "pull_request",
                    "conclusion": "success",
                    "run_started_at": "2026-12-15T10:00:00Z",
                    "updated_at": "2026-12-15T10:05:00Z",
                },
                {
                    "status": "completed",
                    "event": "pull_request",
                    "conclusion": "success",
                    "run_started_at": "2026-12-15T11:00:00Z",
                    "updated_at": "2026-12-15T11:15:00Z",
                },
                {
                    "status": "completed",
                    "event": "schedule",
                    "conclusion": "success",
                },
                {
                    "status": "completed",
                    "event": "schedule",
                    "conclusion": "failure",
                },
            ],
            "issues": [
                {"title": "Nightly checks are failing"},
                {"title": "Nightly PR", "pull_request": {"url": "..."}},
            ],
            "agents_md_lines": 27,
        }
        row = scorecard.summarize_repo("0cwa/Collie-Desktop", raw)
        self.assertEqual(row["merged_prs_sampled"], 2)
        self.assertEqual(row["reverts"], 1)
        self.assertEqual(row["revert_rate_pct"], 50.0)
        self.assertEqual(row["pr_median_min"], 5.0)
        self.assertEqual(row["pr_p95_min"], 15.0)
        self.assertEqual(row["nightly_runs"], 2)
        self.assertEqual(row["nightly_pass_pct"], 50.0)
        self.assertEqual(row["open_nightly_issues"], 1)
        self.assertEqual(row["agents_md_lines"], 27)

    def test_offline_snapshot_cli_outputs_markdown_and_json(self):
        snap = {"0cwa/collie-howl": {"pulls": [], "runs": [], "issues": [], "agents_md_lines": 9}}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "snap.json"
            path.write_text(json.dumps(snap), encoding="utf-8")
            md_out = io.StringIO()
            with contextlib.redirect_stdout(md_out):
                self.assertEqual(scorecard.main(["--snapshot", str(path)]), 0)
            self.assertIn("`0cwa/collie-howl`", md_out.getvalue())

            json_out = io.StringIO()
            with contextlib.redirect_stdout(json_out):
                self.assertEqual(scorecard.main(["--snapshot", str(path), "--json"]), 0)
            parsed = json.loads(json_out.getvalue())
            self.assertEqual(parsed["repositories"][0]["agents_md_lines"], 9)


if __name__ == "__main__":
    unittest.main()
