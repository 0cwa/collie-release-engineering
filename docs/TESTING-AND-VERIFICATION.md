# Testing and verification across Collie repositories

Status: implementation plan (audited 2026-12-16).
Scope: all nine public repositories under `0cwa`: `collieim-android`, `Collie-Desktop`, `collie-pack`, `colliesocket`, `collie-howl`, `collie-barkup`, `collie-whistle`, `Collieglot`, and `collie-release-engineering`.

This document turns our working testing-tiers baseline into a complete cross-repository verification architecture and implementation plan. It complements [DEVELOPMENT-CYCLE.md](DEVELOPMENT-CYCLE.md), [DUAL-RELEASE-POLICY.md](DUAL-RELEASE-POLICY.md), and [SECURITY-FUZZING.md](SECURITY-FUZZING.md).

---

## 1. Engineering model

High-throughput agent and human development fails when verification is treated as an afterthought. The design below applies five operating principles, drawn heavily from Lauren Tan (`@poteto`)'s agent-engineering work (*All Code Is Slop (Except Mine)*, *Loops You Can Trust*, `pstack`) and Andy Grove's *High Output Management*, adapted to Collie's soft-fork and multi-repo constraints.

### 1.1 Slop is an environment problem

Coding agents amplify whatever already exists in a repository. If a codebase relies on informal conventions, long prose instructions, skipped checks, or unguarded escape hatches, running more agents just multiplies regressions faster. The job of engineering infrastructure is environment curation: make the easiest path for a contributor or agent also the correct path, and prune bad patterns before they get copied.

### 1.2 The Inverse Pyramid of Trust

When a bug escapes or a reviewer repeats the same correction twice, do not solve it by appending another paragraph to `AGENTS.md`. Push the constraint as far down the pyramid as it can go, where it executes deterministically and cannot be rationalized away under context pressure:

```mermaid
flowchart TD
    L1["1. Architecture and APIs (illegal states unrepresentable)"]
    L2["2. Static analysis, types, custom lints, repo policy (fails fast on every commit)"]
    L3["3. Verification suites (unit, contract, property, fuzz, runtime UI, upgrade, targeted TLA+)"]
    L4["4. Project-local verification skills (executable hands and eyes per repo)"]
    L5["5. Prose rules in AGENTS.md (thin top layer, irreducible judgment only)"]

    L1 --> L2 --> L3 --> L4 --> L5
```

Rule of thumb for every post-incident fix or repeated PR review finding: **ask which layer below prose can catch the entire class of bug automatically**, implement that check in the fix PR (or a linked immediate follow-up), and delete any prose rule it replaces.

### 1.3 Verification is the limiting step ("Loops You Can Trust")

In a multi-agent workflow, generating code is cheap; reproduction and verification are the limiting step.

- **Check at the lowest-value stage:** catch formatting, layer/gating violations, and custom lint rules in under 3 minutes on every commit before spending 15 to 60 minutes on build, emulator, or Electron suites.
- **Repro first, fix second:** every bug fix makes the broken behavior executable and failing before changing production code (red to green). Examples already proven in Collie: `RecentAppsScreenTest` in `collieim-android#490` and `CollieCriteriaJsonPropertyTest` in `collieim-android#494`.
- **Hands and eyes on real surfaces:** compilation and unit tests do not prove a user flow works. UI, desktop, service, and upgrade changes must run the real binary, emulator, or Electron app and produce checkable evidence (screenshots, logs, exit codes, non-zero test counts).
- **Wire an andon cord into every tier:** a broken `main` or nightly check must stop the line cleanly by opening or updating one issue with the exact commit, failing test or seed, and logs. Revert first, then fix forward (never revert a database migration that has already shipped; fix it forward with a new migration).

### 1.4 Deepcoding and codebase gardening

