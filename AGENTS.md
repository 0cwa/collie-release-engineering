# Collie release engineering agent notes

- `docs/DEVELOPMENT-CYCLE.md` is the workflow. It wins over older docs here. The historical patch composer is archived ([archive/README.md](archive/README.md)); do not use it for app work.
- App code changes go in ordinary PRs to `0cwa/collieim-android`, not as patch layers here.
- Upstream tracking (`upstreams/sources.json` and review ledgers) follows `upstreams/README.md`. Check what is waiting upstream with `python3 tools/upstreams/status.py`.
- Feature parity between the apps follows `parity/README.md`. Compare them with `python3 tools/parity/report.py`; each app's own `tooling/layers.toml` is the source, so do not copy feature status here.
- Checks: `python3 tools/upstreams/validate.py`, `python3 -m unittest discover -s tests -p 'test_*.py' -v`, `python3 -m unittest discover -s distribution -p 'test_*.py' -v`, and `python3 -m unittest discover -s tools/native -p 'test_*.py' -v` (run the suites matching your change). A test run that collected 0 tests failed.
- `main` takes PRs only, with required checks green and signed commits. Agents merge their own PR with `gh pr merge`, without asking first, once it has the evidence in `docs/DEVELOPMENT-CYCLE.md`'s "Merging PRs" section, except where that file says otherwise.
- This repo is public. Name only projects with a public repo, or Collie Pack, and describe anything else generically ("the push provider", "the distributor").
