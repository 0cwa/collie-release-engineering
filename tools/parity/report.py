#!/usr/bin/env python3
"""Compare the features each Collie app declares in its own tooling/layers.toml.

Read-only apart from fetching origin/main in the app checkouts (skip that with
--no-fetch). parity/parity.toml holds the decisions the catalogs cannot express.
See parity/README.md.
"""

import argparse
import functools
from pathlib import Path
import re
import subprocess
import sys
import tomllib

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "parity/parity.toml"
REVISION = "refs/remotes/origin/main"
TEST = re.compile(r"(?:^|/)(?:test|androidTest)/|/test-|[._]test\.|\.stories\.")
PULL = re.compile(r"Merge pull request #(\d+) from |.*\(#(\d+)\)$")
FIELD, RECORD = "\x1f", "\x1e"


class ParityError(Exception):
    pass


def load_config(path=CONFIG):
    config = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    if config.get("schema") != 1:
        raise ParityError(f"{path}: expected schema 1")
    clients = config.get("clients", {})
    if len(clients) < 2:
        raise ParityError(f"{path}: needs at least two clients")
    seen = set()
    for entry in config.get("not_needed", []):
        if not entry.get("reason"):
            raise ParityError(f"{path}: not_needed needs a reason")
        for feature in entry["features"]:
            if (entry["client"], feature) in seen:
                raise ParityError(f"{path}: {feature} is listed twice for {entry['client']}")
            seen.add((entry["client"], feature))
    named = [entry["client"] for key in ("not_needed", "difference") for entry in config.get(key, [])]
    named += config.get("areas", {})
    named += [key for entry in config.get("shared_file", []) for key in entry if key != "about"]
    for client in named:
        if client not in clients:
            raise ParityError(f"{path}: unknown client {client}")
    return config


@functools.cache
def glob(pattern):
    parts = re.split(r"(\*\*/|\*\*|\*)", pattern)
    regex = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*"}
    return re.compile("".join(regex.get(part, re.escape(part)) for part in parts))