- **Deepcoding over trial-and-error:** front-load specs, pinned contracts, and executable verification commands before editing code. Keep `AGENTS.md` short and progressively disclosed (core rules plus links to subsystem docs like `docs/agents/backups.md` and runnable `verify-*` skills).
- **Garden continuously:** prune dead workarounds, retired prose rules, stale test skips, and avoidable upstream fork hunks (`fork-footprint.yml` already tracks Android's upstream diff).

### 1.5 Hard operating limits

Every decision in this plan respects five real constraints:

1. **GitHub Free concurrency:** 20 concurrent Linux jobs shared across all `0cwa` repositories. Nightly schedules must stagger across UTC hours and skip runs when `main` has not moved in 25 hours.
2. **No paid QA and no multi-day release holds:** PR feedback targets under 15 minutes where feasible (under 30 minutes hard ceiling for Android); releases never wait for a nightly run (missing checks can be triggered on the exact candidate commit).
3. **No self-hosted runners on public repositories:** an untrusted pull request could change a workflow to execute on a self-hosted host. All public CI runs on ephemeral GitHub-hosted runners.
4. **Signing keys stay off CI and reproducible builds stay untouched:** PR speedups may reuse compiled code from `main`, but never unit test execution results (`outputs.doNotCacheIf` / `--rerun`), and `main` / release builds always compile from scratch with exact release flags.
5. **Public-repository confidentiality:** public docs, scripts, and CI logs name only public projects and Collie Pack; anything else is described generically ("the push provider", "the distributor").

---

## 2. Current-state audit across all 9 public repositories

Audited directly against GitHub API rulesets, workflow files, and local repository checkouts on **2026-12-16**.

| Repository | Lang / Default | Active default-branch gate | `PR` + `Signatures` enforced | Auto-merge | Issues | `AGENTS.md` lines | PR check time / scope | Nightly tier | Property / Fuzz / Explore | Local `verify-*` skill |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `collieim-android` | Kotlin / `main` | Ruleset: `Fast lint`, `Layer trailers`, `Tests passed` | Yes / Yes | Yes | Yes | 26 | ~20–23m Gradle after `#488` (`#501` in flight targeting ~10–14m); all 7,527+ app + module tests | `nightly.yml` (02:41 UTC): Beta build, upgrade+passphrase, Stable+Beta UI smoke, 25m `monkey`, 5,000-run property tests + CodeQL + Jazzer fuzz | `Property.kt` (2 suites), Jazzer push fuzz, `monkey.py`, DB kill-point test | No |
| `Collie-Desktop` | TypeScript / `main` | Ruleset: `Linux quality`, `Layer catalog` | No / No | Yes | **No** | **162** | `collie-quality.yml`: generate, types, DB schema check, `oxlint:ci`, node + electron + settings mock (`--fail-zero`) | Upstream status + audit + repro scheduler only; **no nightly test/explore** | None | No |
| `collie-pack` | Rust / `main` | Ruleset: `rust`, `screenshot` | No / No | Yes | Yes | 13 | `desktop.yml`: `fmt`, `clippy` (no `-D warnings`), workspace + headless tests, Chrome pairing UI proof + preview | None | None | No |
| `colliesocket` | Rust / `main` | **Classic branch protection** (5 checks) | No / No | Yes | Yes | 9 | `test.yml`: v1/v2/v3 + pairing conformance, `fmt`, `clippy` (no `-D warnings`), locked tests, fake Signal delivery, release isolation, amd64/arm64 images | `security-fuzzing.yml` (cron), `cron.yml` (image rebuild) | `fuzz/` pilot (committed seeds + bounded discovery) | No |
| `collie-howl` | Rust / `main` | Ruleset: `checks` | No / No | Yes | Yes | 9 | `ci.yml`: `fmt`, `clippy -- -D warnings`, `cargo test`, binary conformance suite, container build | None | None | No |
| `collie-barkup` | Rust / `main` | Ruleset: `checks` | No / No | Yes | Yes | 9 | `ci.yml`: `fmt`, `clippy -- -D warnings`, `cargo test`, `conformance/check.py`, live binary conformance + container smoke | None | None | No |
| `collie-whistle` | Rust / `main` | Ruleset: `test` | No / No | Yes | Yes | 8 | `ci.yml`: `fmt`, `clippy` (no `-D warnings`), release build, `cargo test`, live binary conformance + multi-arch container smoke | None | None | No |
| `Collieglot` | Kotlin / `master` | Ruleset: `Maintenance checks`, `build (arm64-v8a, arm64)` | No / No | Yes | **No** | Unchecked (not cloned locally) | `foundations.yml` (registry + Python unit tests), `build.yml` (Docker APK build) | None | None | No |
| `collie-release-engineering` | Python / `main` | Ruleset: `checks`, `tooling-tests` | Yes / Yes | **No** | Yes | 6 | `engineering.yml`: `unittest` (`tests/` + `tools/native/`) | `feeds.yml` (cron), `codeql.yml` (cron) | None | No |

### Concrete gaps found by this audit

1. **Governance drift across repos:** `tools/repository_policy.py` in `collie-release-engineering` only covers **3 of 9** public repositories (`collieim-android`, `collie-release-engineering`, `colliesocket`). Six repos lack `pull_request` and `required_signatures` ruleset parity; `colliesocket` still uses classic branch protection; `collie-release-engineering` is the only repo with `allow_auto_merge: false`.
2. **Broken andon cord on two repos:** `Collie-Desktop` and `Collieglot` have GitHub Issues disabled (`has_issues: false`), so an automated nightly job cannot open a failure issue there until issues are enabled or routed to `collie-release-engineering`.
3. **Prose sitting at the top of the pyramid instead of in lints:**
   - `Collie-Desktop/AGENTS.md` is **162 lines**. `.oxlint/rules/` has 11 upstream Signal rules and **0 Collie rules**. Rules like "never ship raw `<button>/<input>/<select>/<ul>/<li>` in app UI; use Axo primitives", "`CollieSettingTitle` outside Collie settings", "nothing added to repo root", and "no private repo names" are prose-only.
   - `collieim-android/tooling/fast-lint/` runs in ~3 minutes on every commit, has 8 Signal rules and **0 Collie rules**. While `check_beta_gating.py` enforces `CollieFlags` gating, rules like "never bump `SignalDatabaseMigrations.DATABASE_VERSION` or touch `signalMigrations` outside a verified `Upstream:` merge", "nothing added to repo root", "no private project names", and italicizing Collie settings outside the Collie screen remain prose-only.
4. **Inconsistent Rust lint strictness:** `collie-howl` and `collie-barkup` fail on Clippy warnings (`-- -D warnings`), while `collie-whistle`, `collie-pack`, and `colliesocket` do not.
5. **Zero project-local verification skills (`0 / 9`):** no repository ships a committed `.agents/skills/verify-<repo>/SKILL.md`, so every agent rediscovers JDK/SDK paths, headless Electron bootstrap flags, `FLAG_SECURE` screenshot handling, or live binary conformance invocations from scratch.
6. **Nightly and property/fuzz parity stops at Android + Socket:** `collieim-android`'s nightly `monkey.py` caught a real crash (`#497`) on its first run, and `CollieCriteriaJsonPropertyTest` caught a real parser bug (`#494`) immediately. `Collie-Desktop`, `collie-pack`, `collie-barkup`, `collie-howl`, `collie-whistle`, and `Collieglot` have no nightly test/exploration tier and no property/fuzz suites.
7. **Cross-repo seams are checked manually or one side at a time:** `tools/parity/report.py` already verifies shared files between Android and Desktop, but nothing checks nightly that pinned contracts (`colliesocket` v3, `collie-barkup` v1, `collie-howl`, `collie-whistle`, `Collieglot` AIDL/signer) stay synchronized across producer and consumer repositories.
8. **No targeted formal models on the four highest-consequence state machines:** enrollment/epoch recovery, lock/recents state transitions, Backup V2 / edition-switchover kill points, and the release/promotion/F-Droid pipeline.

---

## 3. Target five-tier verification contract

Every public Collie repository implements the same five tiers, scaled to its runtime and language:

| Tier | Trigger | Purpose | Blocks | Wall-clock target |
| --- | --- | --- | --- | --- |
| **T0: Fast guardrails** | Every push, draft PR, docs-only PR | Formatting, static lints (including Collie custom rules), layer/gating checks, repo-root & confidentiality hygiene | Merging | ≤ 3 min |
| **T1: Ready PR gate** | Ready PR (non-docs) | Full unit tests, contract/conformance suites, deterministic fixed-seed property tests, compile/typecheck, build-input checks | Merging (enforced via non-skipped status check) | ≤ 5 min (Rust/Python), ≤ 15 min (Desktop/Android) |
| **T2: Main verification** | Push to default branch | Clean build from scratch (no PR build-cache reuse), full test suite, reproducible production artifact where applicable, cache publishing for T1 | Releasing that commit | ≤ 45 min (Android), ≤ 20 min (Desktop), ≤ 10 min (others) |
| **T3: Nightly deep verification** | Staggered UTC cron, **only if `main` changed in last 25h** | Fresh-seed high-iteration property tests, bounded fuzzing, real-APK upgrade & passphrase tests, UI smoke suites, seeded UI/monkey exploration, CodeQL, cross-repo drift | Release, if it exposes user data loss, lock-out, or security risk; opens/updates **one** tracking issue | ≤ 60 min per repo |
| **T4: Release verification** | Release candidate / tag | Exact-commit T2 proof, independent reproducible rebuild match, real signed artifact upgrade test (Android), container/image multi-arch smoke | Publishing / promoting that release | ≤ 20 min extra |

### Non-negotiable invariants across all tiers

- **Never require a skippable GitHub Actions job directly.** GitHub treats a skipped required check as passed. Any repo with draft or path-filtered skips must gate on an always-running aggregator status (like `collieim-android`'s `tests-passed.yml` -> `Tests passed`).
- **A test run that collected 0 tests is a failure.** Require `--fail-zero` in Mocha/Vitest, explicit non-zero test-count assertions in Gradle/Cargo/Python verification scripts, and refuse empty XML/JSON reports.
- **Never cache test execution results.** Build artifacts compiled by `main` may warm PR compilation (`collieim-android`'s `app-tests-compiled-*`), never test pass/fail results.
- **One issue per failing nightly or `main` run.** Follow `collieim-android/.github/workflows/nightly.yml`'s `report` job pattern: comment on the existing open failure issue if already open, create one if not, and close it automatically with the recovery commit when green again.
- **Explicit flake policy:** a suspected infrastructure flake gets at most one retry and is logged. A flaky UI test may be quarantined to T3 nightly with a linked issue; a flaky safety test (keys, lock, backup, database, push, migrations, auth) is never moved or skipped and must be fixed immediately.

### Staggered nightly schedule (staying within 20 concurrent Linux jobs)

Every nightly workflow skips cleanly when `main` had no new passing commit in the last 25 hours, and crons are spaced across UTC hours so repos never stampede GitHub Free's 20-job cap:

| UTC Window | Repository | Nightly jobs (max concurrent) |
| --- | --- | --- |
| `01:15` | `collie-release-engineering` | Cross-repo policy drift, contract pin drift, `parity/report.py`, CodeQL (2–3 jobs) |
| `02:00` | `colliesocket` | Bounded `cargo-fuzz` + fresh-seed `proptest` (2 jobs) |
| `02:41` | `collieim-android` | Existing `nightly.yml` (7 jobs peak: 4 API 35 emulators + properties + Beta) + Jazzer fuzz (1 job) |
| `04:15` | `Collie-Desktop` | Fresh-seed `fast-check` properties + seeded Electron UI explorer across Light/Dark/Pure Black & `390×844` (2–3 jobs) |
| `05:15` | `collie-pack`, `collie-barkup`, `collie-howl`, `collie-whistle` | Staggered 10 min apart: fresh-seed `proptest` + bounded `cargo-fuzz` + container smoke (4–6 jobs) |
| `06:15` | `Collieglot` | Clean ABI build + IPC/manifest property checks (2 jobs) |

---

## 4. Six-phase implementation plan

Phases are ordered by leverage (highest defect-prevention per hour first) so each phase makes the next phase safer and faster.

### Phase 1: Repository policy and baseline gate parity

**Goal:** Eliminate silent merge bypasses, inconsistent Rust lints, and blind spots in cross-repo governance.

1. **Expand `collie-release-engineering` policy auditing from 3 to all 9 public repos:**
   - Update `tools/repository_policy.py` and `.github/repository-policy.json` to model all 9 public repositories (`collieim-android`, `Collie-Desktop`, `collie-pack`, `colliesocket`, `collie-howl`, `collie-barkup`, `collie-whistle`, `Collieglot`, `collie-release-engineering`).
   - Audit default branch, active rulesets (deletion, non-fast-forward, `pull_request`, `required_signatures`, `required_status_checks`), `allow_auto_merge`, and `has_issues` (or explicit central issue routing).
   - Add a scheduled run in `collie-release-engineering` that files/updates one drift issue if any repo's ruleset drifts from `.github/repository-policy.json`.
2. **Close ruleset and repo setting gaps:**
   - Enable `allow_auto_merge=true` on `0cwa/collie-release-engineering`.
   - Decide and apply a single rule for `Collie-Desktop` and `Collieglot` issue reporting: either enable Issues (`has_issues: true`) or route their nightly failure alerts to `0cwa/collie-release-engineering` with repo labels (`nightly/desktop`, `nightly/collieglot`).
   - Bring `Collie-Desktop`, `collie-pack`, `collie-howl`, `collie-barkup`, `collie-whistle`, and `Collieglot` up to `pull_request` + `required_signatures` parity, and migrate `colliesocket` from classic branch protection to an equivalent active ruleset.
3. **Standardize Rust lint strictness and zero-test guards:**
   - Add `-- -D warnings` to `cargo clippy` in `collie-whistle`, `collie-pack`, and `colliesocket` (matching `collie-howl` and `collie-barkup`).
   - Verify every test runner in every repo fails on 0 collected tests (Python `unittest`, Rust `cargo test` + conformance scripts, Android Gradle shard aggregator, Desktop Mocha/Vitest `--fail-zero`).

**Done means:** `python3 tools/repository_policy.py` reports `OK` across all 9 public repos; all 5 Rust repos enforce `clippy -- -D warnings`; a synthetic 0-test invocation fails CI in each language stack.

---

### Phase 2: Push prose down the Inverse Pyramid (custom lints and thin `AGENTS.md`)

**Goal:** Convert recurring prose rules in `AGENTS.md` into deterministic static checks that fail in under 3 minutes, then prune the redundant prose.

1. **`Collie-Desktop` custom `.oxlint/rules/` + `AGENTS.md` diet:**
   - Add Collie-owned rules to `.oxlint/rules/` (with colocated `*.test.mjs` fixtures, matching existing upstream rules):
     - `collieNoRawHtmlControls.mjs`: forbid bare `<button>`, `<input>`, `<select>`, `<ul>`, `<li>` in Collie-owned UI components (require Axo primitives).
     - `collieSettingTitleOutsideSection.mjs`: flag Collie-added settings rows outside the Collie settings screen that omit `CollieSettingTitle`.
     - `collieNoMainRendererLeak.mjs`: enforce strict preload/main/renderer import boundaries in `app/collie/` and Collie `ts/` modules.
   - Add a fast check in `tooling/ci/check_layers.py` (or a sibling script in `Layer catalog`) rejecting untracked/new files added to the repository root and enforcing public-repo confidentiality terms.
   - Trim `Collie-Desktop/AGENTS.md` from **162 lines to ≤ 50 lines** by deleting rules now enforced mechanically and moving long tracing/reference tables into `docs/agents/` and the local `verify-desktop` skill.
2. **`collieim-android` custom `tooling/fast-lint/` rules:**
   - Add Collie rules to `tooling/fast-lint/src/main/kotlin/org/signal/fastlint/rules/` (plus unit tests in `tooling/fast-lint/src/test/`):
     - `CollieSignalMigrationGuardRule`: fail if `SignalDatabaseMigrations.DATABASE_VERSION` or `signalMigrations` changes on a PR without a verified `Upstream:` merge (`Layer: upgrade`), enforced alongside `collie_check_layer_trailers.py`.
     - `CollieSettingTitleRule`: flag Collie-added settings rows outside Collie settings screens that do not wrap their title in `asCollieSettingTitle()` or `DSLSettingsText.ItalicModifier`.
   - Add repo-root hygiene (no new top-level files without allowlist) and public-repo confidentiality grep to `tooling/ci/preflight.py` and the `Layer trailers` / `Fast lint` job.
   - Keep `collieim-android/AGENTS.md` under 30 lines and remove any rule that becomes fully enforced by lint.
3. **Shared public-repo hygiene check across all 9 repos:**
   - Maintain a small, zero-dependency Python checker in `collie-release-engineering/tools/ci/` (reusable workflow or synced script) checking: no forbidden private identifiers in public trees, no committed test transcripts/screenshots outside allowed doc/Fastlane paths, and no accidental root-directory clutter.
   - Clean up stale notes in `collie-pack/AGENTS.md` and `colliesocket/AGENTS.md` (which still refer to `collie-pack` as private or name non-public components).

**Done means:** `Collie-Desktop/AGENTS.md` is ≤ 50 lines; custom `.oxlint` and `fast-lint` rules have failing + passing unit tests and block intentional rule violations on test PRs in ≤ 3 minutes; all 9 public repos pass the public-repo hygiene check.

---

### Phase 3: Project-local verification skills ("hands and eyes" in every repo)

**Goal:** Give every coding agent and contributor a single, maintained, repo-local verification recipe that boots the real software, exercises real flows, and proves results before asking for review.

1. **Standard skill layout:** add `.agents/skills/verify-<repo>/SKILL.md` in each of the 9 public repositories (short, copy-paste-free of boilerplate, pointing to exact runnable commands and scripts).
2. **Required sections in every `verify-<repo>/SKILL.md`:**
   - **Prerequisites & environment** (exact toolchain versions, e.g., JDK 21 + `ANDROID_HOME` for Android, `.nvmrc` + `xvfb-run` for Desktop, pinned Rust `1.90.0` for `colliesocket`).
   - **Fast inner loop** (single-file / single-class test command taking seconds).
   - **Real-surface proof** (how to boot the real app or binary, drive the changed user flow, capture screenshots or wire transcripts, and assert non-zero test collection).
   - **Repro-first rule** (make the bug fail before editing production code; record the before/after command and result).
   - **Incident-to-check rule** (before closing a bug fix, check whether a lint rule, property test, contract fixture, or regression test prevents the entire class).
   - **Cleanup** (disposable profiles, emulators, containers, temp dirs).
3. **Per-repo verification skills to commit:**
   - `collieim-android` (`verify-android`): Gradle wrapper with JDK 21, focused unit test invocation, `tooling/ci/preflight.py`, API 35 emulator flow + `run_ui_smoke.py` + `FLAG_SECURE` screenshot handling, `tooling/upgrade-test/run.py`, `tooling/explore/monkey.py`.
   - `Collie-Desktop` (`verify-desktop`): `pnpm run generate`, `check:types`, `oxlint`, `test-mock:focused` with Light/Dark/Pure Black and `390×844` mobile-width screenshot capture, `check-test-results.node.mjs`.
   - `collie-pack` (`verify-pack`): `cargo test --workspace`, headless CLI test (`--no-default-features --features headless`), `desktop/test/pairing-ui-proof.mjs` in headless Chrome, desktop preview screenshot check.
   - `colliesocket` (`verify-colliesocket`): pinned Rust 1.90.0, v1/v2/v3 + pairing conformance scripts, `tests/server_cli.py`, `--features test-signal` fake Signal delivery, `--release --all-features` isolation build, local container smoke.
   - `collie-howl`, `collie-barkup`, `collie-whistle` (`verify-howl`, `verify-barkup`, `verify-whistle`): `fmt`, `clippy -- -D warnings`, `cargo test`, live binary `conformance/run.sh`, container build + HTTP smoke check.
   - `Collieglot` (`verify-collieglot`): `tooling/ci/check.py`, `unittest`, Docker ABI release build, Android Beta IPC dev-pin verification.
   - `collie-release-engineering` (`verify-release-eng`): `unittest` across `tests/` and `tools/native/`, `tools/repository_policy.py`, `tools/parity/report.py`, `feeds-dry-run.yml` validation.
4. **Maintenance invariant:** when a PR changes build flags, test commands, or launch paths, it updates `.agents/skills/verify-<repo>/SKILL.md` in the same PR.

**Done means:** all 9 public repos have a committed `.agents/skills/verify-<repo>/SKILL.md`, and every command inside each skill has been executed cleanly from a fresh worktree.

---

### Phase 4: Nightly parity, property testing, fuzzing, and seeded UI exploration

**Goal:** Extend the bug-finding power already proven on `collieim-android` (`#494` caught by property tests, `#497` caught by `monkey.py`) across every Collie repository without slowing down PRs.

1. **Android PR speed and property expansion (`collieim-android`):**
   - Complete the dedicated CI speed optimization track (building on `#488` and in-flight `#501` targeting ~10–14 min PR unit tests) without sacrificing coverage or caching test results.
   - Expand `Property.kt` suites (300 fixed cases on PR, 5,000 fresh-seed cases nightly with reproducible `COLLIE_PROPERTY_SEED`) to high-risk Collie logic:
     - Backup V2 archive manifest & restore framing (`CollieSchemaMetaArchiveImportTest` domain)
     - Passphrase / biometric auto-lock / recents-hiding policy combinations
     - Group admission & contact filter predicates
     - `Collieglot` IPC chunking & error-recovery boundaries
2. **Desktop nightly, property tests, and seeded UI exploration (`Collie-Desktop`):**
   - Add `fast-check` property tests (fixed seed on PR, high-iteration fresh seed nightly) covering:
     - Smart-tab criteria parsing and evaluation (cross-checked against Android's shared criteria parity fixtures)
     - SQL migration idempotency & schema invariants
     - Theme & Pure Black contrast/token invariants (verifying base chrome `#000000` and legible foreground/divider contrast ratios across all 7 palettes)
   - Add `.github/workflows/nightly.yml` (runs at `04:15 UTC` only if `main` changed in 25h):
     - Fresh-seed `fast-check` property suite
     - Seeded Electron/Playwright UI explorer navigating conversations, settings, dialogs, and themes at desktop width and `390×844` mobile width, asserting: zero uncaught exceptions/rejections, zero horizontal overflow (`scrollWidth <= clientWidth`), zero clipped interactive controls, and clean Pure Black backgrounds
     - Single-issue failure reporter (matching Android's `nightly.yml` `report` job)
3. **Rust services property testing and bounded fuzzing (`colliesocket`, `collie-barkup`, `collie-howl`, `collie-whistle`, `collie-pack`):**
   - Add `proptest` suites (committed deterministic seeds in `cargo test` on PR; `PROPTEST_CASES=5000` with fresh nightly seeds in `nightly.yml`):
     - `colliesocket`: enrollment state machine, epoch/sequence ordering, replay rejection, `post_allowed` URL/IP/redirect SSRF invariants
     - `collie-barkup`: archive chunk/manifest framing, byte-exact round-trip, overwrite protection, auth/header redaction (no secret leakage in logs/errors)
     - `collie-howl` & `collie-whistle`: request validation, polling/delivery state transitions, auth boundary rejection
     - `collie-pack`: sidecar lifecycle orchestration, pairing QR/URI round-trip, headless API auth & revocation state machine
   - Extend bounded `cargo-fuzz` targets (modeled on `colliesocket/fuzz/`) to `collie-barkup`, `collie-howl`, `collie-whistle`, and `collie-pack` wire/config/manifest parsers; promote every crash input byte-for-byte into committed regression seeds replayed on PRs.
   - Add lightweight staggered `nightly.yml` workflows with single-issue failure reporting.
4. **Offline translation and release tooling (`Collieglot`, `collie-release-engineering`):**
   - `Collieglot`: add property tests for IPC request/response framing and language-pack manifest integrity, plus a nightly workflow verifying clean ABI builds when `master` moved.
   - `collie-release-engineering`: add Hypothesis (or seeded stdlib) property tests for `tools/repository_policy.py` wildcard/coverage matching, `distribution/migration_receipts.py`, and `tools/parity/report.py` edge cases.

**Done means:** every repo with runtime code has both deterministic PR property tests and a staggered nightly workflow with fresh seeds + single-issue reporting, and peak nightly concurrency across all 9 repos stays below 12 of the 20 GitHub Free Linux slots.

---

### Phase 5: Cross-repo contract verification and targeted formal methods

**Goal:** Catch cross-repo drift automatically and model-check the four state machines where concurrency or ordering bugs cause data loss, lock-out, or broken releases.

1. **Automated cross-repo contract drift check (in `collie-release-engineering`):**
   - Extend `tools/parity/report.py` (or add `tools/contracts/check.py`) to run nightly in `collie-release-engineering` against `origin/main` of all public repos, verifying:
     - `colliesocket` v3 contract pin in `collieim-android` (`app/src/test/resources/colliesocket-contract-v3/`) and `collie-pack` matches a valid, unmutated commit in `0cwa/colliesocket`
     - `collie-barkup` backup/v1, `collie-howl`, and `collie-whistle` conformance schemas match client expectations in `collieim-android` and `collie-pack`
     - `Collieglot` AIDL and pinned release signer/APK metadata match `collieim-android`'s `check_translation_aidl.py` and `collie-app.gradle.kts`
     - Android ↔ Desktop `shared_file` fixtures (rule engine / criteria parity) and `layers.toml` parity have zero silent divergence
   - Open/update one issue in `collie-release-engineering` when any contract pin drifts or breaks.
2. **Four surgical TLA+ models (no formal verification theater):**
   Keep each spec small (~100–250 lines), checked by TLC in CI (under 2 minutes) whenever its subsystem files change, and render its state machine and any counterexample trace as a Mermaid `stateDiagram-v2`:

   | Target subsystem | Owner repo | Core invariants checked by TLC |
   | --- | --- | --- |
   | **Encrypted push v3 enrollment, epoch & recovery** | `colliesocket` | Account isolation precedes receipt/epoch checks; server never lowers epoch; conflicting replay never mutates state; phone recovery only promotes with exact identity + newer sequence |
   | **Passphrase + biometric lock + recents visibility** | `collieim-android` | Locked app never exposes message/UI state or recents preview; grace-period timeout cannot unlock across process death or notification tap; Screen Security and lock flags compose without silent leaks |
   | **Backup V2 kill-point & Stable ↔ TrailBlazer Beta switchover** | `collieim-android` | Crash/kill at any backup or restore step leaves no half-migrated DB; switchover handoff never ACKs and drops messages from the server queue after snapshot start |
   | **Release, promotion & F-Droid feed publication** | `collie-release-engineering` | No candidate promotes without exact-commit T2 proof + matching rebuild; `feeds.yml` never drops Stable, TrailBlazer Beta, or active native inputs when updating one edition |

   Example statechart shape for the release pipeline invariant:

   ```mermaid
   stateDiagram-v2
       [*] --> MainGreen: T2 clean build + tests pass
       MainGreen --> ReleasePrep: stamp exact commit
       ReleasePrep --> CandidateBuilt: reproducible APK + SHA256
       CandidateBuilt --> SignedPrerelease: local APK sign + tag sign
       SignedPrerelease --> ReproMatched: independent rebuild SHA256 matches
       SignedPrerelease --> UpgradeVerified: real signed APK upgrade test passes
       ReproMatched --> Promoted: both gates satisfied
       UpgradeVerified --> Promoted: both gates satisfied
       Promoted --> FeedPublished: preserves Stable, Beta, and native inputs
   ```

**Done means:** cross-repo contract drift runs nightly and passes on current `main`; all 4 TLA+ specs pass TLC in CI on PRs touching their subsystems, with documented Mermaid statecharts and zero unverified claims.

---

### Phase 6: Feedback telemetry, andon discipline, and continuous gardening

**Goal:** Measure whether verification is actually preventing regressions and shrinking review toil, using Andy Grove's indicator discipline.

1. **Automated engineering scorecard (`collie-release-engineering/tools/ci/scorecard.py`):**
   Read-only GitHub API report run monthly (or per release) across all 9 public repos tracking five numbers:
   - **Revert rate:** reverts / merged PRs (target: < 1%).
   - **Escaped bugs per release:** user-reported regressions in Stable/Beta, each tagged with the pyramid layer that missed it and the PR that closed the gap.
   - **PR median & p95 time-to-green** per repo (detecting CI regressions early before contributors start bypassing checks).
   - **Nightly pass rate and flake rate** per workflow (preventing silent alert fatigue).
   - **Prose-to-check ratio:** `AGENTS.md` line count per repo and count of custom lint / property / contract rules added from real bugs.
2. **Closing the loop on every escaped bug:**
   Add a one-line prompt in PR templates for bug-fix PRs: *"Which check prevents this class of bug from recurring? (unit / lint / property / contract / device test / N/A with reason)."*

**Done means:** `scorecard.py` generates a reproducible markdown summary from live GitHub API data for all 9 repos with zero manual data entry.

---

## 5. Repository-by-repository action checklist

| Repo | Phase 1 (Policy & gates) | Phase 2 (Lints & thin `AGENTS.md`) | Phase 3 (`verify-*` skill) | Phase 4 (Nightly / Property / Fuzz) | Phase 5 (Contracts / TLA+) |
| --- | --- | --- | --- | --- | --- |
| `collieim-android` | Verify 0-test guard in shard aggregator | Add Collie `fast-lint` rules (migration guard, italic title, root/confidentiality) | Commit `.agents/skills/verify-android/SKILL.md` | Finish CI speed PR (`#501`+); add Backup V2, lock & admission `Property.kt` suites | TLA+: lock/recents + Backup V2/switchover |
| `Collie-Desktop` | Add `PR`+`signatures` ruleset; enable issues or central alert routing | Add Collie `.oxlint` rules (Axo-only, `CollieSettingTitle`, boundaries); shrink `AGENTS.md` 162 -> ≤50 lines | Commit `.agents/skills/verify-desktop/SKILL.md` | Add `nightly.yml`: `fast-check` properties + seeded Electron UI explorer (`390×844` + themes) | Verify criteria & `shared_file` parity nightly |
| `collie-pack` | Add `PR`+`signatures` ruleset; add `clippy -- -D warnings` | Clean stale private-repo note in `AGENTS.md`; add hygiene check | Commit `.agents/skills/verify-pack/SKILL.md` | Add `proptest` + bounded parser fuzz + staggered `nightly.yml` | Verify sidecar contract pins (`colliesocket`, `barkup`, `howl`, `whistle`) |
| `colliesocket` | Migrate classic protection -> ruleset with `PR`+`signatures`; add `clippy -- -D warnings` | Clean stale `collie-pack` privacy note in `AGENTS.md` | Commit `.agents/skills/verify-colliesocket/SKILL.md` | Add `proptest` for epoch/replay/SSRF alongside existing `fuzz/` nightly | TLA+: v3 enrollment/epoch/replay/recovery protocol |
| `collie-howl` | Add `PR`+`signatures` ruleset | Add repo-root & confidentiality hygiene check | Commit `.agents/skills/verify-howl/SKILL.md` | Add `proptest` + bounded fuzz + staggered `nightly.yml` | Contract drift check in `collie-release-engineering` |
| `collie-barkup` | Add `PR`+`signatures` ruleset | Add repo-root & confidentiality hygiene check | Commit `.agents/skills/verify-barkup/SKILL.md` | Add `proptest` (byte-exact round-trip, redaction) + bounded fuzz + `nightly.yml` | Contract drift check in `collie-release-engineering` |
| `collie-whistle` | Add `PR`+`signatures` ruleset; add `clippy -- -D warnings` | Add repo-root & confidentiality hygiene check | Commit `.agents/skills/verify-whistle/SKILL.md` | Add `proptest` + bounded fuzz + staggered `nightly.yml` | Contract drift check in `collie-release-engineering` |
| `Collieglot` | Add `PR`+`signatures` ruleset; enable issues or central alert routing | Add repo-root & confidentiality hygiene check + concise `AGENTS.md` | Commit `.agents/skills/verify-collieglot/SKILL.md` | Add IPC/manifest property tests + `nightly.yml` | Verify AIDL & signer pin against `collieim-android` |
| `collie-release-engineering` | Expand `repository_policy.py` to 9 repos; enable `allow_auto_merge` | Host shared public-repo hygiene checker | Commit `.agents/skills/verify-release-eng/SKILL.md` | Property tests for policy/receipts/parity; add `scorecard.py` | Nightly cross-repo contract drift + TLA+ release/feed model |

---

## 6. Explicit non-goals

- **No nightly signed APKs or binaries:** TrailBlazer Beta already serves early adopters. Automatic nightly signing weakens key isolation and risks irreversible database upgrades for users.
- **No self-hosted CI runners on public repos:** GitHub-hosted runners and staggered schedules are sufficient under the 20-job cap without exposing host credentials to untrusted PRs.
- **No cached unit test outcomes:** speed comes from better isolation, parallelism, schema snapshots, and reusing compiled bytecode on PRs, never from skipping test execution.
- **No formal verification theater:** TLA+ is limited strictly to the four protocol/lifecycle state machines listed in Phase 5. Routine UI, CRUD, and formatting logic belong in lints, unit tests, and property tests.
- **No giant prose manuals:** if a rule can be checked by a script, compiler, or linter, delete the prose once the check is live.
