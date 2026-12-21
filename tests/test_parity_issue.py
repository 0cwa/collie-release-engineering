import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools/parity"))
import sync_issue


class FakeClient:
    def __init__(self, repository, commit):
        self.config = {"repository": repository}
        self.commit = commit


class FakeGh:
    def __init__(self, issues=None):
        self.issues = list(issues or [])
        self.calls = []

    def __call__(self, *args, input_text=None):
        self.calls.append((args, input_text))
        if args[:2] == ("issue", "list"):
            return json.dumps(self.issues)
        if args[:2] == ("issue", "create"):
            return "https://github.com/0cwa/collie-release-engineering/issues/99\n"
        if args[:2] == ("issue", "edit"):
            return ""
        raise AssertionError(f"unexpected gh call: {args}")


def sample_body(android_sha="aaaaaaaaaaaa", desktop_sha="bbbbbbbbbbbb", missing_note="one"):
    config = {"not_needed": [], "difference": []}
    clients = {
        "android": FakeClient("0cwa/collieim-android", android_sha),
        "desktop": FakeClient("0cwa/Collie-Desktop", desktop_sha),
    }
    result = {
        "problems": [],
        "missing": {"desktop": {"foo": {"android": {"about": missing_note}}}},
        "shared": {},
        "not_needed": [],
    }
    return sync_issue.build_body(config, clients, result)


class SyncIssueTest(unittest.TestCase):
    def test_body_includes_marker_and_report(self):
        body = sample_body()
        self.assertTrue(body.startswith(sync_issue.MARKER + "\n"))
        self.assertIn("# Collie feature parity", body)
        self.assertIn("`foo`: one (android)", body)

    def test_creates_when_no_tracking_issue_exists(self):
        gh = FakeGh(issues=[{"number": 1, "title": "Unrelated", "body": f"quoted {sync_issue.MARKER}"}])
        body = sample_body()
        outcome = sync_issue.sync_issue("0cwa/collie-release-engineering", "Feature parity gaps", ["maintenance"], body, gh=gh)
        self.assertEqual(outcome["action"], "created")
        self.assertEqual(len(gh.calls), 2)
        list_args, _ = gh.calls[0]
        self.assertIn("--label", list_args)
        self.assertIn("maintenance", list_args)
        create_args, create_stdin = gh.calls[1]
        self.assertEqual(create_args[:2], ("issue", "create"))
        self.assertIn("--body-file", create_args)
        self.assertEqual(create_stdin, body)

    def test_picks_lowest_issue_number_when_duplicates_match(self):
        body = sample_body(missing_note="old")
        new_body = sample_body(missing_note="new")
        gh = FakeGh(issues=[
            {"number": 20, "title": "Newer", "body": body, "url": "https://example/20"},
            {"number": 5, "title": "Original", "body": body, "url": "https://example/5"},
        ])
        outcome = sync_issue.sync_issue("0cwa/collie-release-engineering", "Feature parity gaps", ["maintenance"], new_body, gh=gh)
        self.assertEqual(outcome["action"], "updated")
        self.assertEqual(outcome["number"], 5)

    def test_dry_run_does_not_create_or_edit(self):
        gh = FakeGh(issues=[])
        outcome = sync_issue.sync_issue("0cwa/collie-release-engineering", "Feature parity gaps", ["maintenance"], sample_body(), dry_run=True, gh=gh)
        self.assertEqual(outcome["action"], "would_create")
        self.assertEqual(len(gh.calls), 1)

        gh_existing = FakeGh(issues=[{"number": 42, "title": "Renamed", "body": sample_body(missing_note="old"), "url": "https://example/42"}])
        outcome2 = sync_issue.sync_issue("0cwa/collie-release-engineering", "Feature parity gaps", ["maintenance"], sample_body(missing_note="new"), dry_run=True, gh=gh_existing)
        self.assertEqual(outcome2["action"], "would_update")
        self.assertEqual(len(gh_existing.calls), 1)

    def test_ignores_sha_only_and_crlf_changes_when_updating(self):
        old_body = sample_body(android_sha="111111111111", desktop_sha="222222222222", missing_note="same").replace("\n", "\r\n")
        new_body = sample_body(android_sha="333333333333", desktop_sha="444444444444", missing_note="same")
        gh = FakeGh(issues=[{"number": 7, "title": "Anything", "body": old_body, "url": "https://example/7"}])
        outcome = sync_issue.sync_issue("0cwa/collie-release-engineering", "Feature parity gaps", ["maintenance"], new_body, gh=gh)
        self.assertEqual(outcome["action"], "unchanged")
        self.assertEqual(len(gh.calls), 1)

    def test_updates_when_parity_content_changes(self):
        old_body = sample_body(missing_note="before")
        new_body = sample_body(missing_note="after")
        gh = FakeGh(issues=[{"number": 7, "title": "Renamed", "body": old_body, "url": "https://example/7"}])
        outcome = sync_issue.sync_issue("0cwa/collie-release-engineering", "Feature parity gaps", ["maintenance"], new_body, gh=gh)
        self.assertEqual(outcome["action"], "updated")
        self.assertEqual(outcome["number"], 7)
        edit_args, edit_stdin = gh.calls[1]
        self.assertEqual(edit_args[:3], ("issue", "edit", "7"))
        self.assertIn("--body-file", edit_args)
        self.assertEqual(edit_stdin, new_body)


if __name__ == "__main__":
    unittest.main()
