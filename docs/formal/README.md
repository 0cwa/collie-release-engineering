# Formal model: release, promotion, and F-Droid feed pipeline

`ReleaseAndFeedPipeline.tla` checks two operational invariants that caused real regressions during dual-edition operation:

1. **PromotionRequiresAllGates:** no Stable commit can be promoted without exact-commit T2 proof, an independent matching rebuild (`reproMatched`), and a passing signed-APK upgrade test (`upgradePassed`).
2. **FeedPreservesRequiredNatives:** updating the Stable or TrailBlazer Beta F-Droid feed never drops the other edition or the native-inputs version required by either live edition.

```mermaid
stateDiagram-v2
    [*] --> T2Green: Clean main tests + build pass
    T2Green --> StampedStable: Stamp exact Stable commit
    T2Green --> StampedBeta: Stamp exact Beta commit
    StampedStable --> ReproMatched: Independent rebuild SHA-256 matches
    StampedStable --> UpgradePassed: Real signed APK upgrade test passes
    ReproMatched --> PromotedStable: Requires T2 + Repro + Upgrade
    UpgradePassed --> PromotedStable: Requires T2 + Repro + Upgrade
    PromotedStable --> StableFeedPublished: Preserves Beta + native inputs
    StampedBeta --> BetaUpgradePassed: Real signed Beta upgrade test passes
    BetaUpgradePassed --> BetaFeedPublished: Preserves Stable + native inputs
```

## Running TLC locally

```sh
java -XX:+UseParallelGC -cp /path/to/tla2tools.jar tlc2.TLC \
  -config docs/formal/ReleaseAndFeedPipeline.cfg \
  docs/formal/ReleaseAndFeedPipeline.tla
```
