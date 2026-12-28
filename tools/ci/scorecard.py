#!/usr/bin/env python3
"""Read-only quality scorecard across all ten public Collie repositories.

Collects health indicators from the GitHub REST API (or an offline JSON snapshot
for deterministic tests):
- Merged PR count and revert rate (target < 1%)
- Median and p95 PR workflow run duration (minutes)
- Scheduled nightly pass rate (including timeouts/startup failures) and open nightly issues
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
    "0cwa/SpeechDog",
    "0cwa/collie-release-engineering",
)

REVERT_TITLE_RE = re.compile(r'^\s*revert(?:\s+"|[:\s])', re.IGNORECASE)
FAILURE_CONCLUSIONS = frozenset({"failure", "timed_out", "startup_failure", "action_required"})
NIGHTLY_WORKFLOW_RE = re.compile(r"(nightly|property|fuzz|security)", re.IGNORECASE)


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


def parse_iso(ts: Any) -> float | None:
    if not isinstance(ts, str) or not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil(pct * len(ordered)) - 1))
    return ordered[idx]


def _is_nightly_run(run: dict[str, Any]) -> bool:
    name = str(run.get("name") or "")
    path = str(run.get("path") or "")
    if not name and not path:
        return True
    return bool(NIGHTLY_WORKFLOW_RE.search(name) or NIGHTLY_WORKFLOW_RE.search(path))


def summarize_repo(repo: str, raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raw = {}
    errors = [str(e) for e in raw.get("errors", [])] if isinstance(raw.get("errors"), list) else []
    pulls = [p for p in (raw.get("pulls") or []) if isinstance(p, dict)] if isinstance(raw.get("pulls"), list) else []
    runs = [r for r in (raw.get("runs") or []) if isinstance(r, dict)] if isinstance(raw.get("runs"), list) else []
    sched_runs = (
        [r for r in (raw.get("scheduled_runs") or []) if isinstance(r, dict)]
        if isinstance(raw.get("scheduled_runs"), list)
        else None
    )
    issues = [i for i in (raw.get("issues") or []) if isinstance(i, dict)] if isinstance(raw.get("issues"), list) else []

    merged_prs = [pr for pr in pulls if pr.get("merged_at")]
    reverts = [pr for pr in merged_prs if REVERT_TITLE_RE.search(str(pr.get("title") or ""))]
    revert_rate_pct = round((len(reverts) / len(merged_prs)) * 100.0, 2) if merged_prs else None

    pr_durations_min: list[float] = []
    for run in runs:
        if run.get("status") != "completed" or run.get("event") != "pull_request":
            continue
        conclusion = run.get("conclusion")
        if conclusion != "success" and conclusion not in FAILURE_CONCLUSIONS:
            continue
        start = parse_iso(run.get("run_started_at") or run.get("created_at"))
        end = parse_iso(run.get("updated_at"))
        if start is not None and end is not None:
            pr_durations_min.append(max(0.0, (end - start) / 60.0))

    nightly_source = sched_runs if sched_runs is not None else [r for r in runs if r.get("event") == "schedule"]
    nightly_total = 0
    nightly_passed = 0
    for run in nightly_source:
        if run.get("status") != "completed" or not _is_nightly_run(run):
            continue
        conclusion = run.get("conclusion")
        if conclusion == "success":
            nightly_total += 1
            nightly_passed += 1
        elif conclusion in FAILURE_CONCLUSIONS:
            nightly_total += 1

    open_nightly_issues = (
        None
        if raw.get("issues") is None
        else sum(
            1
            for issue in issues
            if "nightly" in str(issue.get("title") or "").lower() and "pull_request" not in issue
        )
    )

    return {
        "repository": repo,
        "merged_prs_sampled": len(merged_prs),
        "reverts": len(reverts),
        "revert_rate_pct": revert_rate_pct,
        "pr_median_min": round(percentile(pr_durations_min, 0.50), 1) if pr_durations_min else None,
        "pr_p95_min": round(percentile(pr_durations_min, 0.95), 1) if pr_durations_min else None,
        "nightly_runs": nightly_total,
        "nightly_pass_pct": round((nightly_passed / nightly_total) * 100.0, 1) if nightly_total else None,
        "open_nightly_issues": open_nightly_issues,
        "agents_md_lines": raw.get("agents_md_lines"),
        "errors": errors,
    }


def collect_repo(repo: str, limit: int, get=github_get) -> dict[str, Any]:
    errors: list[str] = []

    def safe_get(label: str, endpoint: str, default: Any) -> Any:
        try:
            return get(endpoint)
        except (subprocess.CalledProcessError, OSError, json.JSONDecodeError, ValueError) as exc:
            errors.append(f"{label}: {exc}")
            return default

    pulls = safe_get("pulls", f"repos/{repo}/pulls?state=closed&sort=updated&direction=desc&per_page={limit}", [])
    runs_resp = safe_get("pr_runs", f"repos/{repo}/actions/runs?event=pull_request&per_page={limit}", {})
    runs = runs_resp.get("workflow_runs", []) if isinstance(runs_resp, dict) else []
    sched_resp = safe_get("schedule_runs", f"repos/{repo}/actions/runs?event=schedule&per_page={limit}", {})
    sched_runs = sched_resp.get("workflow_runs", []) if isinstance(sched_resp, dict) else []
    issues = safe_get("issues", f"repos/{repo}/issues?state=open&per_page=50", None)

    agents_lines: int | None = None
    try:
        content = get(f"repos/{repo}/contents/AGENTS.md")
        if isinstance(content, dict) and isinstance(content.get("content"), str):
            decoded = base64.b64decode(content["content"]).decode("utf-8", errors="replace")
            agents_lines = len(decoded.splitlines())
    except (subprocess.CalledProcessError, OSError, json.JSONDecodeError, ValueError):
        agents_lines = None

    return {
        "pulls": pulls if isinstance(pulls, list) else [],
        "runs": runs if isinstance(runs, list) else [],
        "scheduled_runs": sched_runs if isinstance(sched_runs, list) else [],
        "issues": issues if isinstance(issues, list) else None,
        "agents_md_lines": agents_lines,
        "errors": errors,
    }


def format_markdown(rows: list[dict[str, Any]]) -> str:
    lines = [
        "| Repository | Merged PRs | Reverts (%) | PR p50 / p95 (m) | Nightly pass | Open nightly issues | `AGENTS.md` lines |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in rows:
        p50 = f"{row['pr_median_min']}" if row["pr_median_min"] is not None else "n/a"
        p95 = f"{row['pr_p95_min']}" if row["pr_p95_min"] is not None else "n/a"
        rev = f"{row['reverts']} ({row['revert_rate_pct']}%)" if row["revert_rate_pct"] is not None else "n/a"
        nightly = f"{row['nightly_pass_pct']}% ({row['nightly_runs']})" if row["nightly_runs"] else "none"
        open_issues = str(row["open_nightly_issues"]) if row["open_nightly_issues"] is not None else "err"
        agents = str(row["agents_md_lines"]) if row["agents_md_lines"] is not None else "none"
        lines.append(
            f"| `{row['repository']}` | {row['merged_prs_sampled']} | {rev} | "
            f"{p50} / {p95} | {nightly} | {open_issues} | {agents} |"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=50, help="Recent closed PRs and workflow runs per repo (max 100).")
    parser.add_argument("--snapshot", type=Path, help="Offline JSON snapshot mapping repo -> raw payload.")
    parser.add_argument("--json", action="store_true", help="Output JSON instead of Markdown.")
    args = parser.parse_args(argv)
    if args.snapshot:
        try:
            snapshot = json.loads(args.snapshot.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"error reading snapshot {args.snapshot}: {exc}", file=sys.stderr)
            return 1
        if not isinstance(snapshot, dict):
            print(f"error: snapshot {args.snapshot} must be a JSON object", file=sys.stderr)
            return 1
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
