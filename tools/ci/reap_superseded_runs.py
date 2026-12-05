#!/usr/bin/env python3
"""Cancel superseded Collie PR checks using the local GitHub CLI login.

Dry run by default. Use --apply --watch to keep the reviewed rules active.
Stop a foreground watcher with Ctrl-C. GitHub cancellation ends that attempt;
a maintainer can rerun it if evidence is needed.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import cache
from urllib.parse import quote, urlencode

ACTIVE_STATES = ("queued", "pending", "requested", "waiting", "in_progress")
SHA = re.compile(r"[0-9a-f]{40}")
SEARCH_LIMIT = 1000


@dataclass(frozen=True)
class Policy:
    blobs: frozenset[str]
    jobs: frozenset[str]


# Each blob was reviewed for the pull_request event: its jobs supply checks
# and logs, with no artifact publication, cache saves, or known consumers of
# a run ID. A changed workflow stays protected until its new blob is reviewed.
POLICIES = {
    "0cwa/collieim-android": {
        "source.yml": Policy(
            frozenset({"026934f355439bd2ceb2e4d86cf4640cf14cf7c2",
                       "4bdbbf57db3972f30066631e6545d0c4a5891ddf"}),
            frozenset({"source"}),
        ),
    },
    "0cwa/Collie-Desktop": {
        "collie-quality.yml": Policy(
            frozenset({"6b573fada462645ef9ebeb1a56aa7c1eba716e8f"}),
            frozenset({"Linux quality"}),
        ),
        "collie-focused-chromium.yml": Policy(
            frozenset({"a8a000f795e794ab6b4a313fcee0a6f52e5cb552"}),
            frozenset({"Focused Chromium regressions"}),
        ),
        "collie-translation-linux.yml": Policy(
            frozenset({"08218dc7c81a556eb3b02e0c71a776bab7a0a648"}),
            frozenset({"Linux translation compatibility"}),
        ),
    },
    "0cwa/collie-release-engineering": {
        "engineering.yml": Policy(
            frozenset({"ef895568fba0ee3e9d88ec0f0f57dc56d96f0344"}),
            frozenset({"checks", "Native tooling unit tests"}),
        ),
    },
}


class ApiError(RuntimeError):
    pass


class RateLimit(ApiError):
    def __init__(self, delay: float):
        super().__init__(f"GitHub rate limit; waiting at least {delay:.0f}s")
        self.delay = delay


def log(message: str) -> None:
    print(message, flush=True)


class GitHub:
    requests = 0

    def request(self, path: str, method: str = "GET", **params):
        self.requests += 1
        endpoint = path + ("?" + urlencode(params) if params else "")
        try:
            result = subprocess.run(
                ["gh", "api", "--hostname", "github.com", "--include", "--method", method, endpoint],
                capture_output=True, text=True, timeout=20,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ApiError(f"{method} {path}: {error}") from error
        header, _, body = result.stdout.partition("\n\n")
        lines = header.splitlines()
        status = lines[0].split()[1] if lines and lines[0].startswith("HTTP/") else ""
        headers = dict(line.lower().split(": ", 1) for line in lines[1:] if ": " in line)
        detail = result.stderr.strip()
        if status == "429" or (status == "403" and (
            "rate limit" in (detail + body).lower() or "retry-after" in headers
            or headers.get("x-ratelimit-remaining") == "0"
        )):
            delays = [60.0]
            retry_after = headers.get("retry-after", "")
            if retry_after.isdecimal():
                delays.append(float(retry_after))
            reset = headers.get("x-ratelimit-reset", "")
            if headers.get("x-ratelimit-remaining") == "0" and reset.isdecimal():
                delays.append(float(reset) - time.time() + 1)
            raise RateLimit(max(delays))
        if result.returncode or status != ("202" if method == "POST" else "200"):
            raise ApiError(f"{method} {path}: {detail or status or 'missing HTTP response'}")
        if method == "GET":
            try:
                payload = json.loads(body)
            except ValueError as error:
                raise ApiError(f"{path}: invalid JSON") from error
            if not isinstance(payload, dict):
                raise ApiError(f"{path}: expected an object")
            return payload

    def collection(self, path: str, key: str, *, search: bool = False, **params):
        records = []
        expected = None
        page = 1
        while True:
            data = self.request(path, per_page=100, page=page, **params)
            count, items = data.get("total_count"), data.get(key)
            if type(count) is not int or count < 0 or not isinstance(items, list):
                raise ApiError(f"{path}: incomplete {key} response")
            if search and count >= SEARCH_LIMIT:
                raise ApiError(f"{path}: {params} reached GitHub's {SEARCH_LIMIT}-result search cap")
            if expected is not None and count != expected:
                raise ApiError(f"{path}: result count changed between pages")
            expected = count
            if len(items) != min(100, count - len(records)):
                raise ApiError(f"{path}: incomplete {key} page {page} for {params} "
                               f"({len(items)} rows, {count} reported total)")
            records.extend(items)
            if len(records) == count:
                ids = {item["id"] for item in records}
                if len(ids) != count:
                    raise ApiError(f"{path}: duplicate IDs across pages")
                return records
            page += 1


def commit(value) -> bool:
    return isinstance(value, str) and SHA.fullmatch(value) is not None


def associated_pr(run: dict, repository: str):
    """Use GitHub's run-to-PR association, never a branch-name guess."""
    repo_id = run["repository"]["id"]
    if (
        run["repository"]["full_name"] != repository
        or run["head_repository"]["id"] != repo_id
        or run["event"] != "pull_request"
        or run["referenced_workflows"] != []
        or len(run["pull_requests"]) != 1
    ):
        return None
    pr = run["pull_requests"][0]
    if (
        pr["head"]["repo"]["id"] != repo_id
        or pr["base"]["repo"]["id"] != repo_id
        or pr["head"]["ref"] != run["head_branch"]
        or not commit(run["head_sha"])
    ):
        return None
    return (pr["id"], pr["number"], repo_id, pr["head"]["ref"], pr["base"]["ref"])


