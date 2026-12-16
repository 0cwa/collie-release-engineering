"""Seeded property tests for repository_policy and check_public_hygiene.

Default runs 300 deterministic cases on PRs. Override via COLLIE_PROPERTY_SEED
and COLLIE_PROPERTY_RUNS (e.g. 5000 nightly) to reproduce or explore new seeds.
"""
import copy
import os
import unittest

from tools import repository_policy as policy


class SplitMix64:
    """Zero-dependency deterministic PRNG matching Collie's cross-repo property harness."""

    def __init__(self, seed: int) -> None:
        self.state = seed & 0xFFFFFFFFFFFFFFFF

    def next_u64(self) -> int:
        self.state = (self.state + 0x9E3779B97F4A7C15) & 0xFFFFFFFFFFFFFFFF
        z = self.state
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & 0xFFFFFFFFFFFFFFFF
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & 0xFFFFFFFFFFFFFFFF
        return (z ^ (z >> 31)) & 0xFFFFFFFFFFFFFFFF

    def choice(self, items):
        return items[self.next_u64() % len(items)]

    def boolean(self) -> bool:
        return (self.next_u64() & 1) == 1


def property_config():
    seed = int(os.environ.get("COLLIE_PROPERTY_SEED", "20261216"))
    runs = int(os.environ.get("COLLIE_PROPERTY_RUNS", "300"))
    return seed, runs


class PolicyPropertyTest(unittest.TestCase):
    def test_relation_reflexivity_and_wildcards(self):
        seed, runs = property_config()
        rng = SplitMix64(seed)
        prefixes = ("refs/heads/", "refs/tags/")
        stems = ("main", "master", "v", "trailblazer-v", "release/stable/", "feature/")
        suffixes = ("", "*", "8.39.2", "1.0", "beta1")
        for i in range(runs):
            ref = rng.choice(prefixes) + rng.choice(stems) + rng.choice(suffixes)
            default_ref = rng.choice(("refs/heads/main", "refs/heads/master"))
            # Every pattern covers itself and ~ALL covers everything.
            self.assertIs(policy.relation(ref, ref, default_ref), True, f"seed={seed} i={i} ref={ref}")
            self.assertIs(policy.relation("~ALL", ref, default_ref), True, f"seed={seed} i={i} ref={ref}")
            self.assertIs(
                policy.relation("~DEFAULT_BRANCH", default_ref, default_ref),
                True,
                f"seed={seed} i={i} default={default_ref}",
            )
            # Disjoint namespaces (heads vs tags) must always return False.
            other_ns = "refs/tags/v1" if ref.startswith("refs/heads/") else "refs/heads/main"
            self.assertIs(policy.relation(ref, other_ns, default_ref), False, f"seed={seed} i={i} ref={ref}")

    def test_covers_exclusion_always_overrides_inclusion(self):
        seed, runs = property_config()
        rng = SplitMix64(seed + 1)
        refs = [
            "refs/heads/main",
            "refs/heads/master",
            "refs/heads/trailblazer-beta",
            "refs/tags/v*",
            "refs/tags/trailblazer-v*",
        ]
        for i in range(runs):
            wanted = rng.choice(refs)
            default_ref = "refs/heads/main"
            inc = ["~ALL"] if rng.boolean() else [wanted]
            ruleset = {"conditions": {"ref_name": {"include": inc, "exclude": [wanted]}}}
            self.assertIs(
                policy.covers(ruleset, wanted, default_ref),
                False,
                f"seed={seed + 1} i={i} wanted={wanted}",
            )

    def test_same_rule_is_order_independent_for_checks_and_merge_methods(self):
        seed, runs = property_config()
        rng = SplitMix64(seed + 2)
        all_checks = ["Fast lint", "Layer trailers", "Tests passed", "checks", "rust", "screenshot"]
        all_methods = ["merge", "squash", "rebase"]
        for i in range(runs):
            k_checks = 1 + (rng.next_u64() % len(all_checks))
            chosen = all_checks[:k_checks]
            shuffled = list(chosen)
            for idx in range(len(shuffled) - 1, 0, -1):
                j = rng.next_u64() % (idx + 1)
                shuffled[idx], shuffled[j] = shuffled[j], shuffled[idx]
            a = {
                "type": "required_status_checks",
                "parameters": {
                    "strict_required_status_checks_policy": False,
                    "required_status_checks": [{"context": c} for c in chosen],
                },
            }
            b = {
                "type": "required_status_checks",
                "parameters": {
                    "strict_required_status_checks_policy": False,
                    "required_status_checks": [{"context": c, "integration_id": None} for c in shuffled],
                },
            }
            self.assertTrue(policy.same_rule(a, b), f"seed={seed + 2} i={i}")
            self.assertTrue(policy.same_rule(b, a), f"seed={seed + 2} i={i}")

            k_methods = 1 + (rng.next_u64() % len(all_methods))
            m1 = all_methods[:k_methods]
            m2 = list(reversed(m1))
            pr_a = {"type": "pull_request", "parameters": {"allowed_merge_methods": m1}}
            pr_b = {"type": "pull_request", "parameters": {"allowed_merge_methods": m2}}
            self.assertTrue(policy.same_rule(pr_a, pr_b), f"seed={seed + 2} i={i}")
            # Mutating any boolean parameter must never compare equal.
            pr_c = copy.deepcopy(pr_a)
            pr_c["parameters"]["require_code_owner_review"] = True
            self.assertFalse(policy.same_rule(pr_a, pr_c), f"seed={seed + 2} i={i}")


if __name__ == "__main__":
    unittest.main()
