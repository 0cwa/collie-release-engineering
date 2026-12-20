#!/usr/bin/env python3
"""Keep one rolling GitHub issue in sync with the Collie feature parity report.

Reuses tools/parity/report.py directly so there is only one comparison and
rendering implementation. Finds the existing open issue by a hidden HTML marker
and only updates it when the parity content (ignoring commit SHAs) changes.
"""

import argparse
from pathlib import Path
import json
import re
import subprocess
import sys

try:
    from . import report
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import report

MARKER = "<!-- collie-parity-report -->"
DEFAULT_REPO = "0cwa/collie-release-engineering"
DEFAULT_TITLE = "Feature parity gaps"
DEFAULT_LABELS = ["maintenance"]
SHA_LINE = re.compile(r"^- ([a-z0-9_-]+: \S+) `[0-9a-f]+`$", re.MULTILINE)


def build_body(config, clients, result):
    """Render the rolling issue body with the stable tracking marker."""
    intro = (
        "This issue is updated automatically by `tools/parity/sync_issue.py` "
        "from `tools/parity/report.py`. To resolve a missing feature, build it "
        "in the app or record a decision in `parity/parity.toml` (see `parity/README.md`)."
    )
    return f"{MARKER}\n\n{intro}\n\n{report.render(config, clients, result)}\n"


def normalize_for_diff(body):
    """Ignore commit SHAs so unchanged parity reports do not edit the issue."""
    return SHA_LINE.sub(r"- \1 `<sha>`", (body or "").strip())


def run_gh(*args):
    proc = subprocess.run(
        ["gh", *args],
        text=True,
        encoding="utf-8",
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if proc.returncode:
        raise report.ParityError(f"gh {args[0]} failed: {proc.stderr.strip()}")
    return proc.stdout


def find_tracking_issue(repo, gh=run_gh):
    raw = gh(
        "issue", "list",
        "--repo", repo,
        "--state", "open",
        "--limit", "100",
        "--json", "number,title,body,url",
    )
    issues = json.loads(raw or "[]")
    for issue in issues:
        if MARKER in (issue.get("body") or ""):
            return issue
    return None


def sync_issue(repo, title, labels, body, *, dry_run=False, gh=run_gh):
    existing = find_tracking_issue(repo, gh=gh)
    if existing is None:
        if dry_run:
            return {"action": "would_create", "repo": repo, "title": title}
        args = ["issue", "create", "--repo", repo, "--title", title, "--body", body]
        for label in labels:
            args.extend(["--label", label])
        url = gh(*args).strip()
        return {"action": "created", "url": url}

    if normalize_for_diff(existing.get("body")) == normalize_for_diff(body):
        return {
            "action": "unchanged",
            "number": existing["number"],
            "url": existing.get("url", ""),
        }

    if dry_run:
        return {
            "action": "would_update",
            "number": existing["number"],
            "url": existing.get("url", ""),
        }

    gh("issue", "edit", str(existing["number"]), "--repo", repo, "--body", body)
    return {
        "action": "updated",
        "number": existing["number"],
        "url": existing.get("url", ""),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--repo", default=DEFAULT_REPO, help="target GitHub owner/repo")
    parser.add_argument("--title", default=DEFAULT_TITLE, help="issue title when creating")
    parser.add_argument(
        "--label",
        dest="labels",
        action="append",
        help="label to apply when creating (repeatable; defaults to maintenance)",
    )
    parser.add_argument("--dry-run", action="store_true", help="print planned action and body without calling gh write commands")
    parser.add_argument("--no-fetch", action="store_true", help="use origin/main as last fetched")
    parser.add_argument(
        "--checkout",
        action="append",
        default=[],
        type=report.checkout_override,
        metavar="NAME=PATH",
    )
    parser.add_argument("--config", type=Path, default=report.CONFIG)
    args = parser.parse_args(argv)
    labels = args.labels if args.labels is not None else list(DEFAULT_LABELS)

    try:
        config = report.load_config(args.config)
        checkouts = dict(args.checkout)
        if unknown := set(checkouts) - set(config["clients"]):
            raise report.ParityError(f"unknown client {', '.join(sorted(unknown))}")
        clients = {
            name: report.Client(name, entry, checkouts.get(name), fetch=not args.no_fetch)
            for name, entry in config["clients"].items()
        }
        result = report.compare(config, clients)
        body = build_body(config, clients, result)
        outcome = sync_issue(
            args.repo,
            args.title,
            labels,
            body,
            dry_run=args.dry_run,
        )
        print(json.dumps(outcome, sort_keys=True))
        if args.dry_run:
            print()
            print(body, end="")
    except (report.ParityError, OSError, json.JSONDecodeError, ValueError) as error:
        print(f"parity issue sync: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
