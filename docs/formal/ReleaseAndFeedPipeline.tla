----------------------- MODULE ReleaseAndFeedPipeline -----------------------
EXTENDS FiniteSets, Naturals

(*
 * Models Collie's dual-edition release, promotion, and F-Droid feed state machine.
 * Core safety invariants:
 *   1. No Stable release promotes without exact-commit T2 proof, independent
 *      reproducible rebuild SHA256 match, AND real signed APK upgrade test pass.
 *   2. Publishing a Stable or TrailBlazer Beta feed update never drops the other
 *      edition or the native-inputs version required by either published edition.
 *)

CONSTANTS Commits, NativeVersions

VARIABLES
    t2Green,          \* subset of Commits that passed clean main tests & build
    stampedStable,    \* commit stamped for Stable or "none"
    stampedBeta,      \* commit stamped for Beta or "none"
    reproMatched,     \* subset of Commits with independent matching APK rebuild
    upgradePassed,    \* subset of Commits passing real signed APK upgrade test
    promotedStable,   \* subset of Commits promoted as Stable Latest
    feedStable,       \* currently published Stable commit in F-Droid feed (or "none")
    feedBeta,         \* currently published Beta commit in F-Droid feed (or "none")
    commitNative,     \* function Commit -> NativeVersions required by that commit
    publishedNatives  \* subset of NativeVersions currently live on repo.collie.im

vars == <<t2Green, stampedStable, stampedBeta, reproMatched, upgradePassed,
          promotedStable, feedStable, feedBeta, commitNative, publishedNatives>>

Init ==
    /\ t2Green = {}
    /\ stampedStable = "none"
    /\ stampedBeta = "none"
    /\ reproMatched = {}
    /\ upgradePassed = {}
    /\ promotedStable = {}
    /\ feedStable = "none"
    /\ feedBeta = "none"
    /\ commitNative \in [Commits -> NativeVersions]
    /\ publishedNatives = {}

PassT2(c) ==
    /\ c \in Commits
    /\ c \notin t2Green
    /\ t2Green' = t2Green \cup {c}
    /\ UNCHANGED <<stampedStable, stampedBeta, reproMatched, upgradePassed,
                   promotedStable, feedStable, feedBeta, commitNative, publishedNatives>>

StampStable(c) ==
    /\ c \in t2Green
    /\ stampedStable' = c
    /\ UNCHANGED <<t2Green, stampedBeta, reproMatched, upgradePassed,
                   promotedStable, feedStable, feedBeta, commitNative, publishedNatives>>

StampBeta(c) ==
    /\ c \in t2Green
    /\ stampedBeta' = c
    /\ UNCHANGED <<t2Green, stampedStable, reproMatched, upgradePassed,
                   promotedStable, feedStable, feedBeta, commitNative, publishedNatives>>

VerifyRepro(c) ==
    /\ c = stampedStable
    /\ c \in t2Green
    /\ reproMatched' = reproMatched \cup {c}
    /\ UNCHANGED <<t2Green, stampedStable, stampedBeta, upgradePassed,
                   promotedStable, feedStable, feedBeta, commitNative, publishedNatives>>

VerifyUpgrade(c) ==
    /\ c \in {stampedStable, stampedBeta}
    /\ c \in t2Green
    /\ upgradePassed' = upgradePassed \cup {c}
    /\ UNCHANGED <<t2Green, stampedStable, stampedBeta, reproMatched,
                   promotedStable, feedStable, feedBeta, commitNative, publishedNatives>>

PromoteStable(c) ==
    /\ c = stampedStable
    /\ c \in t2Green
    /\ c \in reproMatched
    /\ c \in upgradePassed
    /\ promotedStable' = promotedStable \cup {c}
    /\ UNCHANGED <<t2Green, stampedStable, stampedBeta, reproMatched, upgradePassed,
                   feedStable, feedBeta, commitNative, publishedNatives>>

PublishStableFeed(c) ==
    /\ c \in promotedStable
    /\ feedStable' = c
    \* Must preserve existing Beta edition's native inputs alongside Stable's.
    /\ publishedNatives' = publishedNatives \cup {commitNative[c]}
         \cup (IF feedBeta /= "none" THEN {commitNative[feedBeta]} ELSE {})
    /\ UNCHANGED <<t2Green, stampedStable, stampedBeta, reproMatched, upgradePassed,
                   promotedStable, feedBeta, commitNative>>

PublishBetaFeed(c) ==
    /\ c = stampedBeta
    /\ c \in t2Green
    /\ c \in upgradePassed
    /\ feedBeta' = c
    \* Must preserve existing Stable edition's native inputs alongside Beta's.
    /\ publishedNatives' = publishedNatives \cup {commitNative[c]}
         \cup (IF feedStable /= "none" THEN {commitNative[feedStable]} ELSE {})
    /\ UNCHANGED <<t2Green, stampedStable, stampedBeta, reproMatched, upgradePassed,
                   promotedStable, feedStable, commitNative>>

Next ==
    \/ \E c \in Commits:
         \/ PassT2(c)
         \/ StampStable(c)
         \/ StampBeta(c)
         \/ VerifyRepro(c)
         \/ VerifyUpgrade(c)
         \/ PromoteStable(c)
         \/ PublishStableFeed(c)
         \/ PublishBetaFeed(c)

Spec == Init /\ [][Next]_vars

(* Safety invariants *)
PromotionRequiresAllGates ==
    \A c \in promotedStable: c \in t2Green /\ c \in reproMatched /\ c \in upgradePassed

FeedPreservesRequiredNatives ==
    /\ (feedStable /= "none" => commitNative[feedStable] \in publishedNatives)
    /\ (feedBeta /= "none" => commitNative[feedBeta] \in publishedNatives)

FeedStableIsPromoted ==
    feedStable /= "none" => feedStable \in promotedStable

FeedBetaIsUpgradeVerified ==
    feedBeta /= "none" => feedBeta \in t2Green /\ feedBeta \in upgradePassed
=============================================================================
