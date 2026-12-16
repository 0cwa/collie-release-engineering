---
name: verify-release-eng
description: Run local verification checks for 0cwa/collie-release-engineering (unit tests, native tooling tests, repository policy audit, feature parity report, and public hygiene check).
---

# Verify `collie-release-engineering`

## Prerequisites
- Python 3.12+ (`python3 --version`)
- Authenticated `gh` CLI for live read-only repository policy audits (offline `--snapshot` mode needs no network)

## Fast inner loop
Run targeted unit tests for the module you changed:
```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p 'test_<name>.py' -v
```

## Full local verification (matches `engineering.yml`)
```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tools/native -p 'test_*.py' -v
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tools/codeql -p 'test_*.py' -v
python3 tools/ci/check_public_hygiene.py --base origin/main
```

## Live cross-repo audits (read-only)
```sh
python3 tools/repository_policy.py --fail-on-drift
python3 tools/parity/report.py --no-fetch
python3 tools/contracts/check_drift.py --dev-root ..
python3 tools/ci/scorecard.py --limit 30
```

## Formal verification (TLA+)
```sh
java -XX:+UseParallelGC -cp /path/to/tla2tools.jar tlc2.TLC \
  -workers auto -config docs/formal/ReleaseAndFeedPipeline.cfg docs/formal/ReleaseAndFeedPipeline.tla
```

## Repro-first and incident-to-check discipline
- For any bug fix in tooling or policy checks, add a failing unit test first and confirm it fails before patching.
- Any run that collects 0 tests is a failure, not a pass.
- Update this skill in the same PR whenever test suites, commands, or entry points change.
