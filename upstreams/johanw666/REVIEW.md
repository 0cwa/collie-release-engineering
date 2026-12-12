# Johan fork review: 2026-12-12 (updated from 2026-11-14)

## 2026-12-12 follow-up: `v8.39.1.0-JW` and `v8.39.1.1-JW`

Reviewed [`v8.39.1.1-JW`](https://github.com/johanw666/Signal-Android/tree/v8.39.1.1-JW),
commit [`3cddeea9ac4b282a3a51fd720e3b25ca1f704d18`](https://github.com/johanw666/Signal-Android/commit/3cddeea9ac4b282a3a51fd720e3b25ca1f704d18),
and compared its custom changes with `v8.38.2.0-JW`. It is one commit on top of
`v8.39.1.0-JW` (`b231145cf1783b384b9a4ccad8d93bead767cd58`).

- No new feature families, and nothing to port. Every earlier decision stands.
- The one functional change repairs choosing the backup folder in the fork's own Chats settings, which crashed since 8.34. Collie does not have that setting; its folder picker is in On-device backups.
- zip4j moves from 2.11.6 to 2.12.0. Only the rejected export tools use it.
- `GroupsV2StateProcessor.kt` has the same custom lines as before, so the defects that deferred `group-admission-policy` remain.
- The fork is based on Signal commit [`ad9eb06ab03f3b7a6e57804a0a412dbcf43a54df`](https://github.com/signalapp/Signal-Android/commit/ad9eb06ab03f3b7a6e57804a0a412dbcf43a54df), which is titled 8.39.1 but is not the commit the `v8.39.1` tag names now (`5e6af039d6a1e7599db7b6691ede21610439f1ee`). It also contains Signal's new `ChatListRepository.kt`, so a diff against the tag shows that file as if it were custom. The registry pins the real base.

## 2026-12-09 follow-up: `v8.38.2.0-JW`

Reviewed [`v8.38.2.0-JW`](https://github.com/johanw666/Signal-Android/tree/v8.38.2.0-JW),
commit [`edb0a3fcc89271d92e76b32597ab5942385ca892`](https://github.com/johanw666/Signal-Android/commit/edb0a3fcc89271d92e76b32597ab5942385ca892),
against its clean Signal parent
[`a9e65a59fbe7780966d2d3cf15623e9d2a0c2541`](https://github.com/signalapp/Signal-Android/commit/a9e65a59fbe7780966d2d3cf15623e9d2a0c2541)
(`v8.38.2`), and compared its custom delta against the earlier `v8.36.0.0-JW` snapshot:

- No new feature families were added since `v8.36.0.0-JW`.
- The only new non-translation file in the custom diff is a 5-line helper (`createAttachmentSecretFromString`) in `core/util/src/main/java/org/signal/core/util/crypto/AttachmentSecretProvider.java` supporting the rejected `EncryptedBackupExporter.java`, alongside minor rebase adjustments in `EncryptedBackupExporter.java`, `app/build.gradle.kts`, and `README.md`.
- The deferred `group-admission-policy` defects in `GroupsV2StateProcessor.kt` (`addedBy!!` before its null check, unused `mayAdd` in the full-member path, and inverted linked-device pending-member check) remain unchanged.
- All feature decisions and historical `v8.36.0.0-JW` integration records remain unchanged.

## Initial review scope and provenance (2026-11-14)

Reviewed [`v8.36.0.0-JW`](https://github.com/johanw666/Signal-Android/tree/v8.36.0.0-JW),
commit [`8f4ad8577344e844945ee8e73d95fd1fcc7208bc`](https://github.com/johanw666/Signal-Android/commit/8f4ad8577344e844945ee8e73d95fd1fcc7208bc),
against its clean Signal parent
[`b8544a813786e2442f145735e500e78df6a33014`](https://github.com/signalapp/Signal-Android/commit/b8544a813786e2442f145735e500e78df6a33014)
(`v8.36.0`). The custom branch is `8.36.0.0-JW`; the tag has an additional `v`
prefix. The fork's `main` tracks clean Signal, so inspecting only `main` misses
the custom changes.

Compatibility was checked against Collie app main
`75aac538a75b2c8ed907050a5b3f232a48eb6b36` (Signal 8.35.2). Taking a selected
feature from this snapshot does not upgrade Collie's Signal baseline to 8.36.0.

The custom changes in this snapshot are grouped in one commit authored by
`Johan <johanw@xs4all.nl>`. The ledger attributes observed code to that reviewed
commit; it does not claim that commit first introduced every feature. The source
has an AGPLv3 license, and imported files must retain their existing notices and
any earlier contributor credits.

The review selects feature ideas and code suitable for Collie. It does not treat
the entire custom fork as a maintained security boundary or a replacement for
Signal/Molly updates.

## Historical application integrations

GitHub PR and merge-commit records checked on 2026-11-22 establish these past
integrations of the selected features:

| Feature | App PR | Actual target branch | Merge commit |
| --- | --- | --- | --- |
| Blocked inviter profile sharing (`adapted`) | [#142](https://github.com/0cwa/collieim-android/pull/142) | `main` | [`4772439eefd3b24ecc5a69441d80f291707add48`](https://github.com/0cwa/collieim-android/commit/4772439eefd3b24ecc5a69441d80f291707add48) |
| Text-only webpage previews (`inspired`) | [#143](https://github.com/0cwa/collieim-android/pull/143) | `trailblazer-beta` | [`171f05376614b6480b77404067fb5a612f5e60b9`](https://github.com/0cwa/collieim-android/commit/171f05376614b6480b77404067fb5a612f5e60b9) |

The [ledger](review.json) preserves each event's reviewed source head, layer and
integration category independently of the latest review decision. These records
do not claim present inclusion on either target, inclusion on another branch, a
release, or passing app checks. Reconciliation does not advance the original
2026-11-14 review date, source head or selective scope.

## Original selection and implementation order

The decisions, implementation descriptions and validation limitations below
describe the original review and proposals. The historical merges above do not
retroactively establish missing build or device evidence.

| Priority | Feature | Decision and next step at review |
| --- | --- | --- |
| 1 | Blocked inviter and automatic profile sharing | Propose one narrow app PR with a state-processor regression. |
| 2 | Text-only webpage previews | Implemented as an independent app proposal with an early image gate, cache/submission guards and a Chats setting; app checks and API 35 verification were pending at review. |
| 3 | Group admission policy | Redesign the policy and member-state handling before exposing a setting. |
| 4 | Attachment-only deletion | Define sync, quote, backup and thread-cache behavior before implementing. |
| Existing | Initial passphrase keyboard focus | Already supplied by Molly in Collie; avoid a duplicate port. |

The [machine-readable ledger](review.json) has exact paths, decisions and intended
verification. Its schema 2 `selected` status describes a review decision, with
historical integrations recorded separately; it does not mean merged or released.

### 1. Blocked inviter profile sharing

In `GroupsV2StateProcessor.kt`, automatic profile sharing can be enabled because
the inviter is a system contact or a contact already trusted for profile sharing.
Johan's custom code adds an explicit `!addedBy.isBlocked` condition to that
trusted-inviter branch.

Collie has an earlier path that leaves a group for a blocked inviter, but that
path excludes a user who previously requested to join. When that request is
approved, the earlier leave check does not supply the same blocked-inviter guard.
The automatic-sharing decision should therefore check blocking itself. This is
a narrow trust-policy correction with no new permission, setting or network
dependency. Preserve self-add handling and ordinary unblocked contacts.

Only this guard is selected from the much larger group-policy diff. Add a
regression around a blocked profile-sharing contact approving an earlier join
request, plus an unblocked control. Do not claim broader admission-policy
coverage from that test.

### 2. Text-only previews

A control that keeps webpage title/description while avoiding the optional image
would reduce image downloads and image-decoder work. Johan's implementation
demonstrates a separate user preference, but its image check happens after the
image has already been obtained and decoded. When images are disabled, even
successful compression does not enter the branch containing `break`, so the
loop may try every compression size.

The implemented Collie proposal uses this feature idea without copying the
fork's gating and compression behavior. It gates the optional webpage image
request before fetching or decoding, retains the existing title/description path
and keeps the current proxy policy. Signal sticker, group and call-link cards
retain their existing behavior.

#### Implemented proposal

1. **Web link preview images** appears immediately below the existing
   **Generate link previews** control in Chats. It uses the current Compose
   settings screen, state and events, plus the app's settings repository and
   ViewModel. The new row is disabled while its parent setting is off, and the
   saved image choice is retained when the parent is toggled.
2. `SettingsValues.isWebLinkPreviewImagesEnabled` is a local boolean that defaults
   to `true`, preserving existing behavior for upgrades and old backups. Its key
   is included in the existing backup list. It stays independent of
   `isLinkPreviewsEnabled`. The existing master switch sends a
   `MultiDeviceConfigurationUpdateJob`; there is no corresponding protocol field
   for image preference, so the new preference does not schedule remote sync.
3. The generic-web branch of `LinkPreviewRepository.getLinkPreview` checks the
   preference before `fetchThumbnail`, retaining useful metadata and the existing
   proxy/DNS/redirect policy. The settings description explains that pages are
   still fetched for titles and descriptions. Signal sticker, group and call-link
   cards keep their explicit existing routes.
   Direct image URLs can deliver response bytes on the initial request before
   their content type is known; the feature avoids the separate thumbnail request
   and image decoding when disabled, without claiming that no image bytes can
   ever arrive.
4. A shared generic-web image policy also handles restored and resolved previews
   in both `LinkPreviewViewModelV2` and the legacy `LinkPreviewViewModel`. Settings
   refresh removes stale images; Rx disposal and the legacy ViewModel's request
   generations invalidate callbacks from canceled requests. The immutable `LinkPreview.withoutThumbnail()` copy clears
   both `thumbnail` and `attachmentId` while preserving raw text fields, avoiding
   a second round of HTML decoding.
5. The latest preference is applied at conversation, text-story and share-sheet
   submission boundaries, including explicitly supplied conversation previews
   and cached `MultiShareArgs` inputs. Empty web cards are omitted. Image-only
   share drafts retain their URL; text stories receive a URL-only fallback card
   so a link-only story does not become blank. Composer resume paths refresh
   visible previews. The proposal does not introduce a global forwarding filter,
   remove received images or rewrite stored message history or submitted jobs.
6. Tests were added for optional-image request counts, response closing,
   metadata/default-on behavior, special cards, restored caches, preference
   changes and stale callbacks in both preview ViewModels. Actual share and
   text-story `send()` tests capture outgoing arguments after a preference
   change, including attachment-ID removal and image-only URL retention. Settings
   persistence/backup inclusion, settings ViewModel behavior and the Compose row
   also have regression tests.

[App PR #143](https://github.com/0cwa/collieim-android/pull/143) was an
independently reviewable `Layer: web-link-preview-images` proposal. At the original
review, the app tests had not been compiled or executed in that environment, and
CI and the required API 35 screen verification were outstanding. Neither that
source review nor the later historical merge record establishes a passing
Android build or completed screen verification.

### 3. Group admission controls

The broader policy could let users decide who may add them to groups. The
reviewed implementation needs redesign: it dereferences `addedBy!!` before a
later null check; a computed `mayAdd` value in the full-member path is unused;
and a linked-device pending-member path reverses the decision. These are
concrete reasons to separate it from the selected blocked-inviter guard.

Define a common decision model for pending, requesting and full members, primary
and linked devices, self-initiated joins and unknown inviters. Establish those
transitions with tests before adding the settings UI.

### 4. Attachment-only deletion

Keeping text while removing large media is useful, but `AttachmentUtil.kt`,
`MessageTable.kt` and `MediaTable.kt` changes reach beyond a menu option. A port
needs a clear contract for local-only removal versus linked-device sync, quoted
attachments, encrypted backup/restore, attachment counts and cached thread or
gallery previews. Treat this as a separate storage feature with its own tests.

Johan suppresses message-deletion sync when the last attachment is removed, but
multi-attachment deletion still enqueues attachment sync. A consistent local-only
feature must decide both paths explicitly. Relevant Collie callers include
`MediaViewerRepository.localDelete`, `MediaPreviewRepository.localDelete` and
`MediaDeleteProgressViewModel.start`, which consume the records returned by
`AttachmentUtil`. Keep remote-delete actions separate and exercise the existing
`AttachmentUtilTest` and `MediaTableTest_galleryMedia` surfaces alongside new
caption, quote and synchronization regressions.

## Excluded implementation families

| Family | Reason to leave it out |
| --- | --- |
| Raw database/XML/WhatsApp import and export | Raw export writes database and attachment secrets to external plaintext files before archiving. An empty password makes an unencrypted ZIP, archive failure is ignored before deleting the staging files, and the feature family adds all-files access. A safe migration design would be independent work. |
| View-once and remote/admin deletion bypasses | These alter message-retention semantics and are unrelated to the selected reliability/privacy correction. |
| Internal-user, expiry and client-limit overrides | These change upstream service and release assumptions; they are not dependencies of the selected features. |
| Google Maps controls and fork build identity | Collie already has its own map, branding and release choices. Keep fork-specific Google dependencies, keys and build overrides out of app ports. |

The original WhatsApp tooling also credits earlier contributors in the fork's
README, and some helpers have their own source attribution. An AGPL-compatible
project license does not erase those notices if any later design reuses code.

## PR boundaries

The initial engineering PR introduced the source index, this review and offline ledger
checks. [App PR #142](https://github.com/0cwa/collieim-android/pull/142) carries
only `Layer: group-profile-sharing`, upstream
attribution and focused regression coverage. Future feature PRs should update
their individual ledger entries; [app PR #143](https://github.com/0cwa/collieim-android/pull/143)
uses `Layer: web-link-preview-images`. App features need not depend on or re-import the
historical patch forest. After a PR merges, verify and record its actual target
branch and merge SHA with the source snapshot and attribution for that
integration. Keep these historical events separate from later review decisions
and current app-state verification, as described in the [source-route contract](../README.md).
