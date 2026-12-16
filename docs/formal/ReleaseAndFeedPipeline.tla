----------------------- MODULE ReleaseAndFeedPipeline -----------------------
EXTENDS FiniteSets, Naturals

(*
 * Models Collie's dual-edition release, promotion, and F-Droid feed state machine.
 * Core safety invariants:
 *   1. Native inputs required by a commit must be published on repo.collie.im
 *      before T2 builds/tests that commit (DEVELOPMENT-CYCLE.md / NATIVE-STORAGE.md).
 *   2. No Stable release promotes without exact-commit T2 proof, independent
 *      reproducible rebuild SHA256 match, AND Stable-edition signed APK upgrade pass.
 *   3. Stable and TrailBlazer Beta upgrade proofs are tracked separately because
 *      each edition has its own package ID and signing key (DUAL-RELEASE-POLICY.md).
 *   4. Publishing a Stable or TrailBlazer Beta feed rebuilds and prunes the Pages
 *      native set to the required union of live editions without dropping the other
 *      edition or either edition's required native generation.
 *)

CONSTANTS Commits, NativeVersions

VARIABLES
    t2Green,             \* subset of Commits that passed clean main tests & build
    stampedStable,       \* commit stamped for Stable or "none"
    stampedBeta,         \* commit stamped for Beta or "none"
    reproMatched,        \* subset of Commits with independent matching APK rebuild
    upgradePassedStable, \* subset of Commits passing signed Stable APK upgrade test
    upgradePassedBeta,   \* subset of Commits passing signed Beta APK upgrade test
    promotedStable,      \* subset of Commits promoted as Stable Latest
    feedStable,          \* currently published Stable commit in F-Droid feed (or "none")
    feedBeta,            \* currently published Beta commit in F-Droid feed (or "none")
    commitNative,        \* function Commit -> NativeVersions required by that commit
    publishedNatives     \* subset of NativeVersions currently live on repo.collie.im

vars == <<t2Green, stampedStable, stampedBeta, reproMatched,
          upgradePassedStable, upgradePassedBeta, promotedStable,
          feedStable, feedBeta, commitNative, publishedNatives>>

Init ==
    /\ t2Green = {}
    /\ stampedStable = "none"
    /\ stampedBeta = "none"
    /\ reproMatched = {}
    /\ upgradePassedStable = {}
    /\ upgradePassedBeta = {}
    /\ promotedStable = {}
    /\ feedStable = "none"
    /\ feedBeta = "none"
    /\ commitNative \in [Commits -> NativeVersions]
    /\ publishedNatives = {}

PublishNative(v) ==
    /\ v \in NativeVersions
    /\ v \notin publishedNatives
    /\ publishedNatives' = publishedNatives \cup {v}
    /\ UNCHANGED <<t2Green, stampedStable, stampedBeta, reproMatched,
                   upgradePassedStable, upgradePassedBeta, promotedStable,
                   feedStable, feedBeta, commitNative>>

PassT2(c) ==
    /\ c \in Commits
    /\ c \notin t2Green
    /\ commitNative[c] \in publishedNatives
    /\ t2Green' = t2Green \cup {c}
    /\ UNCHANGED <<stampedStable, stampedBeta, reproMatched,
                   upgradePassedStable, upgradePassedBeta, promotedStable,
                   feedStable, feedBeta, commitNative, publishedNatives>>

StampStable(c) ==
    /\ c \in t2Green
    /\ stampedStable' = c
    /\ UNCHANGED <<t2Green, stampedBeta, reproMatched,
                   upgradePassedStable, upgradePassedBeta, promotedStable,
                   feedStable, feedBeta, commitNative, publishedNatives>>

StampBeta(c) ==
    /\ c \in t2Green
    /\ stampedBeta' = c
    /\ UNCHANGED <<t2Green, stampedStable, reproMatched,
                   upgradePassedStable, upgradePassedBeta, promotedStable,
                   feedStable, feedBeta, commitNative, publishedNatives>>

