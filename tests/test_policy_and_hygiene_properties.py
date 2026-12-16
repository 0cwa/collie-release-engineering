"""Seeded property tests for repository_policy and check_public_hygiene.

Default runs 300 deterministic cases on PRs. Override via COLLIE_PROPERTY_SEED
and COLLIE_PROPERTY_RUNS (e.g. 5000 nightly) to reproduce or explore new seeds.
"""
import copy
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from tools import repository_policy as policy
from tools.ci import check_public_hygiene as hygiene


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


def _parse_int_env(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    return int(raw) if raw else default


def property_config():
    seed = _parse_int_env("COLLIE_PROPERTY_SEED", 20261216)
    runs = max(1, _parse_int_env("COLLIE_PROPERTY_RUNS", 300))
    return seed, runs


class PolicyAndHygienePropertyTest(unittest.TestCase):
    def test_relation_reflexivity_and_conservative_wildcards(self):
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

            # Conservative wildcard semantics: overlapping prefix -> None (never overstates),
            # diverging same-namespace prefix -> False (provably disjoint).
            ver = f"{rng.next_u64() % 20}.{rng.next_u64() % 50}.{rng.next_u64() % 10}"
            self.assertIsNone(
                policy.relation("refs/tags/v*", f"refs/tags/v{ver}", default_ref),
                f"seed={seed} i={i} ver={ver}",
            )
            self.assertIs(
                policy.relation("refs/tags/v*", f"refs/tags/trailblazer-v{ver}", default_ref),
                False,
                f"seed={seed} i={i} ver={ver}",
            )
            self.assertIsNone(
                policy.relation("refs/tags/trailblazer-v*", f"refs/tags/trailblazer-v{ver}", default_ref),
                f"seed={seed} i={i} ver={ver}",
            )

    def test_covers_exclusion_always_overrides_inclusion(self):
        seed, runs = property_config()
        rng = SplitMix64(seed + 1)
        namespaces = ("refs/heads/", "refs/tags/")
        tokens = ("main", "master", "trailblazer-beta", "v", "trailblazer-v", "release/", "feat/")
        for i in range(runs):
            ns = rng.choice(namespaces)
            tok = rng.choice(tokens)
            num = str(rng.next_u64() % 1000)
            wanted = f"{ns}{tok}{num}" if rng.boolean() else f"{ns}{tok}*"
            default_ref = rng.choice(("refs/heads/main", "refs/heads/master"))
            inc = ["~ALL"] if rng.boolean() else [wanted, f"{ns}*"]
            ruleset = {"conditions": {"ref_name": {"include": inc, "exclude": [wanted]}}}
            self.assertIs(
                policy.covers(ruleset, wanted, default_ref),
                False,
                f"seed={seed + 1} i={i} wanted={wanted}",
            )

    def test_same_rule_is_order_independent_and_boolean_sensitive(self):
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
            flag = rng.boolean()
            pr_a = {
                "type": "pull_request",
                "parameters": {"allowed_merge_methods": m1, "require_code_owner_review": flag},
            }
            pr_b = {
                "type": "pull_request",
                "parameters": {"allowed_merge_methods": m2, "require_code_owner_review": flag},
            }
            self.assertTrue(policy.same_rule(pr_a, pr_b), f"seed={seed + 2} i={i}")
            # Mutating an existing boolean parameter on either side must never compare equal.
            pr_c = copy.deepcopy(pr_a)
            pr_c["parameters"]["require_code_owner_review"] = not flag
            self.assertFalse(policy.same_rule(pr_a, pr_c), f"seed={seed + 2} i={i}")
            self.assertFalse(policy.same_rule(pr_c, pr_a), f"seed={seed + 2} i={i}")

    def test_public_hygiene_flags_root_files_and_forbidden_patterns(self):
        seed, runs = property_config()
        rng = SplitMix64(seed + 3)
        fs_runs = min(runs, 40)
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@collie.invalid"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True)
            (repo / "README.md").write_text("init\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "base"], check=True)
            base_sha = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()

            for i in range(fs_runs):
                token = f"secret_token_{rng.next_u64() % 10000}"
                subdir = repo / "docs"
                subdir.mkdir(exist_ok=True)
                clean_file = subdir / f"note_{i}.md"
                clean_file.write_text("public collie docs\n", encoding="utf-8")
                root_file = repo / f"stray_{i}.txt"
                root_file.write_text(f"leaked {token.upper()}\n", encoding="utf-8")
                subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
                subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", f"step {i}"], check=True)

                problems = hygiene.check_repo(repo, base=base_sha, forbid_patterns=[token])
                self.assertTrue(
                    any(f"stray_{i}.txt" in p and "top-level" in p for p in problems),
                    f"seed={seed + 3} i={i}: stray root file missed: {problems}",
                )
                self.assertTrue(
                    any(f"stray_{i}.txt" in p and "forbidden" in p.lower() for p in problems),
                    f"seed={seed + 3} i={i}: forbidden pattern missed: {problems}",
                )
                subprocess.run(["git", "-C", str(repo), "reset", "--hard", "-q", base_sha], check=True)


if __name__ == "__main__":
    unittest.main()
