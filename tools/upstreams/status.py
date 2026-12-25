#!/usr/bin/env python3
"""Report what is waiting upstream across all Collie forks. Read-only.

For each upstream-merge source in upstreams/sources.json this finds the last
upstream commit the downstream app merged (via `Upstream:` or `Signal-Upstream:`
trailers on two-parent merges, or the configured `fork_base` when no merge has
been recorded yet), resolves the candidate upstream ref, counts the commits the
merge would bring, checks merge hygiene, and optionally forecasts conflicts and
risky changes with `git merge-tree --write-tree`.

Selective sources (Johan's fork, Backchannel) only list new tags since the
pinned review snapshot: a person reviews them.

Nothing in any app checkout, this repository, or the registry is modified and
nothing is merged. Upstream objects are fetched into a small cache repository
that borrows the app checkout's objects; use --no-fetch to skip fetching and
use what the cache already holds.
"""

import argparse
import fnmatch
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_APP = Path("~/Dev/collieim-android")
DEFAULT_REVISION = "origin/main"
MERGE_TOOL = "tooling/upstream/merge-upstream.py"
SIGNAL_TAG = re.compile(r"v(\d+(?:\.\d+)*)\Z")
SIGNAL_PRERELEASE_TAG = re.compile(r"v(\d+(?:\.\d+)*)(?:-(alpha|beta|rc)\.(\d+))?\Z")
PRERELEASE_ORDER = {"alpha": 0, "beta": 1, "rc": 2}
ANY_VERSION = re.compile(r"(\d+(?:\.\d+)*)")
MOLLY_RELEASE = re.compile(r"molly-(\d+(?:\.\d+)*)\Z")
CANONICAL_VERSION = re.compile(r'canonicalVersionName\s*=\s*"(\d+(?:\.\d+)*)"')
FULL_SHA = re.compile(r"[0-9a-f]{40}\Z")
TRAILER = re.compile(
    r"(?P<repository>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+) "
    r"(?P<name>[^\s@]+)(?:@(?P<commit>[0-9a-f]{40}))?\Z"
)
FIELD, RECORD = "\x1f", "\x1e"
CONFLICTS = {
    (1, 2, 3): "both modified",
    (1, 2): "deleted by upstream",
    (1, 3): "deleted by Collie",
    (2, 3): "both added",
    (2,): "added by Collie",
    (3,): "added by upstream",
}
AGENT_FILE_PATTERNS = (
    re.compile(r"(?:^|/)(?:AGENTS|CLAUDE|GEMINI)\.md$", re.IGNORECASE),
    re.compile(r"(?:^|/)\.(?:claude|agents|codex|cursor)/", re.IGNORECASE),
    re.compile(r"(?:^|/)\.mcp\.json$", re.IGNORECASE),
    re.compile(r"^\.github/copilot-instructions\.md$", re.IGNORECASE),
    re.compile(r"^\.github/instructions/", re.IGNORECASE),
    re.compile(r"^\.github/workflows/"),
    re.compile(r"^(?:install\.sh|setup\.sh|Makefile)$"),
)
DOC_EXTENSIONS = (".md", ".txt", ".rst", ".adoc")
DEPENDENCY_FILENAMES = frozenset({
    "Cargo.lock",
    "pnpm-lock.yaml",
    "package.json",
})
DEPENDENCY_PATHS = (
    "gradle/libs.versions.toml",
    "gradle/verification-metadata.xml",
)
PATCH_RE = re.compile(r"^third_party/patches/.*\.patch$")
HYGIENE_SCAN_LIMIT = 200