def pr_snapshot(pr: dict, identity: tuple):
    pr_id, number, repo_id, head, base = identity
    if (
        (pr["id"], pr["number"]) != (pr_id, number)
        or pr["head"]["repo"]["id"] != repo_id
        or pr["base"]["repo"]["id"] != repo_id
        or pr["head"]["ref"] != head
        or pr["base"]["ref"] != base
        or not commit(pr["head"]["sha"])
        or not commit(pr["base"]["sha"])
    ):
        return None
    if pr["state"] == "open" and pr["merged"] is False:
        return ("open", pr["head"]["sha"], pr["base"]["sha"], pr["created_at"])
    if (
        pr["state"] == "closed" and pr["merged"] is True
        and pr["base"]["repo"]["default_branch"] == base
        and commit(pr["merge_commit_sha"])
    ):
        return ("merged", pr["head"]["sha"], pr["base"]["sha"], pr["created_at"])
    return None


def run_identity(run: dict) -> tuple:
    return tuple(run[field] for field in (
        "id", "workflow_id", "path", "run_attempt", "head_sha", "created_at"
    ))


def successful(run: dict) -> bool:
    return run["status"] == "completed" and run["conclusion"] == "success"


class Scan:
    def __init__(self, api: GitHub):
        self.api = api

    @cache
    def pr(self, repo: str, number: int):
        return self.api.request(f"repos/{repo}/pulls/{number}")

    @cache
    def workflow_blob(self, repo: str, path: str, sha: str):
        data = self.api.request(f"repos/{repo}/contents/{path}", ref=sha)
        if data.get("type") == "file" and data.get("path") == path:
            return data["sha"]
        return None

    @cache
    def replacements(self, repo: str, workflow: int, sha: str):
        return self.api.collection(
            f"repos/{repo}/actions/workflows/{workflow}/runs", "workflow_runs",
            search=True, event="pull_request", status="success", head_sha=sha,
        )


