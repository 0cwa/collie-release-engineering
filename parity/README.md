# Feature parity between the Collie apps

Each app keeps its own list of features, next to the code, in `tooling/layers.toml`
([Android](https://github.com/0cwa/collieim-android/blob/main/tooling/layers.toml),
[Desktop](https://github.com/0cwa/Collie-Desktop/blob/main/tooling/layers.toml)).
The same feature has the same name in both. The report here compares those lists,
so there is no status table to keep up to date.

```sh
python3 tools/parity/report.py                          # what each app has and lacks
python3 tools/parity/report.py --history group-hubs     # the PRs behind one feature
python3 tools/parity/report.py --unfiled                # app PRs that match no feature
```

The report reads `origin/main` in your local checkouts after fetching it. Pass
`--no-fetch` to work offline, and `--checkout android=PATH` for a checkout
somewhere else. It exits 1 when something in `parity.toml` is out of date or a
shared file differs between the apps.

## When a feature shows as missing

Build it, or add it to [`parity.toml`](parity.toml):

- `not_needed`: the other app should not have it. Give the reason.
- `difference`: both apps have it, but a person would notice a difference.
- `areas`: the name covers a general part of one app and has nothing to compare.

Leave undecided features alone so they stay visible in the report.

## Rolling tracking issue

`tools/parity/sync_issue.py` keeps one open GitHub issue in sync with the
report output (run daily by `.github/workflows/parity-issue.yml`). It finds
the issue by a hidden marker (`<!-- collie-parity-report -->`) and skips edits
when only commit SHAs changed. Pass `--dry-run` to preview without touching
GitHub.

`shared_file` lists files that must be identical in both apps, such as the rule
engine's test cases.

## Adding an app

Give the new app (iOS, for example) a `tooling/layers.toml` with the same names,
then add a `[clients.<name>]` table. The first report lists everything it lacks.
