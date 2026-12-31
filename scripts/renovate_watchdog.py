#!/usr/bin/env python3
"""The Renovate watchdog: says so, in one issue, when Renovate has stopped producing.

    scripts/renovate_watchdog.py [--dry-run]

Renovate can stop producing while its scheduled run stays green: twice a leftover branch of a
merged pull request froze tap's lock file maintenance for weeks and nothing went red. This
script looks at what Renovate produced, not at whether it exited 0. It uses plain GitHub API
reads and no model. `.github/workflows/renovate-watchdog.yml` runs it daily.

The four checks (the numbers are the owner's ruling of 2026-12-29; do not change them here
without a new one):

  1. Ran. The newest completed *scheduled* run of this repository's `renovate` workflow
     concluded `success` and started within the last 26 hours.
  2. Produced (tap). Either an open tap pull request by the Renovate App titled
     "chore(deps): lock file maintenance" exists, or `uv.lock` on tap's `main` has a commit
     within the last 7 days.
  3. No lingering branch. No `renovate/*` branch in tap is left without an open pull request
     of its own (its pull request merged or closed, or it never had one). A pull request from
     a fork does not count, whatever its branch is called.
  4. Plugins. Every repository in the fleet (scripts/discover_fleet.py, the list Renovate runs
     on; tap is check 2's) has a pull request by the Renovate App created or updated within
     the last 14 days.

What it writes: ONE issue in this repository, labelled `renovate-watchdog`. When a check fails
the issue is opened, or the open one's body is replaced in place; there is never one issue per
day. It lists the failed checks with their evidence: run URL, ages, repository names. When
every check passes again the open issue gets one comment and is closed.

Exit status: 0 when the verdict was reached and recorded, whatever the verdict (the issue is
the signal). 1 when the watchdog itself could not finish: any read that failed, any issue or
label write that failed. A failed read is never counted as a passed check.

Check 2's window can be shortened for a test, through CHECK2_WINDOW_HOURS, and ONLY when
GITHUB_EVENT_NAME is `workflow_dispatch`. A scheduled run ignores the variable.

Credential: GITHUB_TOKEN (or GH_TOKEN). Every repository read here is public; the only writes
are issues and one label in this repository.

Only the Python standard library is used.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator

# `python3 -I` does not put this directory on sys.path.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import discover_fleet  # noqa: E402

ORG = discover_fleet.ORG
HOST = "org-bots"
TAP = "tap"
TAP_BRANCH = "main"
BOT = "tap-renovate[bot]"
RENOVATE_WORKFLOW = "renovate.yml"
LOCK_FILE = "uv.lock"
LOCK_PR_TITLE = "chore(deps): lock file maintenance"
BRANCH_PREFIX = "renovate/"

# The owner's ruling, 2026-12-29.
RAN_WITHIN_HOURS = 26
LOCK_WITHIN_HOURS = 7 * 24
FLEET_WITHIN_HOURS = 14 * 24

LABEL = "renovate-watchdog"
LABEL_COLOR = "b60205"
LABEL_DESCRIPTION = "Opened and closed by the Renovate watchdog workflow"
ISSUE_TITLE = "Renovate watchdog: checks failing"

API = "https://api.github.com"
PER_PAGE = 100
HTTP_TIMEOUT_SECONDS = 30  # the same socket timeout as discover_fleet.py

CHECK_NAMES = {
    1: "Ran",
    2: "Produced (tap)",
    3: "No lingering branch",
    4: "Plugins",
}


class WatchdogError(Exception):
    """The watchdog could not finish: a read or a write failed."""


class NotFound(WatchdogError):
    pass


# --------------------------------------------------------------------------- GitHub access


class GitHub:
    """The GitHub REST API. Tests replace this with a fake of the same four methods."""

    def __init__(self, token: str | None) -> None:
        self._token = token

    def _request(self, method: str, url: str, body: Any = None) -> tuple[Any, str]:
        # Every call goes to the GitHub API over https and nowhere else, whatever built the URL.
        if not url.startswith(API + "/"):
            raise WatchdogError("refusing a request outside https://api.github.com/")
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        })
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if self._token:
            req.add_header("Authorization", f"Bearer {self._token}")
        what = f"{method} {url.removeprefix(API)}"
        try:
            # nosec B310: the URL was checked above to start with https://api.github.com/.
            with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_SECONDS) as resp:  # noqa: S310  # nosec B310
                return json.load(resp), resp.headers.get("Link", "")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise NotFound(f"{what}: 404") from e
            raise WatchdogError(f"{what}: HTTP {e.code}") from e
        except (OSError, ValueError) as e:
            raise WatchdogError(f"{what}: {e}") from e

    def get(self, path: str) -> Any:
        return self._request("GET", API + path)[0]

    def pages(self, path: str) -> Iterator[Any]:
        """Each item of a list endpoint, every page, fetched as the caller reads."""
        url = API + path
        while url:
            items, link = self._request("GET", url)
            if not isinstance(items, list):
                raise WatchdogError(f"GET {url.removeprefix(API)}: expected a list")
            yield from items
            url = next_link(link)

    def post(self, path: str, body: Any) -> Any:
        return self._request("POST", API + path, body)[0]

    def patch(self, path: str, body: Any) -> Any:
        return self._request("PATCH", API + path, body)[0]


def next_link(header: str) -> str:
    """The rel="next" URL of a Link header, or "" when this is the last page."""
    for part in header.split(","):
        m = re.match(r'\s*<([^>]+)>\s*;.*\brel="next"', part)
        if m:
            url = m.group(1)
            if not url.startswith(API + "/"):
                raise WatchdogError("a Link header points outside the GitHub API")
            return url
    return ""


# --------------------------------------------------------------------------- time


def parse_time(value: Any, what: str) -> datetime:
    if not isinstance(value, str):
        raise WatchdogError(f"{what}: no timestamp")
    try:
        when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as e:
        raise WatchdogError(f"{what}: unreadable timestamp {value[:40]!r}") from e
    if when.tzinfo is None:
        raise WatchdogError(f"{what}: timestamp has no zone")
    return when


def age_text(age: timedelta) -> str:
    """An age for a reader: hours below two days, days above."""
    hours = age.total_seconds() / 3600
    if hours < 48:
        return f"{hours:.1f} hours"
    return f"{hours / 24:.1f} days"


def window_text(hours: int) -> str:
    if hours % 24 == 0 and hours >= 48:
        return f"{hours // 24} days"
    return f"{hours} hours"


def own_head(pr: dict[str, Any]) -> str:
    """The branch a pull request comes from when that branch is in tap itself, else "". A pull
    request from a fork can carry any branch name, so it never stands for one of tap's."""
    head = pr.get("head")
    repo = head.get("repo") if isinstance(head, dict) else None
    full_name = repo.get("full_name") if isinstance(repo, dict) else None
    ref = head.get("ref") if isinstance(head, dict) else None
    if not isinstance(full_name, str) or not isinstance(ref, str):
        return ""
    return ref if full_name.lower() == f"{ORG}/{TAP}".lower() else ""