class Client:
    """One app's catalog and history at origin/main."""

    def __init__(self, name, config, checkout=None, fetch=True):
        self.name, self.config = name, config
        self.checkout = Path(checkout or config["checkout"]).expanduser()
        if fetch:
            self.git("fetch", "--quiet", "--no-tags", "origin", f"+refs/heads/main:{REVISION}")
        self.commit = self.git("rev-parse", "--verify", REVISION).strip()
        try:
            layers = self.toml(config["catalog"])["layers"]
        except ParityError:
            raise ParityError(f"{config['repository']} main has no {config['catalog']}") from None
        self.aliases = {name: entry["alias_of"] for name, entry in layers.items() if "alias_of" in entry}
        self.layers = {name: entry for name, entry in layers.items() if name not in self.aliases}
        self.features = {name: entry for name, entry in self.layers.items() if entry["kind"] == "feature"}

    def git(self, *args):
        result = subprocess.run(["git", "-C", str(self.checkout), *args], text=True, encoding="utf-8",
                                errors="replace", stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if result.returncode:
            raise ParityError(f"{self.name}: git {args[0]} failed: {result.stderr.strip()}")
        return result.stdout

    def toml(self, path):
        return tomllib.loads(self.git("show", f"{self.commit}:{path}"))

    def blob(self, path):
        return self.git("rev-parse", "--verify", f"{self.commit}:{path}").strip()

    def paths(self):
        """Map each layer to its path patterns, from the catalog or a separate path map."""
        found = {name: list(entry.get("paths", [])) for name, entry in self.layers.items()}
        if "paths" in self.config:
            for name, entry in self.toml(self.config["paths"])["features"].items():
                found.setdefault(name, []).extend(entry["paths"])
        return found

    def pulls(self):
        """Every landed PR, newest first, with the layers it belongs to.

        A PR belongs to a layer when a commit in it has that `Layer:` trailer, or
        it changes one of the layer's files or adds or removes its marker.
        """
        since = self.config["since"].isoformat()
        main = []
        log = self.git("log", "--first-parent", "-m", "--name-only", f"--since={since}",
                       f"--format={RECORD}%H{FIELD}%P{FIELD}%cs{FIELD}%s{FIELD}%b{FIELD}", self.commit)
        for record in log.split(RECORD)[1:]:
            commit, parents, date, subject, body, files = record.split(FIELD)
            main.append((commit, parents.split(), date, subject, body.strip(), files.split("\n")))
        if not main:
            return []
        base = main[-1][1][:1]
        commits = {}
        history = self.git("log", f"--format=%H{FIELD}%P{FIELD}%(trailers:key=Layer,valueonly,separator=%x20)",
                           self.commit, *(f"^{parent}" for parent in base))
        for line in history.splitlines():
            commit, parents, layers = line.split(FIELD)
            commits[commit] = (parents.split(), layers.split())
        marked = {}
        for name, entry in self.layers.items():
            if marker := entry.get("marker"):
                for commit in self.git("log", "--first-parent", "-m", f"--since={since}", "--format=%H",
                                       f"-S{marker['text']}", self.commit, "--", marker["file"]).split():
                    marked.setdefault(commit, set()).add(name)
        patterns = {name: [glob(p) for p in found] for name, found in self.paths().items()}
        pulls, landed = [], set()
        for commit, parents, date, subject, body, files in reversed(main):
            layers, pending = marked.get(commit, set()), [commit]
            while pending:
                current = pending.pop()
                if current in landed or current not in commits:
                    continue
                landed.add(current)
                above, trailers = commits[current]
                layers.update(self.aliases.get(layer, layer) for layer in trailers)
                pending += above
            match = PULL.match(subject)
            if not match:
                continue
            files = [file for file in files if file]
            layers.update(name for name, found in patterns.items()
                          if any(p.fullmatch(file) for p in found for file in files))
            title = body.splitlines()[0] if body and match[1] else subject
            pulls.append({"number": int(match[1] or match[2]), "date": date, "title": title,
                          "layers": layers & set(self.layers), "files": files})
        return pulls[::-1]


def compare(config, clients):
    """Sort every feature into shared, missing and not needed, and list stale entries."""
    result = {"shared": {}, "missing": {name: {} for name in clients}, "not_needed": [], "problems": []}
    areas = {feature for names in config.get("areas", {}).values() for feature in names}
    for name, names in config.get("areas", {}).items():
        for feature in names:
            if feature not in clients[name].features:
                result["problems"].append(f"areas: {name} has no feature called {feature}")
    excused = {}
    for entry in config.get("not_needed", []):
        for feature in entry["features"]:
            excused[entry["client"], feature] = entry["reason"]
            if feature in clients[entry["client"]].features:
                result["problems"].append(f"not_needed: {entry['client']} now has {feature}")
            elif not any(feature in client.features for client in clients.values()):
                result["problems"].append(f"not_needed: no app has {feature}")
        result["not_needed"].append(entry)
    for entry in config.get("difference", []):
        if entry["feature"] not in clients[entry["client"]].features:
            result["problems"].append(f"difference: {entry['client']} has no feature called {entry['feature']}")
    for entry in config.get("shared_file", []):
        paths = {name: path for name, path in entry.items() if name != "about"}
        try:
            blobs = {clients[name].blob(path) for name, path in paths.items()}
        except ParityError:
            result["problems"].append(f"shared file is gone from an app: {', '.join(paths.values())}")
        else:
            if len(blobs) > 1:
                result["problems"].append(f"shared file differs between apps: {', '.join(paths.values())}")
    for feature in sorted({f for client in clients.values() for f in client.features} - areas):
        having = {name: client.features[feature] for name, client in clients.items() if feature in client.features}
        if len(having) > 1:
            result["shared"][feature] = having
        for name in clients:
            if name not in having and (name, feature) not in excused:
                result["missing"][name][feature] = having
    return result


def edition(entry):
    return "Beta" if entry.get("edition") == "beta" else "Yes"


def render(config, clients, result):
    lines = ["# Collie feature parity", ""]
    lines += [f"- {name}: {client.config['repository']} `{client.commit[:12]}`" for name, client in clients.items()]
    if result["problems"]:
        lines += ["", "## Fix these first", "", *(f"- {problem}" for problem in result["problems"])]
    for name, features in result["missing"].items():
        lines += ["", f"## Missing on {name} ({len(features)})", ""]
        for feature, having in features.items():
            source, entry = next(iter(having.items()))
            lines.append(f"- `{feature}`: {entry['about']} ({source}{', Beta' if edition(entry) == 'Beta' else ''})")
    notes = {}
    for entry in config.get("difference", []):
        notes.setdefault(entry["feature"], []).append(f"{entry['client']}: {entry['note']}")
    lines += ["", f"## On more than one app ({len(result['shared'])})", "",
              f"| Feature | {' | '.join(clients)} | Difference |", f"|---|{'---|' * len(clients)}---|"]
    for feature, having in result["shared"].items():
        cells = [edition(having[name]) if name in having else "No" for name in clients]
        lines.append(f"| `{feature}` | {' | '.join(cells)} | {'; '.join(notes.get(feature, []))} |")
    lines += ["", "## Not needed", ""]
    lines += [f"- {entry['client']}: {entry['reason']} ({', '.join(entry['features'])})" for entry in result["not_needed"]]
    return "\n".join(lines)


def render_pulls(clients, select):
    lines = []
    for name, client in clients.items():
        pulls = [pull for pull in client.pulls() if select(client, pull)]
        lines += [f"## {name} ({len(pulls)} PRs)", ""]
        lines += [f"- {pull['date']} {client.config['repository']}#{pull['number']} {pull['title']}" for pull in pulls]
        lines.append("")
    return "\n".join(lines).rstrip()


def unfiled(client, pull):
    source = tuple(client.config["source"])
    return not pull["layers"] and any(file.startswith(source) and not TEST.search(file) for file in pull["files"])


def checkout_override(text):
    name, separator, path = text.partition("=")
    if not separator or not path:
        raise argparse.ArgumentTypeError("use NAME=PATH")
    return name, path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    view = parser.add_mutually_exclusive_group()
    view.add_argument("--history", metavar="FEATURE", help="list the PRs behind one feature in every app")
    view.add_argument("--unfiled", action="store_true", help="list PRs that change app code but match no layer")
    parser.add_argument("--no-fetch", action="store_true", help="use origin/main as last fetched")
    parser.add_argument("--checkout", action="append", default=[], type=checkout_override, metavar="NAME=PATH")
    parser.add_argument("--config", type=Path, default=CONFIG)
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config)
        checkouts = dict(args.checkout)
        if unknown := set(checkouts) - set(config["clients"]):
            raise ParityError(f"unknown client {', '.join(sorted(unknown))}")
        clients = {name: Client(name, entry, checkouts.get(name), fetch=not args.no_fetch)
                   for name, entry in config["clients"].items()}
        if args.history:
            names = {client.aliases.get(args.history, args.history) for client in clients.values()}
            if not any(names & set(client.layers) for client in clients.values()):
                raise ParityError(f"no app has a layer called {args.history}")
            print(render_pulls(clients, lambda client, pull: names & pull["layers"]))
        elif args.unfiled:
            print(render_pulls(clients, unfiled))
        else:
            result = compare(config, clients)
            print(render(config, clients, result))
            return 1 if result["problems"] else 0
    except (ParityError, OSError, tomllib.TOMLDecodeError) as error:
        print(f"parity report: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