def eligible(scan: Scan, repo: str, old: dict, policy: Policy):
    api = scan.api
    identity = associated_pr(old, repo)
    if identity is None or old["run_attempt"] != 1 or old["status"] not in ACTIVE_STATES:
        return None
    number = identity[1]
    snapshot = pr_snapshot(scan.pr(repo, number), identity)
    if snapshot is None:
        return None
    _, head, base, pr_created = snapshot
    old_sha = old["head_sha"]
    if old_sha == head or not (pr_created <= old["created_at"]):
        return None

    replacements = [
        run for run in scan.replacements(repo, old["workflow_id"], head)
        if run["id"] != old["id"] and successful(run) and run["run_attempt"] == 1
        and run["workflow_id"] == old["workflow_id"] and run["path"] == old["path"]
        and run["head_sha"] == head and run["created_at"] > old["created_at"]
        and associated_pr(run, repo) == identity
    ]
    replacements.sort(key=lambda run: run["created_at"], reverse=True)
    if not replacements or (
        len(replacements) > 1 and replacements[0]["created_at"] == replacements[1]["created_at"]
    ):
        return None
    new = replacements[0]

    # Different reviewed versions can have different check behavior. Require
    # identical workflow content at both source commits and the current base.
    blobs = {scan.workflow_blob(repo, old["path"], sha) for sha in {old_sha, head, base}}
    if len(blobs) != 1 or not blobs <= policy.blobs:
        log(f"preserve {repo} run {old['id']}: workflow versions differ or need review")
        return None

    comparison = api.request(f"repos/{repo}/compare/{old_sha}...{head}", per_page=1)
    if comparison["status"] != "ahead" or comparison["merge_base_commit"]["sha"] != old_sha:
        return None

    root = f"repos/{repo}/actions/runs"
    new_jobs = api.collection(f"{root}/{new['id']}/attempts/1/jobs", "jobs")
    if len(new_jobs) != len(policy.jobs) or {job["name"] for job in new_jobs} != policy.jobs:
        return None
    if any(job["run_id"] != new["id"] or job["run_attempt"] != 1 or not successful(job)
           for job in new_jobs):
        return None

    old_jobs = api.collection(f"{root}/{old['id']}/attempts/1/jobs", "jobs")
    if any(job["run_id"] != old["id"] or job["run_attempt"] != 1
           or job["name"] not in policy.jobs for job in old_jobs):
        return None
    artifacts = api.request(f"{root}/{old['id']}/artifacts", per_page=1)
    if type(artifacts["total_count"]) is not int or artifacts["total_count"] != 0 or artifacts["artifacts"] != []:
        return None

    # Fresh reads at the write boundary. The cancel API has no condition on
    # attempt or PR head, so a change after the reads can still race the POST.
    fresh_pr = api.request(f"repos/{repo}/pulls/{number}")
    fresh_new = api.request(f"{root}/{new['id']}")
    fresh_old = api.request(f"{root}/{old['id']}")
    if (
        pr_snapshot(fresh_pr, identity) != snapshot
        or run_identity(fresh_new) != run_identity(new)
        or run_identity(fresh_old) != run_identity(old)
        or associated_pr(fresh_new, repo) != identity
        or associated_pr(fresh_old, repo) != identity
        or not successful(fresh_new)
        or fresh_old["status"] not in ACTIVE_STATES
    ):
        log(f"preserve {repo} run {old['id']}: PR, candidate or replacement changed")
        return None

    assigned = sum(job["status"] == "in_progress" and bool(job.get("runner_id")) for job in old_jobs)
    queued = sum(job["status"] in ACTIVE_STATES[:-1] for job in old_jobs)
    reason = (
        f"{repo} PR #{number} ({snapshot[0]}) {old['path']} "
        f"run {old['id']} attempt 1 {old_sha[:12]} ({fresh_old['status']}); "
        f"replacement {new['id']} attempt 1 {head[:12]} (success); "
        f"before request: {assigned} runner-assigned, {queued} queued job(s)"
    )
    return f"{root}/{old['id']}", reason


