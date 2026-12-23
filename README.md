# Collie release engineering

Public construction, source verification and distribution tooling for [Collie](https://github.com/0cwa/collieim-android). Migration implementation is reviewed in pull requests. This repository does not contain signing keys or grant production publication authority.

See the [development cycle](docs/DEVELOPMENT-CYCLE.md) and [selected upstream sources](upstreams/README.md) for current contribution and source review workflows.

The [feature parity report](parity/README.md) compares what the Android and
Desktop apps have and links each feature to its pull requests.

The [dual-release policy](docs/DUAL-RELEASE-POLICY.md) explains Stable candidate
promotion, the separate TrailBlazer Beta product, source activation gates,
CollieSocket compatibility, and the read-only repository protection drift report.

The [testing and verification plan](docs/TESTING-AND-VERIFICATION.md) documents
the cross-repository testing tiers, static guardrails, local verification skills,
and rollout checklist across all public Collie repositories.

Older release tools and migration contracts are available at the
[`retired/release-tools` tag](https://github.com/0cwa/collie-release-engineering/tree/retired/release-tools).

The [distribution guide](distribution/PAGES.md) covers GitHub Pages and the
[F-Droid repository](https://repo.collie.im/). See also the
[native verification guide](docs/NATIVE-VERIFICATION.md),
[security fuzzing plan](docs/SECURITY-FUZZING.md), and
[formal model](docs/formal/README.md). The
[repository policy](.github/repository-policy.json) and
[public hygiene check](tools/ci/check_public_hygiene.py) define additional guardrails.

## Running local checks

From the repository root, run the engineering workflow's Python tests:

```sh
python3 -m unittest discover -s tests -v
```

The workflow fetches the `archive/patch-forest` tag before running these tests.
Release and publishing workflows are separate and may require maintainer signing
keys and live GitHub Pages or F-Droid publishing access.

## Collie projects

- [collieim-android](https://github.com/0cwa/collieim-android) ([collie.im](https://collie.im), [F-Droid](https://repo.collie.im/))
- [Collie-Desktop](https://github.com/0cwa/Collie-Desktop)
- [collie-pack](https://github.com/0cwa/collie-pack)
- [colliesocket](https://github.com/0cwa/colliesocket)
- [collie-whistle](https://github.com/0cwa/collie-whistle)
- [collie-barkup](https://github.com/0cwa/collie-barkup)
- [collie-howl](https://github.com/0cwa/collie-howl)
- [Collieglot](https://github.com/0cwa/Collieglot)
- [SpeechDog](https://github.com/0cwa/SpeechDog)

## Community and contributing

Join the [Matrix room](https://matrix.to/#/#collieim:worldethicaldataforum.org),
ask questions in [Discussions](https://github.com/0cwa/collieim-android/discussions),
or use [issues and pull requests](https://github.com/0cwa/collie-release-engineering/issues)
for this repository. Report security vulnerabilities through
[security advisories](https://github.com/0cwa/collie-release-engineering/security/advisories/new).

This repository contains release tooling and documentation, and has no Weblate
project. Help translate Collie IM Android on [Hosted Weblate](https://hosted.weblate.org/engage/collie-im/).

[![Translation status](https://hosted.weblate.org/widget/collie-im/svg-badge.svg)](https://hosted.weblate.org/engage/collie-im/?utm_source=widget)

Support the project through [Liberapay](https://liberapay.com/Collie/) or
[GitHub Sponsors](https://github.com/sponsors/0cwa).

## License

Licensed under [AGPL-3.0-or-later](LICENSE); see also [NOTICE](NOTICE).