VerifyRepro(c) ==
    /\ c = stampedStable
    /\ c \in t2Green
    /\ reproMatched' = reproMatched \cup {c}
    /\ UNCHANGED <<t2Green, stampedStable, stampedBeta,
                   upgradePassedStable, upgradePassedBeta, promotedStable,
                   feedStable, feedBeta, commitNative, publishedNatives>>

VerifyUpgradeStable(c) ==
    /\ c = stampedStable
    /\ c \in t2Green
    /\ upgradePassedStable' = upgradePassedStable \cup {c}
    /\ UNCHANGED <<t2Green, stampedStable, stampedBeta, reproMatched,
                   upgradePassedBeta, promotedStable, feedStable, feedBeta,
                   commitNative, publishedNatives>>

VerifyUpgradeBeta(c) ==
    /\ c = stampedBeta
    /\ c \in t2Green
    /\ upgradePassedBeta' = upgradePassedBeta \cup {c}
    /\ UNCHANGED <<t2Green, stampedStable, stampedBeta, reproMatched,
                   upgradePassedStable, promotedStable, feedStable, feedBeta,
                   commitNative, publishedNatives>>

PromoteStable(c) ==
    /\ c = stampedStable
    /\ c \in t2Green
    /\ c \in reproMatched
    /\ c \in upgradePassedStable
    /\ promotedStable' = promotedStable \cup {c}
    /\ UNCHANGED <<t2Green, stampedStable, stampedBeta, reproMatched,
                   upgradePassedStable, upgradePassedBeta, feedStable, feedBeta,
                   commitNative, publishedNatives>>

PublishStableFeed(c) ==
    /\ c \in promotedStable
    /\ feedStable' = c
    \* Non-monotonic Pages rebuild & prune: retains ONLY the union required by
    \* the new Stable feed and any currently published Beta feed.
    /\ publishedNatives' = {commitNative[c]}
         \cup (IF feedBeta /= "none" THEN {commitNative[feedBeta]} ELSE {})
    /\ UNCHANGED <<t2Green, stampedStable, stampedBeta, reproMatched,
                   upgradePassedStable, upgradePassedBeta, promotedStable,
                   feedBeta, commitNative>>

PublishBetaFeed(c) ==
    /\ c = stampedBeta
    /\ c \in t2Green
    /\ c \in upgradePassedBeta
    /\ feedBeta' = c
    \* Non-monotonic Pages rebuild & prune: retains ONLY the union required by
    \* the new Beta feed and any currently published Stable feed.
    /\ publishedNatives' = {commitNative[c]}
         \cup (IF feedStable /= "none" THEN {commitNative[feedStable]} ELSE {})
    /\ UNCHANGED <<t2Green, stampedStable, stampedBeta, reproMatched,
                   upgradePassedStable, upgradePassedBeta, promotedStable,
                   feedStable, commitNative>>

Next ==
    \/ \E v \in NativeVersions: PublishNative(v)
    \/ \E c \in Commits:
         \/ PassT2(c)
         \/ StampStable(c)
         \/ StampBeta(c)
         \/ VerifyRepro(c)
         \/ VerifyUpgradeStable(c)
         \/ VerifyUpgradeBeta(c)
         \/ PromoteStable(c)
         \/ PublishStableFeed(c)
         \/ PublishBetaFeed(c)

Spec == Init /\ [][Next]_vars

(* Safety invariants *)
PromotionRequiresAllGates ==
    \A c \in promotedStable:
        c \in t2Green /\ c \in reproMatched /\ c \in upgradePassedStable

FeedPreservesRequiredNatives ==
    /\ (feedStable /= "none" => commitNative[feedStable] \in publishedNatives)
    /\ (feedBeta /= "none" => commitNative[feedBeta] \in publishedNatives)

FeedStableIsPromoted ==
    feedStable /= "none" => feedStable \in promotedStable

FeedBetaIsUpgradeVerified ==
    feedBeta /= "none" => feedBeta \in t2Green /\ feedBeta \in upgradePassedBeta

(* Action property: updating one edition's feed never drops an already-published edition *)
FeedNeverDropped ==
    [][(feedStable /= "none" => feedStable' /= "none")
       /\ (feedBeta /= "none" => feedBeta' /= "none")]_vars
=============================================================================