def cancel(api: GitHub, endpoint: str) -> None:
    accepted = False
    try:
        api.request(f"{endpoint}/cancel", method="POST")
        accepted = True
    except RateLimit:
        log(f"cancellation unresolved for {endpoint}; GitHub rate limited the request")
        raise
    except ApiError as error:
        log(f"cancellation request failed or was refused: {error}")

    deadline = time.monotonic() + 30
    while True:
        try:
            run = api.request(endpoint)
            if run["run_attempt"] != 1:
                log(f"cancellation unresolved for {endpoint}; attempt changed")
                return
            if run["status"] == "completed":
                log(f"GitHub terminal outcome for {endpoint}: {run['conclusion']} "
                    f"(cancel request {'accepted' if accepted else 'unconfirmed'})")
                return
        except RateLimit:
            log(f"cancellation unresolved for {endpoint}; terminal read rate limited")
            raise
        except (ApiError, KeyError) as error:
            log(f"cancellation unresolved for {endpoint}; terminal read failed: {error}")
            return
        if not accepted or time.monotonic() >= deadline:
            log(f"cancellation unresolved for {endpoint}; last status {run['status']}")
            return
        time.sleep(2)


def sweep(api: GitHub, args, requested: set) -> None:
    scan = Scan(api)
    requests_before = api.requests
    started = time.monotonic()
    candidates = posts = proposed = errors = 0
    log(f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} "
        f"{'apply' if args.apply else 'dry run'} sweep")
    try:
        for repo in args.repo:
            policies = {f".github/workflows/{name}": p for name, p in POLICIES[repo].items()}
            active = {}
            for state in ACTIVE_STATES:
                try:
                    runs = api.collection(f"repos/{repo}/actions/runs", "workflow_runs",
                                          search=True, event="pull_request", status=state)
                    active.update((run["id"], run) for run in runs)
                except RateLimit:
                    raise
                except (ApiError, KeyError, TypeError, ValueError) as error:
                    log(f"skip {repo} {state} listing: {error}")
                    errors += 1
            for run_id, run in sorted(active.items()):
                try:
                    policy = policies.get(run["path"])
                    if policy is None or (repo, run_id) in requested:
                        continue
                    candidates += 1
                    plan = eligible(scan, repo, run, policy)
                    if plan is None:
                        continue
                    endpoint, reason = plan
                    proposed += 1
                    if not args.apply:
                        log(f"would cancel {reason}")
                        continue
                    log(f"request cancel {reason}")
                    requested.add((repo, run_id))
                    posts += 1
                    cancel(api, endpoint)
                    if posts >= args.max_cancels:
                        return
                    time.sleep(1)
                except RateLimit:
                    raise
                except (ApiError, KeyError, TypeError, ValueError) as error:
                    log(f"skip {repo} run {run_id}: {error}")
                    errors += 1
    finally:
        Scan.pr.cache_clear()
        Scan.workflow_blob.cache_clear()
        Scan.replacements.cache_clear()
        log(f"sweep ended: {candidates} reviewed-workflow runs inspected, {proposed} eligible, "
            f"{posts} cancellation requests, {errors} scan errors, "
            f"{api.requests - requests_before} API requests, {time.monotonic() - started:.1f}s")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", action="append", choices=POLICIES, help="repository (repeatable)")
    parser.add_argument("--apply", action="store_true", help="send normal cancellation requests")
    parser.add_argument("--watch", action="store_true", help="repeat scans")
    parser.add_argument("--interval", type=int, default=300, help="seconds between scans")
    parser.add_argument("--max-cancels", type=int, default=3, help="maximum requests per sweep")
    args = parser.parse_args()
    args.repo = list(dict.fromkeys(args.repo or POLICIES))
    if args.interval < 60 or args.max_cancels < 1:
        parser.error("--interval must be at least 60 and --max-cancels must be positive")

    api = GitHub()
    requested = set()
    backoff = 60
    try:
        while True:
            delay = args.interval
            try:
                sweep(api, args, requested)
                backoff = 60
            except RateLimit as error:
                delay = max(delay, backoff, error.delay)
                log(f"{error}; next sweep in {delay:.0f}s")
                if not args.watch:
                    return 1
                backoff = min(backoff * 2, 3600)
            if not args.watch:
                return 0
            time.sleep(delay)
    except KeyboardInterrupt:
        log("Stopped.")
        return 0


if __name__ == "__main__":
    sys.exit(main())
