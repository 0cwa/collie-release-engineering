#!/usr/bin/env python3
"""Read-only quality scorecard across all nine public Collie repositories.

Collects Grove/Poteto health indicators from the GitHub REST API (or an offline
JSON snapshot for deterministic tests):
- Merged PR count and revert rate (target < 1%)
- Median and p95 PR workflow run duration (minutes)
- Scheduled nightly pass rate and open failure issue count
- AGENTS.md line count (tracking prose-to-check discipline)
"""
from __future__ import annotations

import argparse
import base64
from datetime import datetime
import json
import math
from pathlib import Path
import re
import subprocess
import sys
from typing import Any


REPOSITORIES = (
    "0cwa/collieim-android",
    "0cwa/Collie-Desktop",
    "0cwa/collie-pack",
    "0cwa/colliesocket",
    "0cwa/collie-howl",
    "0cwa/collie-barkup",
    "0cwa/collie-whistle",
    "0cwa/Collieglot",
    "0cwa/collie-release-engineering",
)

REVERT_TITLE_RE = re.compile(r'^\s*revert(?:\s+"|[:\s])', re.IGNORECASE)


def github_get(endpoint: str) -> Any:
    result = subprocess.run(
        [
            "gh", "api", "--hostname", "github.com", "--method", "GET",
            "-H", "Accept: application/vnd.github+json", endpoint,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(result.stdout)


def parse_iso(ts: str) -> float:
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()


def percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil(pct * len(ordered)) - 1))
    return ordered[idx]


def summarize_repo(repo: str, raw: dict[str, Any]) -> dict[str, Any]:
    merged_prs = [pr for pr in raw.get("pulls", []) if pr.get("merged_at")]
    reverts = [pr for pr in merged_prs if REVERT_TITLE_RE.search(pr.get("title", ""))]
    revert_rate = (len(reverts) / len(merged_prs)) if merged_prs else 0.0

    pr_durations_min: list[float] = []
    nightly_total = 0
    nightly_passed = 0
    for run in raw.get("runs", []):
        if run.get("status") != "completed":
            continue
        event = run.get("event")
        if event == "pull_request" and run.get("conclusion") in ("success", "failure"):
            start = run.get("run_started_at") or run.get("created_at")
            end = run.get("updated_at")
            if start and end:
                mins = max(0.0, (parse_iso(end) - parse_iso(start)) / 60.0)
                pr_durations_min.append(mins)
        elif event == "schedule" and run.get("conclusion") in ("success", "failure"):
            nightly_total += 1
            if run.get("conclusion") == "success":
                nightly_passed += 1

    open_nightly_issues = sum(
        1
        for issue in raw.get("issues", [])
        if "nightly" in issue.get("title", "").lower() and "pull_request" not in issue
    )

    return {
        "repository": repo,
        "merged_prs_sampled": len(merged_prs),
        "reverts": len(reverts),
        "revert_rate_pct": round(revert_rate * 100.0, 2),
        "pr_median_min": round(percentile(pr_durations_min, 0.50), 1) if pr_durations_min else None,
        "pr_p95_min": round(percentile(pr_durations_min, 0.95), 1) if pr_durations_min else None,
        "nightly_runs": nightly_total,
        "nightly_pass_pct": round((nightly_passed / nightly_total) * 100.0, 1) if nightly_total else None,
        "open_nightly_issues": open_nightly_issues,
        "agents_md_lines": raw.get("agents_md_lines"),
    }


def collect_repo(repo: str, limit: int, get=github_get) -> dict[str, Any]:
    pulls = get(f"repos/{repo}/pulls?state=closed&sort=updated&direction=desc&per_page={limit}")
    runs = get(f"repos/{repo}/actions/runs?per_page={limit}").get("workflow_runs", [])
    try:
        issues = get(f"repos/{repo}/issues?state=open&per_page=50")
    except subprocess.CalledProcessError:
        issues = []
    agents_lines: int | None = None
    try:
        content = get(f"repos/{repo}/contents/AGENTS.md")
        if isinstance(content, dict) and content.get("content"):
            decoded = base64.b64decode(content["content"]).decode("utf-8", errors="replace")
            agents_lines = len(decoded.splitlines())
    except subprocess.CalledProcessError:
        agents_lines = None
    return {
        "pulls": pulls,
        "runs": runs,
        "issues": issues,
        "agents_md_lines": agents_lines,
    }


def format_markdown(rows: list[dict[str, Any]]) -> str:
    lines = [
        "| Repository | Merged PRs | Reverts (%) | PR p50 / p95 (m) | Nightly pass | Open nightly issues | `AGENTS.md` lines |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in rows:
        p50 = f"{row['pr_median_min']}" if row["pr_median_min"] is not None else "n/a"
        p95 = f"{row['pr_p95_min']}" if row["pr_p95_min"] is not None else "n/a"
        nightly = f"{row['nightly_pass_pct']}% ({row['nightly_runs']})" if row["nightly_runs"] else "none"
        agents = str(row["agents_md_lines"]) if row["agents_md_lines"] is not None else "none"
        lines.append(
            f"| `{row['repository']}` | {row['merged_prs_sampled']} | {row['reverts']} ({row['revert_rate_pct']}%) | "
            f"{p50} / {p95} | {nightly} | {row['open_nightly_issues']} | {agents} |"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=50, help="Recent closed PRs and workflow runs per repo (max 100).")
    parser.add_argument("--snapshot", type=Path, help="Offline JSON snapshot mapping repo -> raw payload.")
    parser.add_argument("--json", action="store_true", help="Output JSON instead of Markdown.")
    args = parser.parse_args(argv)
    if args.snapshot:
        snapshot = json.loads(args.snapshot.read_text(encoding="utf-8"))
        rows = [summarize_repo(repo, snapshot.get(repo, {})) for repo in REPOSITORIES if repo in snapshot]
    else:
        rows = [summarize_repo(repo, collect_repo(repo, min(max(args.limit, 1), 100))) for repo in REPOSITORIES]
    if args.json:
        print(json.dumps({"schema": 1, "repositories": rows}, indent=2))
    else:
        print(format_markdown(rows), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
