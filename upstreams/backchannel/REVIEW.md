# Backchannel fork review: 2026-12-09

## Scope and provenance

Registered [`mikesimone/backchannel-android`](https://github.com/mikesimone/backchannel-android)
at tag [`v8.37.3-2-bc26`](https://github.com/mikesimone/backchannel-android/tree/v8.37.3-2-bc26),
commit [`7c52762d737c10d71fb7fa950df5534a455c08de`](https://github.com/mikesimone/backchannel-android/commit/7c52762d737c10d71fb7fa950df5534a455c08de),
built on Molly `v8.37.3-2` (Signal [`v8.37.3`](https://github.com/signalapp/Signal-Android/commit/2dd57038758b7630c028dcfd5eaf4e27acc0b11a)).

No features have been audited or selected yet (`features: []` in [`review.json`](review.json)).
Backchannel marks edits to Molly/Signal files with `// BACKCHANNEL:` and keeps new code under
`backchannel/` and `app/src/prod/`.

## Candidates noted for future review

- Private replies in group chats (`Quote.groupId`, `Author · Group` rendering)
- Forward multiple messages as one, caption retention on forwarded photos, and multi-chat sharing with `@mentions`
- Reorderable pinned chats and forward/share picker ordering
- Toggleable formatting bar above the message composer
- Read aloud (message long-press TTS and notification action)
- Hide received sticker packs in the sticker manager
- 16 KB page-aligned `argon2` and `native-utils` source builds