def load_validator():
    spec = importlib.util.spec_from_file_location("upstream_validation", Path(__file__).with_name("validate.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


validator = load_validator()


class StatusError(Exception):
    pass


def git(*args, cwd=None, git_dir=None, check=True, text=True, offline=False):
    command = ["git"] + (["--git-dir", str(git_dir)] if git_dir else []) + [str(a) for a in args]
    env = {**os.environ, "LC_ALL": "C", "GIT_TERMINAL_PROMPT": "0"}
    if offline:
        env["GIT_ALLOW_PROTOCOL"] = ""
    result = subprocess.run(
        command,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=text,
        env=env,
    )
    if check and result.returncode:
        stderr = result.stderr.strip() if text else result.stderr.decode("utf-8", "replace").strip()
        raise StatusError(f"git {' '.join(str(a) for a in args[:2])} failed: {stderr}")
    return result


def version(text, pattern):
    match = pattern.search(text or "")
    return tuple(int(part) for part in match.group(1).split(".")) if match else None


def release_version(text, prereleases=False):
    """Parse a release tag name into a comparable version tuple."""
    if not prereleases:
        return version(text, SIGNAL_TAG)
    match = SIGNAL_PRERELEASE_TAG.fullmatch(text or "")
    if not match:
        return None
    base = tuple(int(part) for part in match.group(1).split("."))
    kind, number = match.group(2), match.group(3)
    if kind is None:
        return (base, len(PRERELEASE_ORDER), 0)
    return (base, PRERELEASE_ORDER[kind], int(number))


def short(commit):
    return commit[:12] if commit else "none"


def checkout_override(value):
    key, sep, path = value.partition("=")
    if not sep or not key or not path:
        raise argparse.ArgumentTypeError("expected KEY=PATH")
    return key, Path(path).expanduser()


def remote_refs(url, pattern):
    """Map each ref matching `pattern` to its commit; annotated tags resolve to their target."""
    refs, peeled = {}, {}
    for line in git("ls-remote", "--", url, pattern).stdout.splitlines():
        commit, _, name = line.partition("\t")
        if name.endswith("^{}"):
            peeled[name[:-3]] = commit
        elif fnmatch.fnmatchcase(name, pattern):
            refs[name] = commit
    return {name: peeled.get(name, commit) for name, commit in refs.items()}


def _parse_trailer_value(raw, key, target_repo):
    """Return dict(repository, name, commit) if `raw` matches `target_repo`, else None."""
    value = raw.strip()
    if not value:
        return None
    match = TRAILER.fullmatch(value)
    if match:
        repo = match.group("repository")
        if validator.repository_identity(repo) == validator.repository_identity(target_repo):
            return {
                "trailer": key,
                "repository": repo,
                "name": match.group("name"),
                "commit": match.group("commit"),
            }
        return None
    if key == "Signal-Upstream" and FULL_SHA.fullmatch(value):
        return {
            "trailer": key,
            "repository": target_repo,
            "name": value[:12],
            "commit": value,
        }
    return None


def merge_history(app, commit, trailers=("Upstream",), require_layer_upgrade=True):
    """Newest-first two-parent merges carrying one of the configured trailers."""
    keys = list(trailers)
    trailer_specs = [f"%(trailers:key={k},valueonly,unfold,separator=%x1d)" for k in keys]
    fmt = f"%H{FIELD}%P{FIELD}%(trailers:key=Layer,valueonly,unfold,separator=%x1d){FIELD}" + FIELD.join(trailer_specs) + RECORD
    log = git(
        "log", "--topo-order", "--merges", "--min-parents=2", "--max-parents=2",
        f"--format={fmt}", commit, cwd=app,
    ).stdout
    merges = []
    for record in log.split(RECORD):
        record = record.strip("\n")
        if not record:
            continue
        fields = record.split(FIELD)
        if len(fields) != 3 + len(keys):
            continue
        merge, parents, layers, *trailer_values = fields
        if require_layer_upgrade and "upgrade" not in layers.split("\x1d"):
            continue
        parent_list = parents.split()
        if len(parent_list) < 2:
            continue
        second_parent = parent_list[1]
        for key, raw_group in zip(keys, trailer_values):
            for value in filter(None, raw_group.split("\x1d")):
                value = value.strip()
                match = TRAILER.fullmatch(value)
                if match:
                    merges.append({
                        "merge": merge,
                        "upstream_commit": second_parent,
                        "trailer": key,
                        **match.groupdict(),
                    })
                elif key == "Signal-Upstream" and FULL_SHA.fullmatch(value):
                    merges.append({
                        "merge": merge,
                        "upstream_commit": second_parent,
                        "trailer": key,
                        "repository": None,
                        "name": value[:12],
                        "commit": value,
                    })
    return merges


def last_merge(merges, repository):
    identity = validator.repository_identity(repository)
    for merge in merges:
        repo = merge["repository"]
        if repo is None and merge.get("trailer") == "Signal-Upstream":
            matches = identity == "signalapp/signal-desktop"
        else:
            matches = repo is not None and validator.repository_identity(repo) == identity
        if matches:
            if merge["commit"] and merge["commit"] != merge["upstream_commit"]:
                raise StatusError(
                    f"merge {short(merge['merge'])} names {merge['name']}@{short(merge['commit'])} "
                    f"but its second parent is {short(merge['upstream_commit'])}"
                )
            return merge
    return None


def single_parent_upstream_trailers(app, commit, repository, trailers=("Upstream",), limit=HYGIENE_SCAN_LIMIT):
    """Detect recent non-merge first-parent commits carrying upstream merge trailers."""
    keys = list(trailers)
    trailer_specs = [f"%(trailers:key={k},valueonly,unfold,separator=%x1d)" for k in keys]
    fmt = f"%H{FIELD}" + FIELD.join(trailer_specs) + RECORD
    log = git(
        "log", "--first-parent", "--no-merges", f"-n{limit}",
        f"--format={fmt}", commit, cwd=app,
    ).stdout
    findings = []
    for record in log.split(RECORD):
        record = record.strip("\n")
        if not record:
            continue
        fields = record.split(FIELD)
        if len(fields) != 1 + len(keys):
            continue
        sha, *trailer_values = fields
        for key, raw_group in zip(keys, trailer_values):
            for value in filter(None, raw_group.split("\x1d")):
                if _parse_trailer_value(value, key, repository):
                    findings.append({"commit": sha, "trailer": key})
                    break
    return findings


def cache_repository(cache, source_id, app):
    """A bare repository borrowing the app's objects, so only new upstream commits are fetched."""
    directory = Path(cache) / f"{source_id}.git"
    if not directory.exists():
        directory.parent.mkdir(parents=True, exist_ok=True)
        git("init", "--bare", "-q", str(directory))
    objects = git("rev-parse", "--path-format=absolute", "--git-path", "objects", cwd=app).stdout.strip()
    alternates = directory / "objects/info/alternates"
    alternates.parent.mkdir(parents=True, exist_ok=True)
    alternates.write_text(objects + "\n", encoding="utf-8")
    return directory


def fetch_ref(directory, url, ref, base, forecast, ref_dest="refs/status/candidate", expected_commit=None):
    if base and git("cat-file", "-e", f"{base}^{{commit}}", git_dir=directory, check=False, offline=True).returncode == 0:
        git("update-ref", "refs/status/base", base, git_dir=directory, offline=True)
    git("config", "remote.upstream.url", url, git_dir=directory, offline=True)
    args = ["fetch", "--no-tags"]
    if forecast:
        prev_filter = git("config", "--get-all", "remote.upstream.partialclonefilter", git_dir=directory, check=False, offline=True)
        prev_promisor = git("config", "--get-all", "remote.upstream.promisor", git_dir=directory, check=False, offline=True)
        had_partial = prev_filter.returncode == 0 or prev_promisor.returncode == 0
        if had_partial:
            git("config", "--unset-all", "remote.upstream.partialclonefilter", git_dir=directory, check=False, offline=True)
            git("config", "--unset-all", "remote.upstream.promisor", git_dir=directory, check=False, offline=True)
        args.append("--no-filter")
        needs_refetch = had_partial
        if not needs_refetch:
            for probe in (r for r in (ref_dest, expected_commit) if r):
                has_commit = git("cat-file", "-e", f"{probe}^{{commit}}", git_dir=directory, check=False, offline=True).returncode == 0
                has_tree = has_commit and git("cat-file", "-e", f"{probe}^{{tree}}", git_dir=directory, check=False, offline=True).returncode == 0
                if has_commit and not has_tree:
                    needs_refetch = True
                    break
        if needs_refetch:
            args.append("--refetch")
    else:
        args.append("--filter=tree:0")
    args.extend(["upstream", f"+{ref}:{ref_dest}"])
    git(*args, git_dir=directory)


def count_waiting(cache, source_id, app, url, ref, base, app_commit, candidate, fetch, forecast=False):
    directory = cache_repository(cache, source_id, app)
    if fetch:
        fetch_ref(directory, url, ref, base, forecast, expected_commit=candidate)
    if git("cat-file", "-e", f"{candidate}^{{commit}}", git_dir=directory, check=False, offline=True).returncode:
        raise StatusError(f"commits for {ref} are not in {directory}; run without --no-fetch")
    count = int(git("rev-list", "--count", candidate, f"^{app_commit}", git_dir=directory, offline=True).stdout)
    log = git("log", "--format=%cs", candidate, f"^{app_commit}", git_dir=directory, offline=True).stdout.split()
    descends = git("merge-base", "--is-ancestor", base, candidate, git_dir=directory, check=False, offline=True).returncode == 0
    candidate_in_base = (
        count == 0
        and not descends
        and git("merge-base", "--is-ancestor", candidate, base, git_dir=directory, check=False, offline=True).returncode == 0
    )
    mb_res = git("merge-base", "--all", app_commit, candidate, git_dir=directory, check=False, offline=True)
    merge_bases = [line.strip() for line in mb_res.stdout.splitlines() if line.strip()] if mb_res.returncode == 0 else []
    if base and base in merge_bases:
        merge_base = base
    elif merge_bases:
        merge_base = merge_bases[0]
    else:
        merge_base = None
    return {
        "waiting": count,
        "oldest_date": log[-1] if log else None,
        "newest_date": log[0] if log else None,
        "last_merged_is_ancestor": descends,
        "app_ahead_of_candidate": candidate_in_base,
        "merge_base": merge_base,
        "ancestry_mismatch": bool(count > 0 and merge_base and merge_base != base),
        "_cache_dir": directory,
    }


def _load_removals_from_commit(directory, app_commit, manifests):
    """Read configured removal manifests strictly from `app_commit` (never working tree)."""
    removed = set()
    loaded = []
    for manifest in manifests or ():
        shown = git("show", f"{app_commit}:{manifest}", git_dir=directory, check=False, offline=True)
        if shown.returncode != 0:
            continue
        try:
            doc = json.loads(shown.stdout)
        except json.JSONDecodeError:
            continue
        if not isinstance(doc, dict):
            continue
        entries = doc.get("removed")
        if entries is None:
            entries = doc.get("removals")
        if not isinstance(entries, list):
            continue
        count = 0
        for entry in entries:
            if isinstance(entry, dict) and isinstance(entry.get("path"), str):
                removed.add(entry["path"])
                count += 1
            elif isinstance(entry, str) and entry:
                removed.add(entry)
                count += 1
        loaded.append({"manifest": manifest, "count": count})
    return removed, loaded


def _parse_diff_raw(directory, merge_base, candidate):
    """Return changed, added/modified/renamed-to, strictly added/renamed-to, and submodule paths."""
    if not merge_base:
        return [], [], [], set()
    res = git("diff", "--raw", "-z", "--find-renames", merge_base, candidate, git_dir=directory, check=False, text=False, offline=True)
    if res.returncode != 0:
        return [], [], [], set()
    tokens = res.stdout.split(b"\0")
    changed = set()
    added_or_modified = set()
    added_only = set()
    submodules = set()
    idx = 0
    while idx < len(tokens):
        header = tokens[idx]
        idx += 1
        if not header or not header.startswith(b":"):
            continue
        parts = header[1:].decode("utf-8", "replace").split()
        if len(parts) < 5:
            continue
        old_mode, new_mode, _old_oid, _new_oid, status_code = parts[:5]
        if idx >= len(tokens):
            break
        first_path = os.fsdecode(tokens[idx])
        idx += 1
        if status_code.startswith(("R", "C")):
            if idx >= len(tokens):
                break
            second_path = os.fsdecode(tokens[idx])
            idx += 1
            changed.add(first_path)
            changed.add(second_path)
            added_or_modified.add(second_path)
            added_only.add(second_path)
            if old_mode == "160000" or new_mode == "160000":
                submodules.add(second_path)
        else:
            changed.add(first_path)
            if not status_code.startswith("D"):
                added_or_modified.add(first_path)
            if status_code.startswith("A"):
                added_only.add(first_path)
            if old_mode == "160000" or new_mode == "160000":
                submodules.add(first_path)
    return sorted(changed), sorted(added_or_modified), sorted(added_only), submodules


def _tree_paths(directory, tree_oid):
    res = git("ls-tree", "-r", "--name-only", "-z", tree_oid, git_dir=directory, check=False, text=False, offline=True)
    if res.returncode != 0:
        return set()
    return {os.fsdecode(item) for item in res.stdout.split(b"\0") if item}


def _parse_merge_tree_conflicts(raw_bytes):
    """Parse `git merge-tree --write-tree -z` stdout into (tree_oid, {path: set(stages)})."""
    tokens = raw_bytes.split(b"\0")
    tree_oid = tokens[0].decode("ascii", "replace") if tokens else ""
    stages = {}
    for token in tokens[1:]:
        if not token:
            break
        info, sep, path_bytes = token.partition(b"\t")
        if not sep:
            continue
        info_parts = info.decode("ascii", "replace").split()
        if len(info_parts) < 3:
            continue
        try:
            stage = int(info_parts[2])
        except ValueError:
            continue
        path = os.fsdecode(path_bytes)
        stages.setdefault(path, set()).add(stage)
    return tree_oid, stages


def _classify_agent_files(paths):
    return sorted(p for p in paths if any(pattern.search(p) for pattern in AGENT_FILE_PATTERNS))


def _classify_risky_changes(changed_paths, submodule_paths):
    risky = {}
    proto = sorted(p for p in changed_paths if p.endswith(".proto"))
    db_migration = sorted(
        p for p in changed_paths
        if "migration" in p.lower() or PurePosixPath(p).name == "schema.sql"
    )
    dependencies = sorted(
        p for p in changed_paths
        if PurePosixPath(p).name in DEPENDENCY_FILENAMES
        or p in DEPENDENCY_PATHS
        or p.endswith(DEPENDENCY_PATHS)
        or "libsignal" in p.lower()
    )
    manifest = sorted(p for p in changed_paths if PurePosixPath(p).name == "AndroidManifest.xml")
    submodule = sorted(submodule_paths)
    patch = sorted(p for p in changed_paths if PATCH_RE.fullmatch(p))
    for key, items in (
        ("proto", proto),
        ("db_migration", db_migration),
        ("dependencies", dependencies),
        ("manifest", manifest),
        ("submodule", submodule),
        ("patch", patch),
    ):
        if items:
            risky[key] = items
    return risky


def _is_doc_file(path):
    if any(pattern.search(path) for pattern in AGENT_FILE_PATTERNS):
        return False
    posix = PurePosixPath(path)
    lower_name = posix.name.lower()
    if lower_name.startswith("readme"):
        return True
    if lower_name.endswith(".md"):
        return True
    if path.startswith("docs/") and lower_name.endswith(DOC_EXTENSIONS):
        return True
    return False


def run_forecast(directory, app_commit, candidate, merge_base, source):
    """Run read-only merge-tree forecast and security/risk classification."""
    removed, loaded_manifests = _load_removals_from_commit(
        directory, app_commit, source.get("removals_manifests", ())
    )
    changed_files, added_or_modified, added_only, submodule_files = _parse_diff_raw(directory, merge_base, candidate)
    agent_files = _classify_agent_files(added_or_modified)
    risky_changes = _classify_risky_changes(changed_files, submodule_files)

    mt = git("merge-tree", "--write-tree", "-z", app_commit, candidate, git_dir=directory, check=False, text=False, offline=True)
    if mt.returncode not in (0, 1):
        stderr = mt.stderr.decode("utf-8", "replace").strip()
        return {
            "error": stderr or f"git merge-tree exited with status {mt.returncode}",
            "unrelated_history": "unrelated" in stderr.lower(),
            "changed_file_count": len(changed_files),
            "agent_instruction_files": agent_files,
            "risky_changes": risky_changes,
            "manifests_loaded": loaded_manifests,
        }

    tree_oid, conflict_stages = _parse_merge_tree_conflicts(mt.stdout)
    auto_dropped = sorted(
        path for path, stages in conflict_stages.items()
        if stages == {1, 3} and path in removed
    )
    manual_conflicts = [
        {"path": path, "kind": CONFLICTS.get(tuple(sorted(stages)), "unmerged")}
        for path, stages in sorted(conflict_stages.items())
        if not (stages == {1, 3} and path in removed)
    ]

    readded = []
    if removed:
        head_paths = _tree_paths(directory, app_commit)
        merged_paths = _tree_paths(directory, tree_oid) if tree_oid else set()
        readded_from_tree = (removed & merged_paths) - head_paths
        readded_from_diff = (removed & set(added_only)) - head_paths
        # Exclude (1, 3) modify/delete conflicts that merge-tree left in the tree
        # but that are auto-dropped against the removal manifest.
        readded = sorted((readded_from_tree | readded_from_diff) - set(auto_dropped))

    doc_only = (
        bool(changed_files)
        and all(_is_doc_file(p) for p in changed_files)
        and not manual_conflicts
        and not readded
        and not agent_files
        and not risky_changes
    )

    return {
        "clean": len(manual_conflicts) == 0 and len(readded) == 0,
        "tree": tree_oid if FULL_SHA.fullmatch(tree_oid) else None,
        "changed_file_count": len(changed_files),
        "auto_dropped_conflicts": auto_dropped,
        "manual_conflicts": manual_conflicts,
        "readded_removed_paths": readded,
        "agent_instruction_files": agent_files,
        "risky_changes": risky_changes,
        "manifests_loaded": loaded_manifests,
        "doc_only": doc_only,
    }


def command_for(source, name, commit):
    template = source.get("merge_command")
    if template:
        return template.replace("<ref>", name).replace("<sha>", commit)
    upstream = source["id"]
    if upstream in ("signal", "molly"):
        return f"python3 {MERGE_TOOL} {upstream} {name} --expected-commit {commit}"
    return None


def _select_candidate(source, merged, url, context):
    upstream = source["id"]
    discovery = source["discovery_ref"]
    extra = {}
    if upstream == "molly":
        branch = context["molly_branch"] or (merged["name"] if merged["source"] == "merge" else None)
        heads = {name[len("refs/heads/"):]: commit for name, commit in remote_refs(url, discovery).items()}
        if not branch:
            raise StatusError("no Molly branch recorded and --molly-branch was not supplied")
        if branch not in heads:
            raise StatusError(f"branch {branch} is not in {source['repository']}")
        name, ref, commit = branch, f"refs/heads/{branch}", heads[branch]
        current = version(branch, MOLLY_RELEASE)
        extra["branch_selection"] = "--molly-branch" if context["molly_branch"] else "the last merge"
        extra["newer_release_branches"] = sorted(
            (other for other in heads if current and (version(other, MOLLY_RELEASE) or ()) > current),
            key=lambda other: version(other, MOLLY_RELEASE),
        )
        return name, ref, commit, extra

    if discovery.startswith("refs/heads/"):
        heads = remote_refs(url, discovery)
        if discovery not in heads:
            raise StatusError(f"branch {discovery} is not in {source['repository']}")
        name = discovery[len("refs/heads/"):]
        return name, discovery, heads[discovery], extra

    tags = {name[len("refs/tags/"):]: commit for name, commit in remote_refs(url, discovery).items()}
    prereleases = bool(source.get("prereleases"))
    pattern = SIGNAL_PRERELEASE_TAG if prereleases else SIGNAL_TAG
    releases = sorted(
        (ver, name)
        for name in tags
        if pattern.fullmatch(name)
        for ver in (release_version(name, prereleases=prereleases),)
        if ver is not None
    )
    if releases:
        name = releases[-1][1]
        ref, commit = f"refs/tags/{name}", tags[name]
        merged_version = release_version(merged["name"], prereleases=prereleases)
        extra["newer_tags_included"] = [
            tag for number, tag in releases
            if merged_version and merged_version < number and tag != name
        ]
        return name, ref, commit, extra

    track_branch = source.get("track_branch")
    if track_branch:
        branch_ref = f"refs/heads/{track_branch}"
        heads = remote_refs(url, branch_ref)
        if branch_ref in heads:
            return track_branch, branch_ref, heads[branch_ref], extra
    raise StatusError("no release tags (v<number>) found upstream")


def _check_track_branch(source, directory, url, app_commit, candidate_commit, fetch, forecast=False):
    track_branch = source.get("track_branch")
    if not track_branch or source["discovery_ref"] == f"refs/heads/{track_branch}":
        return None
    branch_ref = f"refs/heads/{track_branch}"
    heads = remote_refs(url, branch_ref)
    if branch_ref not in heads:
        return None
    tip = heads[branch_ref]
    if fetch:
        fetch_ref(directory, url, branch_ref, None, forecast=forecast, ref_dest="refs/status/track-branch", expected_commit=tip)
    if git("cat-file", "-e", f"{tip}^{{commit}}", git_dir=directory, check=False, offline=True).returncode != 0:
        return {"ref": branch_ref, "commit": tip, "waiting": None, "ahead_of_tag": None}
    waiting = int(git("rev-list", "--count", tip, f"^{app_commit}", git_dir=directory, offline=True).stdout)
    ahead_of_tag = int(git("rev-list", "--count", tip, f"^{candidate_commit}", git_dir=directory, offline=True).stdout)
    log = git("log", "--format=%cs", tip, f"^{app_commit}", git_dir=directory, offline=True).stdout.split()
    return {
        "ref": branch_ref,
        "commit": tip,
        "waiting": waiting,
        "ahead_of_tag": ahead_of_tag,
        "oldest_date": log[-1] if log else None,
        "newest_date": log[0] if log else None,
    }


def _check_blocked_by_signal(molly_result, molly_cache_dir, signal_result):
    if molly_result.get("waiting", 0) == 0:
        return False, None
    if not signal_result or "error" in signal_result:
        return False, None
    signal_merged = signal_result.get("last_merged") or {}
    signal_candidate = signal_result.get("candidate") or {}
    signal_merged_ver = version(signal_merged.get("name", ""), SIGNAL_TAG)
    molly_branch_name = molly_result["candidate"]["name"]
    molly_commit = molly_result["candidate"]["commit"]

    molly_ver = version(molly_branch_name, MOLLY_RELEASE)
    # Also inspect canonicalVersionName inside Molly's app/build.gradle.kts if available.
    gradle_show = git("show", f"{molly_commit}:app/build.gradle.kts", git_dir=molly_cache_dir, check=False, offline=True)
    gradle_ver = version(gradle_show.stdout, CANONICAL_VERSION) if gradle_show.returncode == 0 else None
    effective_molly_ver = gradle_ver or molly_ver

    if signal_merged_ver and effective_molly_ver:
        # Compare shared precision (e.g. molly-8.38 -> (8, 38) vs v8.37.3 -> (8, 37, 3)).
        prefix_len = min(len(signal_merged_ver), len(effective_molly_ver))
        if effective_molly_ver[:prefix_len] > signal_merged_ver[:prefix_len]:
            return True, {
                "reason": "molly_signal_version_newer",
                "molly_signal_version": ".".join(str(x) for x in effective_molly_ver),
                "signal_merged_version": ".".join(str(x) for x in signal_merged_ver),
            }
        if len(effective_molly_ver) > len(signal_merged_ver) and effective_molly_ver > signal_merged_ver:
            return True, {
                "reason": "molly_signal_version_newer",
                "molly_signal_version": ".".join(str(x) for x in effective_molly_ver),
                "signal_merged_version": ".".join(str(x) for x in signal_merged_ver),
            }

    if signal_result.get("waiting", 0) > 0 and signal_candidate.get("commit"):
        sig_cand = signal_candidate["commit"]
        if git("cat-file", "-e", f"{sig_cand}^{{commit}}", git_dir=molly_cache_dir, check=False, offline=True).returncode == 0:
            if git("merge-base", "--is-ancestor", sig_cand, molly_commit, git_dir=molly_cache_dir, check=False, offline=True).returncode == 0:
                return True, {
                    "reason": "molly_contains_unmerged_signal_candidate",
                    "signal_candidate_commit": sig_cand,
                    "signal_candidate_ref": signal_candidate.get("ref"),
                }
    return False, None


def _resolve_app_revision(app, default_branch, explicit_revision=None):
    if explicit_revision is not None:
        return explicit_revision
    candidates = []
    if default_branch:
        candidates.extend([f"origin/{default_branch}", f"refs/heads/{default_branch}"])
    candidates.append("HEAD")
    for candidate in candidates:
        res = git("rev-parse", "--verify", "--end-of-options", f"{candidate}^{{commit}}", cwd=app, check=False)
        if res.returncode == 0:
            return candidate
    raise StatusError(f"cannot resolve revision in {app}")


def merge_source(source, app_ctx, context, prior_sources):
    repository = source["repository"]
    upstream = source["id"]
    result = {
        "id": upstream,
        "repository": repository,
        "route": source["route"],
        "app_key": source.get("app_key", "android"),
        "app_repo": source.get("app_repo", "0cwa/collieim-android"),
    }
    trailers = tuple(source.get("trailers") or ("Upstream",))
    require_layer_upgrade = source.get("require_layer_upgrade", upstream in ("signal", "molly"))
    merges = merge_history(app_ctx["path"], app_ctx["commit"], trailers=trailers, require_layer_upgrade=require_layer_upgrade)
    merged = last_merge(merges, repository)
    if merged is not None:
        merged_info = {
            "name": merged["name"],
            "commit": merged["upstream_commit"],
            "merge": merged["merge"],
            "source": "merge",
        }
    elif source.get("fork_base"):
        merged_info = {
            "name": "fork-base",
            "commit": source["fork_base"],
            "merge": None,
            "source": "fork_base",
        }
    else:
        trailer_label = "/".join(f"{t}:" for t in trailers)
        prefix = "Layer: upgrade merge with an " if require_layer_upgrade else "merge with an "
        raise StatusError(f"no {prefix}{trailer_label} {repository} trailer in {app_ctx['revision']}")

    single_parent = single_parent_upstream_trailers(app_ctx["path"], app_ctx["commit"], repository, trailers=trailers)
    result["single_parent_upstream_trailers"] = single_parent

    url = context["urls"].get(upstream) or f"https://github.com/{repository}.git"
    result["last_merged"] = {
        "name": merged_info["name"],
        "commit": merged_info["commit"],
        "merge": merged_info["merge"],
        "source": merged_info["source"],
    }
    name, ref, commit, extra = _select_candidate(source, merged_info, url, context)
    result.update(extra)
    result["candidate"] = {"name": name, "ref": ref, "commit": commit}

    waiting_info = count_waiting(
        context["cache"], upstream, app_ctx["path"], url, ref,
        merged_info["commit"], app_ctx["commit"], commit,
        context["fetch"], forecast=context["forecast"],
    )
    directory = waiting_info.pop("_cache_dir")
    result.update(waiting_info)
    if merged_info["source"] == "merge":
        result["merge_parent_in_upstream"] = result["last_merged_is_ancestor"]
    else:
        result["merge_parent_in_upstream"] = None

    if source.get("track_branch") and not context["urls"].get("skip_track_branch"):
        branch_head = _check_track_branch(
            source, directory, url, app_ctx["commit"], commit, context["fetch"], forecast=context["forecast"]
        )
        if branch_head is not None:
            result["branch_head"] = branch_head

    if context["forecast"]:
        result["forecast"] = run_forecast(directory, app_ctx["commit"], commit, result["merge_base"], source)

    if result["waiting"] == 0:
        result["relevance"] = "up_to_date"
    elif result.get("forecast", {}).get("doc_only"):
        result["relevance"] = "doc_only"
    else:
        result["relevance"] = "actionable"

    depends_after = source.get("depends_after")
    if depends_after:
        blocked, detail = _check_blocked_by_signal(result, directory, prior_sources.get(depends_after))
        result["blocked_by_signal"] = blocked
        if detail:
            result["blocked_by_signal_detail"] = detail

    result["command"] = command_for(source, name, commit) if result["waiting"] else None
    return result


def selective_source(source, context):
    result = {
        "id": source["id"],
        "repository": source["repository"],
        "route": source["route"],
        "action": "manual review",
    }
    url = context["urls"].get(source["id"]) or f"https://github.com/{source['repository']}.git"
    snapshot = source["snapshot"]
    tags = remote_refs(url, source["discovery_ref"])
    pinned = tags.get(snapshot["ref"])
    result["reviewed"] = {
        "ref": snapshot["ref"],
        "commit": snapshot["commit"],
        "pinned_tag_moved": pinned is not None and pinned != snapshot["commit"],
        "pinned_tag_missing": pinned is None,
    }
    base = version(snapshot["ref"], ANY_VERSION)
    versions = {name: version(name, ANY_VERSION) for name in tags}
    newer = sorted((versions[name], name) for name in tags if versions[name] and base and versions[name] > base)
    result["new_tags"] = [{"ref": name, "commit": tags[name]} for _, name in newer]
    return result


def _build_app_context(path, revision, default_branch=None, check_merge_tool=False):
    path = Path(path).expanduser()
    resolved_rev = _resolve_app_revision(path, default_branch, revision)
    commit = git("rev-parse", "--verify", "--end-of-options", f"{resolved_rev}^{{commit}}", cwd=path).stdout.strip()
    ctx = {"path": str(path), "revision": resolved_rev, "commit": commit}
    if check_merge_tool:
        tool = git("show", f"{commit}:{MERGE_TOOL}", cwd=path, check=False)
        ctx["expected_commit_option"] = tool.returncode == 0 and "--expected-commit" in tool.stdout
    return ctx


def collect(root=ROOT, app=DEFAULT_APP, revision=DEFAULT_REVISION, cache=None, fetch=True, urls=None,
            molly_branch=None, checkouts=None, forecast=False):
    """Return the whole report as plain data; errors are recorded per source."""
    root = Path(root)
    validator.validate(root)
    sources = validator.read_json(root / "upstreams/sources.json")["sources"]
    if cache is None:
        cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "collie-upstream-status"

    # Build lookup of provided app checkouts.
    checkout_map = {}
    multi_mode = bool(checkouts)
    if checkouts:
        for key, path in checkouts.items():
            checkout_map[key.lower()] = Path(path).expanduser()
    else:
        checkout_map["android"] = Path(app).expanduser()

    # Validate keys in --checkout against known app_key / app_repo values.
    known_keys = set()
    for source in sources:
        if source["route"] == "upstream-merge":
            known_keys.add(source.get("app_key", "android").lower())
            if source.get("app_repo"):
                known_keys.add(source["app_repo"].lower())
    if multi_mode:
        unknown = set(checkout_map) - known_keys
        if unknown:
            raise StatusError(f"unknown checkout key(s): {', '.join(sorted(unknown))}")

    app_contexts = {}

    def get_app_ctx(source):
        app_key = source.get("app_key", "android").lower()
        app_repo = (source.get("app_repo") or "").lower()
        path = checkout_map.get(app_key) or checkout_map.get(app_repo)
        if path is None:
            return None
        cache_key = app_key
        if cache_key not in app_contexts:
            explicit_rev = revision if (not multi_mode and app_key == "android") else None
            app_contexts[cache_key] = _build_app_context(
                path,
                explicit_rev,
                default_branch=source.get("default_branch"),
                check_merge_tool=(app_key == "android"),
            )
        return app_contexts[cache_key]

    context = {
        "cache": cache,
        "fetch": fetch,
        "urls": urls or {},
        "molly_branch": molly_branch,
        "forecast": forecast,
    }

    report = {"sources": []}
    prior_sources = {}
    for source in sources:
        try:
            if source["route"] == "upstream-merge":
                app_ctx = get_app_ctx(source)
                if app_ctx is None:
                    continue
                item = merge_source(source, app_ctx, context, prior_sources)
                prior_sources[source["id"]] = item
                report["sources"].append(item)
            elif source["route"] == "selective-feature":
                if not multi_mode or "android" in checkout_map or "0cwa/collieim-android" in checkout_map:
                    report["sources"].append(selective_source(source, context))
        except StatusError as error:
            err_item = {
                "id": source["id"],
                "repository": source["repository"],
                "route": source["route"],
                "error": str(error),
            }
            if source["route"] == "upstream-merge":
                err_item["app_key"] = source.get("app_key", "android")
                err_item["app_repo"] = source.get("app_repo", "0cwa/collieim-android")
            prior_sources[source["id"]] = err_item
            report["sources"].append(err_item)

    if "android" in app_contexts:
        report["app"] = app_contexts["android"]
    report["apps"] = app_contexts
    return report


def render(report):
    lines = []
    if "app" in report:
        app = report["app"]
        lines.append(f"App {app['path']} at {app['revision']} ({short(app['commit'])})")
    elif report.get("apps"):
        for key, app in sorted(report["apps"].items()):
            lines.append(f"App {key} ({app['path']}) at {app['revision']} ({short(app['commit'])})")

    for source in report["sources"]:
        lines += ["", f"{source['id']} ({source['repository']}, {source['route']})"]
        if "error" in source:
            lines.append(f"  error: {source['error']}")
        elif source["route"] == "selective-feature":
            reviewed = source["reviewed"]
            lines.append(f"  last review: {reviewed['ref']} at {short(reviewed['commit'])}")
            if reviewed["pinned_tag_moved"]:
                lines.append("  warning: that tag now points at a different commit; review the change explicitly")
            if reviewed["pinned_tag_missing"]:
                lines.append("  warning: that tag no longer exists upstream")
            if source["new_tags"]:
                lines.append(f"  new tags since the review ({len(source['new_tags'])}), manual review:")
                lines += [f"    {tag['ref']} {short(tag['commit'])}" for tag in source["new_tags"]]
            else:
                lines.append("  no new tags since the review; manual review has nothing to start from")
        else:
            merged, candidate = source["last_merged"], source["candidate"]
            if merged.get("source") == "fork_base":
                lines.append(f"  baseline:    fork_base at {short(merged['commit'])}")
            else:
                lines.append(f"  last merged: {merged['name']} at {short(merged['commit'])} (merge {short(merged['merge'])})")
            lines.append(
                f"  candidate:   {candidate['ref']} at {short(candidate['commit'])}"
                + (f" (branch from {source['branch_selection']})" if "branch_selection" in source else "")
            )
            if source.get("ancestry_mismatch"):
                lines.append(
                    f"  warning: ancestry mismatch — git merge-base is {short(source.get('merge_base'))}, "
                    f"not {short(merged['commit'])}"
                )
            if source.get("single_parent_upstream_trailers"):
                count = len(source["single_parent_upstream_trailers"])
                lines.append(f"  warning: {count} recent single-parent commit(s) carry an upstream merge trailer")
            if source.get("newer_tags_included"):
                lines.append(
                    "  other tags newer than the last merge (the candidate includes them): "
                    + ", ".join(source["newer_tags_included"])
                )
            if "newer_release_branches" in source:
                newer = source["newer_release_branches"]
                lines.append(
                    "  newer Molly release branch: "
                    + (", ".join(newer) + " (choose explicitly, see --molly-branch)" if newer else "none")
                )
            if source.get("app_ahead_of_candidate"):
                lines.append("  note: app baseline is ahead of the candidate ref")
            elif not source["last_merged_is_ancestor"]:
                lines.append(
                    "  warning: the last merged commit is not in the candidate's history "
                    "(the upstream ref was rewritten); inspect before merging"
                )
            if source.get("blocked_by_signal"):
                lines.append("  warning: blocked_by_signal — merge Signal before Molly")
            if source["waiting"]:
                dates = (
                    source["oldest_date"]
                    if source["oldest_date"] == source["newest_date"]
                    else f"{source['oldest_date']} to {source['newest_date']}"
                )
                rel = f" [{source['relevance']}]" if source.get("relevance") else ""
                lines.append(f"  waiting: {source['waiting']} commits not in the app ({dates}){rel}")
                lines.append(f"  range:   {short(merged['commit'])}..{short(candidate['commit'])}")
                if source.get("command"):
                    lines.append(f"  run in the app checkout: {source['command']}")
                    if source.get("app_key") == "android" and "app" in report and not report["app"].get("expected_commit_option", True):
                        lines.append(
                            "  note: --expected-commit is not in this app revision's merge-upstream.py yet "
                            "(app PR #227); drop it until that merges"
                        )
            else:
                lines.append("  waiting: nothing; the app already contains the candidate")
            if "branch_head" in source and source["branch_head"].get("waiting"):
                bh = source["branch_head"]
                lines.append(
                    f"  branch head ({bh['ref']}): {bh['waiting']} commits ahead of app "
                    f"({bh.get('ahead_of_tag')} ahead of tag)"
                )
            fc = source.get("forecast")
            if fc:
                if "error" in fc:
                    lines.append(f"  forecast error: {fc['error']}")
                else:
                    lines.append(
                        f"  forecast: {len(fc['manual_conflicts'])} manual conflict(s), "
                        f"{len(fc['auto_dropped_conflicts'])} auto-dropped, "
                        f"{len(fc['readded_removed_paths'])} re-added removal(s), "
                        f"{len(fc['agent_instruction_files'])} agent/workflow file(s)"
                    )
                    if fc["risky_changes"]:
                        summary = ", ".join(f"{k}={len(v)}" for k, v in sorted(fc["risky_changes"].items()))
                        lines.append(f"  risky clean changes: {summary}")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=ROOT, help="release-engineering checkout")
    parser.add_argument("--app", type=Path, default=DEFAULT_APP, help="app checkout (default: %(default)s)")
    parser.add_argument(
        "--checkout",
        action="append",
        default=[],
        type=checkout_override,
        metavar="KEY=PATH",
        help="downstream app checkout (repeatable; overrides --app)",
    )
    parser.add_argument("--revision", default=DEFAULT_REVISION, help="app revision to read (default: %(default)s)")
    parser.add_argument("--molly-branch", help="Molly branch to report instead of the branch of the last merge")
    parser.add_argument("--cache", type=Path, help="cache repositories (default: ~/.cache/collie-upstream-status)")
    parser.add_argument("--no-fetch", dest="fetch", action="store_false",
                        help="count with the commits already in the cache")
    parser.add_argument("--forecast", action="store_true",
                        help="run read-only git merge-tree conflict and risk forecasts")
    parser.add_argument("--url", action="append", default=[], metavar="ID=URL",
                        help="read this source from another repository or path (for tests)")
    parser.add_argument("--json", action="store_true", help="print the same data as JSON")
    args = parser.parse_args()
    urls = dict(item.split("=", 1) for item in args.url)
    checkouts = dict(args.checkout) if args.checkout else None
    try:
        report = collect(
            args.root,
            args.app,
            args.revision,
            args.cache,
            args.fetch,
            urls,
            args.molly_branch,
            checkouts=checkouts,
            forecast=args.forecast,
        )
    except (validator.RegistryError, StatusError, OSError, ValueError, json.JSONDecodeError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(report, indent=2) if args.json else render(report))
    sys.exit(1 if any("error" in source for source in report["sources"]) else 0)


if __name__ == "__main__":
    main()