def open_own_heads(prs: list[dict[str, Any]]) -> set[str]:
    return {own_head(pr) for pr in prs if pr.get("state") == "open"} - {""}


def _login(item: dict[str, Any]) -> str:
    user = item.get("user")
    login = user.get("login") if isinstance(user, dict) else None
    return login if isinstance(login, str) else ""


# --------------------------------------------------------------------------- the checks
#
# Each check takes what was read and returns its evidence lines: empty means it passed.


def check_ran(run: dict[str, Any] | None, now: datetime) -> list[str]:
    """Check 1. `run` is the newest completed scheduled run of the renovate workflow."""
    if run is None:
        return [f"No completed scheduled run of the `{RENOVATE_WORKFLOW}` workflow exists."]
    url = str(run.get("html_url", ""))
    conclusion = str(run.get("conclusion"))
    age = now - parse_time(run.get("run_started_at"), "renovate run")
    out = []
    if conclusion != "success":
        out.append(f"The last scheduled run concluded `{conclusion}`, started {age_text(age)} ago: {url}")
    if age > timedelta(hours=RAN_WITHIN_HOURS):
        out.append(f"The last scheduled run started {age_text(age)} ago, over the {RAN_WITHIN_HOURS} hour limit: {url}")
    return out


def lock_prs(open_prs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [pr for pr in open_prs if _login(pr) == BOT and pr.get("title") == LOCK_PR_TITLE]


def check_produced(open_prs: list[dict[str, Any]], lock_commit: dict[str, Any] | None, now: datetime, within_hours: int) -> list[str]:
    """Check 2. `open_prs` are tap's open pull requests, `lock_commit` the newest commit on
    main that touches the lock file."""
    if lock_prs(open_prs):
        return []
    none_open = f"No open {TAP} pull request by `{BOT}` is titled \"{LOCK_PR_TITLE}\""
    if lock_commit is None:
        return [f"{none_open}, and `{LOCK_FILE}` has no commit on {TAP} `{TAP_BRANCH}`."]
    commit = lock_commit.get("commit")
    committer = commit.get("committer") if isinstance(commit, dict) else None
    date = committer.get("date") if isinstance(committer, dict) else None
    age = now - parse_time(date, f"{LOCK_FILE} commit")
    if age <= timedelta(hours=within_hours):
        return []
    return [f"{none_open}, and the last commit to `{LOCK_FILE}` on {TAP} `{TAP_BRANCH}` is {age_text(age)} old, "
            f"over the {window_text(within_hours)} limit."]


def check_lingering(branches: list[str], open_prs: list[dict[str, Any]], prs_by_branch: dict[str, list[dict[str, Any]]]) -> list[str]:
    """Check 3. `branches` are tap's renovate/* branch names; `prs_by_branch` holds every pull
    request (any state) of each branch that has no open one."""
    open_heads = open_own_heads(open_prs)
    out = []
    for branch in sorted(branches):
        if branch in open_heads:
            continue
        # Only tap's own pull requests of this branch: a fork's neither covers it nor explains it.
        prs = [pr for pr in prs_by_branch.get(branch, []) if own_head(pr) == branch]
        if any(pr.get("state") == "open" for pr in prs):
            continue
        if prs:
            ends = ", ".join(f"#{pr.get('number')} {'merged' if pr.get('merged_at') else 'closed'}" for pr in prs)
            out.append(f"`{branch}` in {TAP} still exists and its pull request is not open ({ends}).")
        else:
            out.append(f"`{branch}` in {TAP} exists and has no pull request.")
    return out


def check_plugins(last_bot_pr: dict[str, dict[str, Any] | None], now: datetime) -> list[str]:
    """Check 4. `last_bot_pr` maps each fleet repository to its most recently updated pull
    request by the Renovate App, or None when it has none."""
    out = []
    for name in sorted(last_bot_pr):
        pr = last_bot_pr[name]
        if pr is None:
            out.append(f"{name}: no pull request by `{BOT}` at all.")
            continue
        age = now - parse_time(pr.get("updated_at"), f"{name} pull request")
        if age > timedelta(hours=FLEET_WITHIN_HOURS):
            out.append(f"{name}: the last pull request by `{BOT}` (#{pr.get('number')}) was updated {age_text(age)} ago, "
                       f"over the {window_text(FLEET_WITHIN_HOURS)} limit.")
    return out


# --------------------------------------------------------------------------- reading


def read_last_scheduled_run(gh: GitHub) -> dict[str, Any] | None:
    got = gh.get(f"/repos/{ORG}/{HOST}/actions/workflows/{RENOVATE_WORKFLOW}/runs?event=schedule&status=completed&per_page=1")
    runs = got.get("workflow_runs") if isinstance(got, dict) else None
    if not isinstance(runs, list):
        raise WatchdogError("the renovate workflow's run list is not a list")
    return runs[0] if runs else None


def read_open_prs(gh: GitHub, repo: str) -> list[dict[str, Any]]:
    return list(gh.pages(f"/repos/{ORG}/{repo}/pulls?state=open&per_page={PER_PAGE}"))


def read_lock_commit(gh: GitHub) -> dict[str, Any] | None:
    got = gh.get(f"/repos/{ORG}/{TAP}/commits?sha={TAP_BRANCH}&path={LOCK_FILE}&per_page=1")
    if not isinstance(got, list):
        raise WatchdogError(f"the {LOCK_FILE} commit list is not a list")
    return got[0] if got else None


def read_branches(gh: GitHub) -> list[str]:
    out = []
    for ref in gh.pages(f"/repos/{ORG}/{TAP}/git/matching-refs/heads/{BRANCH_PREFIX}?per_page={PER_PAGE}"):
        name = ref.get("ref") if isinstance(ref, dict) else None
        if not isinstance(name, str) or not name.startswith("refs/heads/" + BRANCH_PREFIX):
            raise WatchdogError("an unexpected entry in tap's renovate branch list")
        out.append(name.removeprefix("refs/heads/"))
    return out


def read_branch_prs(gh: GitHub, branch: str) -> list[dict[str, Any]]:
    head = urllib.parse.quote(f"{ORG}:{branch}", safe="")
    return list(gh.pages(f"/repos/{ORG}/{TAP}/pulls?state=all&head={head}&per_page={PER_PAGE}"))


def read_last_bot_pr(gh: GitHub, repo: str) -> dict[str, Any] | None:
    """The repository's most recently updated pull request by the Renovate App. The list comes
    most recently updated first, so the first one by the App is the answer."""
    for pr in gh.pages(f"/repos/{ORG}/{repo}/pulls?state=all&sort=updated&direction=desc&per_page={PER_PAGE}"):
        if isinstance(pr, dict) and _login(pr) == BOT:
            return pr
    return None


@dataclass
class Verdict:
    """What each check found. `failed` maps a check number to its evidence lines."""
    failed: dict[int, list[str]] = field(default_factory=dict)
    check2_hours: int = LOCK_WITHIN_HOURS

    @property
    def ok(self) -> bool:
        return not self.failed


def run_checks(gh: GitHub, fleet: tuple[str, ...], now: datetime, check2_hours: int) -> Verdict:
    open_prs = read_open_prs(gh, TAP)
    open_heads = open_own_heads(open_prs)
    branches = read_branches(gh)
    prs_by_branch = {b: read_branch_prs(gh, b) for b in branches if b not in open_heads}
    results = {
        1: check_ran(read_last_scheduled_run(gh), now),
        2: check_produced(open_prs, read_lock_commit(gh), now, check2_hours),
        3: check_lingering(branches, open_prs, prs_by_branch),
        4: check_plugins({name: read_last_bot_pr(gh, name) for name in fleet}, now),
    }
    return Verdict(failed={n: lines for n, lines in results.items() if lines}, check2_hours=check2_hours)


# --------------------------------------------------------------------------- the one issue


def check2_window(env: dict[str, str]) -> int:
    """Check 2's window in hours. Only a dispatch may shorten it; a schedule never reads it."""
    if env.get("GITHUB_EVENT_NAME") != "workflow_dispatch":
        return LOCK_WITHIN_HOURS
    raw = env.get("CHECK2_WINDOW_HOURS", "").strip()
    if not raw:
        return LOCK_WITHIN_HOURS
    if not re.fullmatch(r"[0-9]{1,6}", raw):
        raise WatchdogError("CHECK2_WINDOW_HOURS must be a whole number of hours")
    hours = int(raw)
    # Shorten only: a longer window could pass a stale lock file and close a real alert.
    if hours > LOCK_WITHIN_HOURS:
        raise WatchdogError(f"CHECK2_WINDOW_HOURS can only shorten the window: at most {LOCK_WITHIN_HOURS}")
    return hours


def run_url(env: dict[str, str]) -> str:
    server, repo, run = env.get("GITHUB_SERVER_URL"), env.get("GITHUB_REPOSITORY"), env.get("GITHUB_RUN_ID")
    return f"{server}/{repo}/actions/runs/{run}" if server and repo and run else ""


def stamp(now: datetime) -> str:
    return now.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def issue_body(verdict: Verdict, now: datetime, url: str) -> str:
    count = len(verdict.failed)
    lines = [
        f"The Renovate watchdog found {count} failed check{'' if count == 1 else 's'} at {stamp(now)}.",
        "",
        "Each daily run replaces this text. The issue closes itself when every check passes.",
    ]
    for number, evidence in sorted(verdict.failed.items()):
        lines += ["", f"### Check {number}: {CHECK_NAMES[number]}", ""]
        lines += [f"- {line}" for line in evidence]
    passing = [f"{n} ({CHECK_NAMES[n]})" for n in sorted(CHECK_NAMES) if n not in verdict.failed]
    if passing:
        lines += ["", f"Passing: {', '.join(passing)}."]
    if verdict.check2_hours != LOCK_WITHIN_HOURS:
        lines += ["", f"This was a test run: check 2 used a {verdict.check2_hours} hour window, not the scheduled {window_text(LOCK_WITHIN_HOURS)}."]
    if url:
        lines += ["", f"Watchdog run: {url}"]
    return "\n".join(lines) + "\n"


def open_issues(gh: GitHub) -> list[dict[str, Any]]:
    """This repository's open watchdog issues, oldest first. Normally none or one."""
    label = urllib.parse.quote(LABEL, safe="")
    found = [i for i in gh.pages(f"/repos/{ORG}/{HOST}/issues?state=open&labels={label}&per_page={PER_PAGE}")
             if isinstance(i, dict) and "pull_request" not in i and isinstance(i.get("number"), int)]
    return sorted(found, key=lambda i: i["number"])


def ensure_label(gh: GitHub) -> None:
    try:
        gh.get(f"/repos/{ORG}/{HOST}/labels/{urllib.parse.quote(LABEL, safe='')}")
    except NotFound:
        gh.post(f"/repos/{ORG}/{HOST}/labels", {"name": LABEL, "color": LABEL_COLOR, "description": LABEL_DESCRIPTION})


def record(gh: GitHub, verdict: Verdict, now: datetime, url: str, dry_run: bool) -> str:
    """Bring the one issue in line with the verdict. Returns what was done, for the log."""
    issues = open_issues(gh)
    if verdict.ok:
        if not issues:
            return "every check passes; no issue is open; nothing to write"
        numbers = ", ".join(f"#{i['number']}" for i in issues)
        if dry_run:
            return f"every check passes; would comment on and close {numbers}"
        for issue in issues:
            gh.post(f"/repos/{ORG}/{HOST}/issues/{issue['number']}/comments", {"body": f"Every check passes as of {stamp(now)}. Closing."
                                                                                + (f"\n\nWatchdog run: {url}" if url else "")})
            gh.patch(f"/repos/{ORG}/{HOST}/issues/{issue['number']}", {"state": "closed", "state_reason": "completed"})
        return f"every check passes; closed {numbers}"
    body = issue_body(verdict, now, url)
    if issues:
        number = issues[0]["number"]
        if dry_run:
            return f"would replace the text of #{number}"
        gh.patch(f"/repos/{ORG}/{HOST}/issues/{number}", {"title": ISSUE_TITLE, "body": body})
        return f"replaced the text of #{number}"
    if dry_run:
        return "would open a new issue"
    ensure_label(gh)
    made = gh.post(f"/repos/{ORG}/{HOST}/issues", {"title": ISSUE_TITLE, "body": body, "labels": [LABEL]})
    return f"opened #{made.get('number') if isinstance(made, dict) else '?'}"


# --------------------------------------------------------------------------- main


def main(argv: list[str] | None = None, env: dict[str, str] | None = None, now: datetime | None = None) -> int:
    # `now` is for the tests, which pass a fixed time; a real run leaves it out and reads the clock.
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="read and decide, print the issue text, write nothing")
    args = ap.parse_args(argv)
    env = dict(os.environ) if env is None else env
    gh = GitHub(env.get("GITHUB_TOKEN") or env.get("GH_TOKEN"))
    now = datetime.now(timezone.utc) if now is None else now
    try:
        hours = check2_window(env)
        try:
            fleet = discover_fleet.discover(discover_fleet.http_page).fleet
        except discover_fleet.DiscoveryError as e:
            raise WatchdogError(f"fleet discovery: {e}") from e
        verdict = run_checks(gh, fleet, now, hours)
        for number in sorted(CHECK_NAMES):
            state = "FAILED" if number in verdict.failed else "passed"
            print(f"check {number} ({CHECK_NAMES[number]}): {state}")
            for line in verdict.failed.get(number, []):
                print(f"    {line}")
        if args.dry_run and not verdict.ok:
            print("---- issue text ----")
            print(issue_body(verdict, now, run_url(env)), end="")
            print("--------------------")
        print(record(gh, verdict, now, run_url(env), args.dry_run))
    except WatchdogError as e:
        # Loud: the run goes red, and the annotation says why.
        print(f"::error::Renovate watchdog could not finish: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
