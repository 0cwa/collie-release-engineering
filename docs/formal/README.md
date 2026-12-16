# Formal Verification (TLA+)

`ReleaseAndFeedPipeline.tla` models Collie's dual-edition Android release, promotion, and F-Droid feed state machine (`docs/DEVELOPMENT-CYCLE.md`, `docs/DUAL-RELEASE-POLICY.md`, and `distribution/NATIVE-STORAGE.md`).

## State Machine

```mermaid
stateDiagram-v2
    [*] --> NativePublished: PublishNative(v)
    NativePublished --> T2Green: PassT2(c)
    T2Green --> StampedStable: StampStable(c)
    T2Green --> StampedBeta: StampBeta(c)
    StampedStable --> ReproVerified: VerifyRepro(c)
    StampedStable --> UpgradeVerifiedStable: VerifyUpgradeStable(c)
    StampedBeta --> UpgradeVerifiedBeta: VerifyUpgradeBeta(c)
    ReproVerified --> PromotedStable: PromoteStable(c) [requires T2 + Repro + UpgradeStable]
    UpgradeVerifiedStable --> PromotedStable: PromoteStable(c)
    PromotedStable --> StableFeedLive: PublishStableFeed(c) [prunes natives to Stable U Beta]
    UpgradeVerifiedBeta --> BetaFeedLive: PublishBetaFeed(c) [prunes natives to Beta U Stable]
```

## Checked Properties

- **`PromotionRequiresAllGates`**: No Stable release promotes without exact-commit T2 proof, independent reproducible rebuild SHA-256 match, and Stable-edition signed APK upgrade pass.
- **`FeedPreservesRequiredNatives`**: Even though each feed publication rebuilds and prunes the Pages native-artifact set, the native generation required by both the live Stable feed and live TrailBlazer Beta feed always remains published.
- **`FeedStableIsPromoted`**: Only a promoted Stable commit can appear in the Stable feed.
- **`FeedBetaIsUpgradeVerified`**: Only a T2-green, Beta-edition upgrade-verified commit can appear in the TrailBlazer Beta feed.
- **`FeedNeverDropped`** (temporal action property): Publishing an update for one edition never drops an already-published sibling edition.

## Running TLC Locally

```bash
java -XX:+UseParallelGC -cp /path/to/tla2tools.jar tlc2.TLC \
  -workers auto -config docs/formal/ReleaseAndFeedPipeline.cfg docs/formal/ReleaseAndFeedPipeline.tla
```

Verified with TLC: `80,970` states generated, `9,042` distinct states, `0` errors.
