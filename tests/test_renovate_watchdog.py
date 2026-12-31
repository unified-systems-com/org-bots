"""Offline tests for scripts/renovate_watchdog.py: a fake GitHub, no network.

    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import contextlib
import io
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import renovate_watchdog as wd  # noqa: E402

NOW = datetime(2026, 12, 30, 20, 0, tzinfo=timezone.utc)
BASE = f"/repos/{wd.ORG}"


def ago(**kw: float) -> str:
    return (NOW - timedelta(**kw)).strftime("%Y-%m-%dT%H:%M:%SZ")


def run(conclusion: str = "success", **age: float) -> dict[str, Any]:
    return {"conclusion": conclusion, "run_started_at": ago(**(age or {"hours": 5})), "html_url": "https://example.invalid/run/1"}


def pr(number: int, *, login: str = wd.BOT, title: str = "chore(deps): bump x", ref: str = "renovate/x",
       state: str = "open", merged: bool = False, repo: str = "unified-systems-com/tap", **age: float) -> dict[str, Any]:
    return {"number": number, "user": {"login": login}, "title": title, "head": {"ref": ref, "repo": {"full_name": repo}}, "state": state,
            "merged_at": ago(hours=1) if merged else None, "updated_at": ago(**(age or {"hours": 1}))}


def commit(**age: float) -> dict[str, Any]:
    return {"commit": {"committer": {"date": ago(**age)}}}


class FakeGitHub:
    """Answers by path prefix, longest first, and records every write."""

    def __init__(self, routes: dict[str, Any], fail_writes: bool = False) -> None:
        self.routes = routes
        self.fail_writes = fail_writes
        self.writes: list[tuple[str, str, Any]] = []

    def _find(self, path: str) -> Any:
        for prefix in sorted(self.routes, key=len, reverse=True):
            if path.startswith(prefix):
                got = self.routes[prefix]
                if isinstance(got, Exception):
                    raise got
                return got
        raise AssertionError(f"unexpected read: {path}")

    def get(self, path: str) -> Any:
        return self._find(path)

    def pages(self, path: str) -> Iterator[Any]:
        yield from self._find(path)

    def _write(self, method: str, path: str, body: Any) -> Any:
        if self.fail_writes:
            raise wd.WatchdogError(f"{method} {path}: HTTP 403")
        self.writes.append((method, path, body))
        return {"number": 77}

    def post(self, path: str, body: Any) -> Any:
        return self._write("POST", path, body)

    def patch(self, path: str, body: Any) -> Any:
        return self._write("PATCH", path, body)


def healthy_routes(**over: Any) -> dict[str, Any]:
    """A fleet of two where every check passes."""
    routes: dict[str, Any] = {
        f"{BASE}/{wd.HOST}/actions/workflows/": {"workflow_runs": [run()]},
        f"{BASE}/tap/pulls?state=open": [pr(1, title=wd.LOCK_PR_TITLE, ref="renovate/lock-file-maintenance")],
        f"{BASE}/tap/commits": [commit(days=30)],
        f"{BASE}/tap/git/matching-refs/heads/renovate/": [{"ref": "refs/heads/renovate/lock-file-maintenance"}],
        f"{BASE}/a-tap/pulls": [pr(5, login="someone"), pr(4, days=3)],
        f"{BASE}/b-tap/pulls": [pr(9, days=13)],
        f"{BASE}/{wd.HOST}/issues?state=open": [],
    }
    routes.update(over)
    return routes


FLEET = ("a-tap", "b-tap")


class RanTest(unittest.TestCase):
    def test_recent_success_passes(self) -> None:
        self.assertEqual(wd.check_ran(run(hours=5), NOW), [])

    def test_exactly_at_the_limit_passes(self) -> None:
        self.assertEqual(wd.check_ran(run(hours=26), NOW), [])

    def test_just_over_the_limit_fails_with_the_run_url(self) -> None:
        got = wd.check_ran(run(hours=26, minutes=1), NOW)
        self.assertEqual(len(got), 1)
        self.assertIn("over the 26 hour limit", got[0])
        self.assertIn("https://example.invalid/run/1", got[0])

    def test_failed_run_fails(self) -> None:
        got = wd.check_ran(run("failure", hours=2), NOW)
        self.assertEqual(len(got), 1)
        self.assertIn("`failure`", got[0])

    def test_old_and_failed_gives_both_lines(self) -> None:
        self.assertEqual(len(wd.check_ran(run("cancelled", days=3), NOW)), 2)

    def test_no_run_at_all_fails(self) -> None:
        self.assertEqual(len(wd.check_ran(None, NOW)), 1)

    def test_unreadable_time_is_an_error_not_a_pass(self) -> None:
        with self.assertRaises(wd.WatchdogError):
            wd.check_ran({"conclusion": "success", "run_started_at": None}, NOW)

    def test_only_completed_scheduled_runs_are_asked_for(self) -> None:
        seen: list[str] = []

        class Spy(FakeGitHub):
            def get(self, path: str) -> Any:
                seen.append(path)
                return {"workflow_runs": []}

        self.assertIsNone(wd.read_last_scheduled_run(Spy({})))  # type: ignore[arg-type]
        self.assertIn("/workflows/renovate.yml/runs?", seen[0])
        self.assertIn("event=schedule", seen[0])
        self.assertIn("status=completed", seen[0])


class ProducedTest(unittest.TestCase):
    def test_open_lock_pr_passes_whatever_the_lock_age(self) -> None:
        self.assertEqual(wd.check_produced([pr(1, title=wd.LOCK_PR_TITLE)], commit(days=90), NOW, 168), [])

    def test_recent_lock_commit_passes_with_no_pr(self) -> None:
        self.assertEqual(wd.check_produced([], commit(days=7), NOW, 168), [])

    def test_old_lock_commit_and_no_pr_fails(self) -> None:
        got = wd.check_produced([], commit(days=7, minutes=1), NOW, 168)
        self.assertEqual(len(got), 1)
        self.assertIn("over the 7 days limit", got[0])

    def test_same_title_by_someone_else_does_not_count(self) -> None:
        self.assertEqual(len(wd.check_produced([pr(1, login="someone", title=wd.LOCK_PR_TITLE)], commit(days=30), NOW, 168)), 1)

    def test_another_bot_pr_does_not_count(self) -> None:
        self.assertEqual(len(wd.check_produced([pr(1, title="chore(deps): lock file maintenance (extra)")], commit(days=30), NOW, 168)), 1)

    def test_no_lock_commit_and_no_pr_fails(self) -> None:
        self.assertEqual(len(wd.check_produced([], None, NOW, 168)), 1)

    def test_a_shortened_window_fails_a_fresh_commit(self) -> None:
        got = wd.check_produced([], commit(hours=3), NOW, 1)
        self.assertEqual(len(got), 1)
        self.assertIn("over the 1 hours limit", got[0])


class WindowTest(unittest.TestCase):
    def test_schedule_ignores_the_input(self) -> None:
        self.assertEqual(wd.check2_window({"GITHUB_EVENT_NAME": "schedule", "CHECK2_WINDOW_HOURS": "1"}), 168)

    def test_no_event_ignores_the_input(self) -> None:
        self.assertEqual(wd.check2_window({"CHECK2_WINDOW_HOURS": "1"}), 168)

    def test_dispatch_uses_the_input(self) -> None:
        self.assertEqual(wd.check2_window({"GITHUB_EVENT_NAME": "workflow_dispatch", "CHECK2_WINDOW_HOURS": "1"}), 1)
        self.assertEqual(wd.check2_window({"GITHUB_EVENT_NAME": "workflow_dispatch", "CHECK2_WINDOW_HOURS": "0"}), 0)

    def test_dispatch_without_input_uses_the_ruling(self) -> None:
        self.assertEqual(wd.check2_window({"GITHUB_EVENT_NAME": "workflow_dispatch", "CHECK2_WINDOW_HOURS": ""}), 168)

    def test_dispatch_with_a_bad_input_is_an_error(self) -> None:
        for bad in ("-1", "1.5", "seven", "1; rm"):
            with self.assertRaises(wd.WatchdogError):
                wd.check2_window({"GITHUB_EVENT_NAME": "workflow_dispatch", "CHECK2_WINDOW_HOURS": bad})

    def test_dispatch_cannot_widen_the_window(self) -> None:
        self.assertEqual(wd.check2_window({"GITHUB_EVENT_NAME": "workflow_dispatch", "CHECK2_WINDOW_HOURS": "168"}), 168)
        for wider in ("169", "999999"):
            with self.assertRaises(wd.WatchdogError):
                wd.check2_window({"GITHUB_EVENT_NAME": "workflow_dispatch", "CHECK2_WINDOW_HOURS": wider})

    def test_the_ruled_numbers(self) -> None:
        self.assertEqual((wd.RAN_WITHIN_HOURS, wd.LOCK_WITHIN_HOURS, wd.FLEET_WITHIN_HOURS), (26, 168, 336))


class LingeringTest(unittest.TestCase):
    def test_branch_with_an_open_pr_passes(self) -> None:
        self.assertEqual(wd.check_lingering(["renovate/x"], [pr(1, ref="renovate/x")], {}), [])

    def test_branch_of_a_merged_pr_fails(self) -> None:
        got = wd.check_lingering(["renovate/x"], [], {"renovate/x": [pr(3, state="closed", merged=True)]})
        self.assertEqual(got, ["`renovate/x` in tap still exists and its pull request is not open (#3 merged)."])

    def test_branch_of_a_closed_pr_fails(self) -> None:
        got = wd.check_lingering(["renovate/x"], [], {"renovate/x": [pr(3, state="closed")]})
        self.assertIn("#3 closed", got[0])

    def test_branch_with_no_pr_is_reported(self) -> None:
        self.assertEqual(wd.check_lingering(["renovate/x"], [], {}), ["`renovate/x` in tap exists and has no pull request."])

    def test_reopened_pr_found_in_the_branch_lookup_passes(self) -> None:
        self.assertEqual(wd.check_lingering(["renovate/x"], [], {"renovate/x": [pr(3, state="closed"), pr(4)]}), [])

    def test_a_fork_pr_with_the_same_branch_name_does_not_cover_the_branch(self) -> None:
        fork = pr(9, login="someone", repo="someone/tap")
        merged = pr(3, state="closed", merged=True)
        self.assertEqual(wd.check_lingering(["renovate/x"], [fork], {"renovate/x": [merged]}),
                         ["`renovate/x` in tap still exists and its pull request is not open (#3 merged)."])
        self.assertEqual(wd.check_lingering(["renovate/x"], [], {"renovate/x": [fork, merged]}),
                         ["`renovate/x` in tap still exists and its pull request is not open (#3 merged)."])
        self.assertEqual(wd.check_lingering(["renovate/x"], [fork], {}), ["`renovate/x` in tap exists and has no pull request."])

    def test_a_pr_whose_fork_was_deleted_does_not_cover_the_branch(self) -> None:
        gone = pr(9)
        gone["head"]["repo"] = None
        self.assertEqual(len(wd.check_lingering(["renovate/x"], [gone], {})), 1)

    def test_owner_case_does_not_matter(self) -> None:
        self.assertEqual(wd.check_lingering(["renovate/x"], [pr(1, repo="Unified-Systems-Com/TAP")], {}), [])

    def test_no_branches_passes(self) -> None:
        self.assertEqual(wd.check_lingering([], [], {}), [])

    def test_branch_name_is_quoted_in_the_lookup(self) -> None:
        seen: list[str] = []

        class Spy(FakeGitHub):
            def pages(self, path: str) -> Iterator[Any]:
                seen.append(path)
                return iter(())

        wd.read_branch_prs(Spy({}), "renovate/lock-(uv.lock) &x=1")  # type: ignore[arg-type]
        self.assertIn("head=unified-systems-com%3Arenovate%2Flock-%28uv.lock%29%20%26x%3D1&", seen[0])

    def test_a_foreign_ref_in_the_branch_list_is_an_error(self) -> None:
        with self.assertRaises(wd.WatchdogError):
            wd.read_branches(FakeGitHub({f"{BASE}/tap/git/": [{"ref": "refs/heads/main"}]}))  # type: ignore[arg-type]


class PluginsTest(unittest.TestCase):
    def test_recent_pr_passes(self) -> None:
        self.assertEqual(wd.check_plugins({"a-tap": pr(1, days=14)}, NOW), [])

    def test_old_pr_is_flagged_with_its_age(self) -> None:
        got = wd.check_plugins({"a-tap": pr(8, days=20)}, NOW)
        self.assertEqual(len(got), 1)
        self.assertIn("a-tap", got[0])
        self.assertIn("#8", got[0])
        self.assertIn("20.0 days", got[0])

    def test_never_is_flagged(self) -> None:
        self.assertEqual(wd.check_plugins({"a-tap": None}, NOW), ["a-tap: no pull request by `tap-renovate[bot]` at all."])

    def test_each_repository_is_judged_alone_and_sorted(self) -> None:
        got = wd.check_plugins({"z-tap": None, "a-tap": pr(1, days=1), "m-tap": pr(2, days=15)}, NOW)
        self.assertEqual([line.split(":")[0] for line in got], ["m-tap", "z-tap"])

    def test_empty_fleet_flags_nothing(self) -> None:
        self.assertEqual(wd.check_plugins({}, NOW), [])

    def test_the_first_bot_pr_in_updated_order_is_the_last_one(self) -> None:
        gh = FakeGitHub({f"{BASE}/a-tap/pulls": [pr(5, login="someone"), pr(4, days=3), pr(2, days=9)]})
        self.assertEqual(wd.read_last_bot_pr(gh, "a-tap")["number"], 4)  # type: ignore[arg-type,index]

    def test_no_bot_pr_reads_as_none(self) -> None:
        gh = FakeGitHub({f"{BASE}/a-tap/pulls": [pr(5, login="someone")]})
        self.assertIsNone(wd.read_last_bot_pr(gh, "a-tap"))  # type: ignore[arg-type]


class RunChecksTest(unittest.TestCase):
    def test_healthy(self) -> None:
        verdict = wd.run_checks(FakeGitHub(healthy_routes()), FLEET, NOW, 168)  # type: ignore[arg-type]
        self.assertTrue(verdict.ok)

    def test_a_fork_pr_does_not_hide_a_lingering_branch(self) -> None:
        routes = healthy_routes(**{
            f"{BASE}/tap/pulls?state=open": [pr(1, title=wd.LOCK_PR_TITLE, ref="renovate/other"),
                                             pr(9, login="someone", ref="renovate/lock-file-maintenance", repo="someone/tap")],
            f"{BASE}/tap/pulls?state=all": [pr(3, ref="renovate/lock-file-maintenance", state="closed", merged=True)],
        })
        verdict = wd.run_checks(FakeGitHub(routes), FLEET, NOW, 168)  # type: ignore[arg-type]
        self.assertEqual(sorted(verdict.failed), [3])

    def test_everything_wrong(self) -> None:
        routes = healthy_routes(**{
            f"{BASE}/{wd.HOST}/actions/workflows/": {"workflow_runs": [run("failure", days=2)]},
            f"{BASE}/tap/pulls?state=open": [],
            f"{BASE}/tap/pulls?state=all": [pr(1, state="closed", merged=True)],
            f"{BASE}/b-tap/pulls": [],
        })
        verdict = wd.run_checks(FakeGitHub(routes), FLEET, NOW, 168)  # type: ignore[arg-type]
        self.assertEqual(sorted(verdict.failed), [1, 2, 3, 4])

    def test_a_failed_read_is_an_error_not_a_pass(self) -> None:
        routes = healthy_routes(**{f"{BASE}/b-tap/pulls": wd.WatchdogError("GET: HTTP 404")})
        with self.assertRaises(wd.WatchdogError):
            wd.run_checks(FakeGitHub(routes), FLEET, NOW, 168)  # type: ignore[arg-type]


class IssueTest(unittest.TestCase):
    FAIL = wd.Verdict(failed={4: ["a-tap: no pull request by `tap-renovate[bot]` at all."]})
    OK = wd.Verdict()
    ISSUES = f"{BASE}/{wd.HOST}/issues"
    LABELS = f"{BASE}/{wd.HOST}/labels"

    def gh(self, issues: list[dict[str, Any]], label: Any = None, **kw: Any) -> FakeGitHub:
        return FakeGitHub({f"{self.ISSUES}?state=open": issues, f"{self.LABELS}/": label if label is not None else {"name": wd.LABEL}}, **kw)

    def test_pass_with_no_issue_writes_nothing(self) -> None:
        gh = self.gh([])
        wd.record(gh, self.OK, NOW, "", False)  # type: ignore[arg-type]
        self.assertEqual(gh.writes, [])

    def test_failure_opens_one_labelled_issue(self) -> None:
        gh = self.gh([])
        wd.record(gh, self.FAIL, NOW, "https://example.invalid/run/2", False)  # type: ignore[arg-type]
        self.assertEqual(len(gh.writes), 1)
        method, path, body = gh.writes[0]
        self.assertEqual((method, path), ("POST", self.ISSUES))
        self.assertEqual(body["labels"], [wd.LABEL])
        self.assertEqual(body["title"], wd.ISSUE_TITLE)
        self.assertIn("### Check 4: Plugins", body["body"])
        self.assertIn("a-tap", body["body"])
        self.assertIn("Passing: 1 (Ran), 2 (Produced (tap)), 3 (No lingering branch).", body["body"])
        self.assertIn("https://example.invalid/run/2", body["body"])

    def test_missing_label_is_created_first(self) -> None:
        gh = self.gh([], label=wd.NotFound("404"))
        wd.record(gh, self.FAIL, NOW, "", False)  # type: ignore[arg-type]
        self.assertEqual([(m, p) for m, p, _ in gh.writes], [("POST", self.LABELS), ("POST", self.ISSUES)])

    def test_failure_with_an_open_issue_replaces_its_text_in_place(self) -> None:
        gh = self.gh([{"number": 12}])
        wd.record(gh, self.FAIL, NOW, "", False)  # type: ignore[arg-type]
        self.assertEqual([(m, p) for m, p, _ in gh.writes], [("PATCH", f"{self.ISSUES}/12")])
        self.assertNotIn("state", gh.writes[0][2])

    def test_pass_closes_the_open_issue_with_one_comment(self) -> None:
        gh = self.gh([{"number": 12}])
        wd.record(gh, self.OK, NOW, "", False)  # type: ignore[arg-type]
        self.assertEqual([(m, p) for m, p, _ in gh.writes], [("POST", f"{self.ISSUES}/12/comments"), ("PATCH", f"{self.ISSUES}/12")])
        self.assertEqual(gh.writes[1][2]["state"], "closed")

    def test_pull_requests_carrying_the_label_are_not_issues(self) -> None:
        gh = self.gh([{"number": 3, "pull_request": {}}])
        wd.record(gh, self.OK, NOW, "", False)  # type: ignore[arg-type]
        self.assertEqual(gh.writes, [])

    def test_dry_run_writes_nothing(self) -> None:
        for verdict, issues in ((self.FAIL, []), (self.FAIL, [{"number": 12}]), (self.OK, [{"number": 12}])):
            gh = self.gh(issues, fail_writes=True)
            wd.record(gh, verdict, NOW, "", True)  # type: ignore[arg-type]

    def test_a_failed_write_raises(self) -> None:
        for verdict, issues in ((self.FAIL, []), (self.FAIL, [{"number": 12}]), (self.OK, [{"number": 12}])):
            with self.assertRaises(wd.WatchdogError):
                wd.record(self.gh(issues, fail_writes=True), verdict, NOW, "", False)  # type: ignore[arg-type]

    def test_body_marks_a_test_window(self) -> None:
        body = wd.issue_body(wd.Verdict(failed={2: ["x"]}, check2_hours=1), NOW, "")
        self.assertIn("test run: check 2 used a 1 hour window, not the scheduled 7 days", body)
        self.assertNotIn("test run", wd.issue_body(wd.Verdict(failed={2: ["x"]}), NOW, ""))


class MainTest(unittest.TestCase):
    def run_main(self, gh: FakeGitHub, env: dict[str, str] | None = None) -> tuple[int, str]:
        fleet = mock.Mock(fleet=FLEET)
        out = io.StringIO()
        with mock.patch.object(wd, "GitHub", return_value=gh), mock.patch.object(wd.discover_fleet, "discover", return_value=fleet), \
                contextlib.redirect_stdout(out):
            # The fixed time the fixtures are dated around, never the real clock: with the real
            # clock the fixtures age, and every test here would change its answer with the date.
            code = wd.main([], env or {}, NOW)
        return code, out.getvalue()

    def test_healthy_is_zero_and_writes_nothing(self) -> None:
        gh = FakeGitHub(healthy_routes())
        code, out = self.run_main(gh)
        self.assertEqual(code, 0)
        self.assertEqual(gh.writes, [])
        self.assertIn("check 4 (Plugins): passed", out)

    def test_a_failed_check_recorded_is_still_zero(self) -> None:
        gh = FakeGitHub(healthy_routes(**{f"{BASE}/b-tap/pulls": [], f"{BASE}/{wd.HOST}/labels/": {}}))
        code, out = self.run_main(gh)
        self.assertEqual(code, 0)
        self.assertEqual(len(gh.writes), 1)
        self.assertIn("check 4 (Plugins): FAILED", out)

    def test_a_failed_issue_write_is_loud(self) -> None:
        gh = FakeGitHub(healthy_routes(**{f"{BASE}/b-tap/pulls": [], f"{BASE}/{wd.HOST}/labels/": {}}), fail_writes=True)
        code, out = self.run_main(gh)
        self.assertEqual(code, 1)
        self.assertIn("::error::Renovate watchdog could not finish", out)

    def test_a_failed_read_is_loud(self) -> None:
        gh = FakeGitHub(healthy_routes(**{f"{BASE}/tap/commits": wd.WatchdogError("GET: HTTP 500")}))
        code, out = self.run_main(gh)
        self.assertEqual(code, 1)
        self.assertIn("::error::", out)

    def test_failed_discovery_is_loud(self) -> None:
        out = io.StringIO()
        with mock.patch.object(wd, "GitHub", return_value=FakeGitHub(healthy_routes())), \
                mock.patch.object(wd.discover_fleet, "discover", side_effect=wd.discover_fleet.DiscoveryError("no list")), \
                contextlib.redirect_stdout(out):
            self.assertEqual(wd.main([], {}, NOW), 1)
        self.assertIn("fleet discovery", out.getvalue())

    def test_a_scheduled_run_cannot_shorten_the_window(self) -> None:
        routes = healthy_routes(**{f"{BASE}/tap/pulls?state=open": [], f"{BASE}/tap/commits": [commit(days=2)],
                                   f"{BASE}/tap/git/matching-refs/heads/renovate/": [], f"{BASE}/{wd.HOST}/labels/": {}})
        code, out = self.run_main(FakeGitHub(routes), {"GITHUB_EVENT_NAME": "schedule", "CHECK2_WINDOW_HOURS": "1"})
        self.assertIn("check 2 (Produced (tap)): passed", out)
        code, out = self.run_main(FakeGitHub(routes), {"GITHUB_EVENT_NAME": "workflow_dispatch", "CHECK2_WINDOW_HOURS": "1"})
        self.assertEqual(code, 0)
        self.assertIn("check 2 (Produced (tap)): FAILED", out)


class RequestTest(unittest.TestCase):
    def test_a_url_off_the_api_is_refused_before_any_network_call(self) -> None:
        gh = wd.GitHub("t")
        with mock.patch.object(wd.urllib.request, "urlopen") as opened:
            for url in ("file:///etc/passwd", "http://api.github.com/x", "https://api.github.com.example.invalid/x", "https://api.github.com"):
                with self.assertRaises(wd.WatchdogError):
                    gh._request("GET", url)
            opened.assert_not_called()


class LinkTest(unittest.TestCase):
    def test_next(self) -> None:
        header = '<https://api.github.com/x?page=2>; rel="next", <https://api.github.com/x?page=9>; rel="last"'
        self.assertEqual(wd.next_link(header), "https://api.github.com/x?page=2")

    def test_last_page(self) -> None:
        self.assertEqual(wd.next_link('<https://api.github.com/x?page=1>; rel="prev"'), "")
        self.assertEqual(wd.next_link(""), "")

    def test_a_next_link_off_the_api_is_refused(self) -> None:
        with self.assertRaises(wd.WatchdogError):
            wd.next_link('<https://example.invalid/x>; rel="next"')


if __name__ == "__main__":
    unittest.main()
