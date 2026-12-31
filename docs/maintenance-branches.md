# Maintenance branches

How a fleet repository ships a patch release for a minor line that `main` has already moved past
(for example 0.14.9 after 0.15.0 is out). One way, for every repository.

## The branch

- Name: `release-X.Y.x`, for example `release-0.14.x`. Literally `.x`; one branch per minor line.
- Cut it at the newest `vX.Y.*` tag, the line's last release:

  ```
  git push origin refs/tags/v0.14.8^{commit}:refs/heads/release-0.14.x
  ```

- It is long-lived. Nothing merges it back into `main`, and it is never rebased.

The tools accept only this name shape (`^release-[0-9]+\.[0-9]+\.x$`); any other value is refused.

## Getting a fix onto it

Every fix is **two pull requests**, one per branch, each reviewed and each run through CI on its
own:

- **main first (the default):** merge the fix into `main`, then open a second PR into
  `release-X.Y.x` that cherry-picks it (`git cherry-pick -x <sha>`).
- **maintenance branch first** (the fix is urgent there, or the code no longer exists on `main`):
  merge it into `release-X.Y.x`, then open a forward-port PR into `main`. If `main` does not need
  it, say so in the first PR instead of opening the second.

Never push a fix to either branch directly, and never let one PR stand for both. Use a
conventional-commit title (`fix: ...`) on the maintenance PR: release-please builds the patch
release from those commits.

## CI coverage

A fleet repository's `ci.yml` runs on every `pull_request` with no branch filter, so a PR into
`release-X.Y.x` runs the branch's own `ci.yml`, as it stood at that minor. Its `push` trigger is
`main` only, so a merge into the maintenance branch starts no push run; the PR's run is the
check. The AI review runs on those PRs as on any other. The tag-push workflows (`release-sbom.yml`)
run on any `v*` tag, whichever branch it is on.

Check a repository once when its first maintenance branch is cut: if its `ci.yml` filters
`pull_request` by branch, add `release-*.*.x` there first.

## Ruleset coverage

A maintenance branch needs the same rules as `main`. The org branch rulesets
(`protect-default-branches`, `org-require-pr`, `copilot-review-floor`) apply to default branches,
so a new `release-X.Y.x` starts with **no rules at all**: it can be pushed to directly,
force-pushed and deleted.

The change, made once by an org owner, in each of those three rulesets: add this pattern to the
branch targeting's include list.

```
refs/heads/release-[0-9]*.[0-9]*.x
```

**Never `release-*`.** release-please's own branches are named `release-please--branches--...`,
which `release-*` matches. Requiring a pull request, or blocking force pushes and deletion, on
those branches stops the App from pushing and rewriting its release branch, and that breaks the
release lane for every repository (README, "What the rulesets must keep true"). The pattern above
needs a digit straight after `release-`, so it cannot match them.

Check afterwards (reading a repository's effective rules needs no org scope):

```
# the maintenance branch: expect the same rule types as main
gh api repos/unified-systems-com/<repo>/rules/branches/release-X.Y.x --jq '.[].type' | sort
gh api repos/unified-systems-com/<repo>/rules/branches/main          --jq '.[].type' | sort
# a release-please branch: expect nothing new (compare with before the change)
gh api repos/unified-systems-com/<repo>/rules/branches/<a release-please--... branch> --jq '.[].type'
```

Until the rulesets carry the pattern, a maintenance branch is protected only by convention, and
**nothing is released from it**: a `target_branch` run, and both hand scripts with
`--target-branch`, first read the rules in effect on the default branch and on the maintenance
branch and refuse, naming what is missing, unless every rule on the default branch is also on
the maintenance branch **from the same ruleset** (the rule type and the ruleset id both match). A
failed read refuses too. Matching the ruleset, not only the rule type, is what makes the
parameters the same: a separate, weaker rule of the same type on the maintenance branch does not
pass. A default branch that reports no rules at all refuses as well, since there is nothing to
compare against. The check sees rulesets only: legacy branch protection is not reported by the
rules API and does not count, and the fleet uses rulesets. A repository whose default branch is also covered by a ruleset of its own must extend that
ruleset to the maintenance branch as well. So the ruleset change comes first, before the first
fix is merged into the branch.

## App checks that have to be told about the branch

Some checks on a pull request come from an outside app with its own list of branches, not from a
workflow in the repository. A ruleset does not reach those: the app has to be told about the
maintenance branch separately, or its check on a PR into that branch never gives a verdict.

Do this after the ruleset change and before the first fix is merged into the branch. Each entry
says how far it has been confirmed; neither has been checked against the vendor's own
documentation.

- **Codacy. Confirmed on the first maintenance branch.** Codacy analyses only the branches
  enabled in its repository settings. Until `release-X.Y.x` is enabled there, "Codacy Static Code
  Analysis" on a PR into it completes as `action_required` with no results, while the same change
  into `main` gets a normal verdict.
  Step: in Codacy, open the repository's Settings, Branches, and enable `release-X.Y.x`. A PR
  opened after that gets a normal verdict. A PR opened **before** it keeps the empty result,
  and closing and reopening it did not refresh that within ten minutes when tried. Replacing it
  with a new PR from the same commits got a verdict at once, so do that. Do not merge a fix on an
  empty Codacy result.
- **CodeQL (default setup). Open: no step known yet.** Observed: PRs into the maintenance branch
  get no "Analyze" or "CodeQL" checks and no CodeQL analysis, though PRs into `main` get them,
  **and adding the branch to the org rulesets did not change that**: PRs opened after the ruleset
  change still got none. SonarCloud still analyses those PRs. Pushes to
  the branch were not scanned either: after the first fixes and the release PR merged there was
  no CodeQL analysis on `refs/heads/release-X.Y.x` and no CodeQL run for the branch. So default
  setup covers neither side of a maintenance branch.
  No ruleset requires a CodeQL check on either branch, so its absence blocks nothing by itself.
  That makes a missing CodeQL check on a maintenance PR **a known gap, not a pass**: name it in
  the PR, and the owner decides, each time, whether that fix merges without it. For the first
  maintenance branch the owner chose to merge, because the fixes were the same code that had
  already passed CodeQL on `main`; a fix that exists only on the maintenance line has no such
  cover. No step is known yet that turns the PR check on. The candidates, untried, are a classic
  branch protection rule on the branch, or CodeQL advanced setup with the branch named in its
  workflow; choosing one is tracked as housekeeping.

Seen working without any step: the repository's own workflows (CI, AI review capture) and
SonarCloud, which analysed PRs into the maintenance branch as it does for `main`.

Check any PR into the branch against a recent PR into `main`; the two lists should match:

```
gh pr checks <number> -R unified-systems-com/<repo>
```

## Releasing from it

release-please runs for a maintenance branch only when asked; the hourly run covers default
branches only.

```
gh workflow run release-please.yml -R unified-systems-com/org-bots \
  -f only=<repo> -f target_branch=release-X.Y.x
```

0. Once per branch: the ruleset change ("Ruleset coverage"), then the app checks ("App checks
   that have to be told about the branch").
1. Merge the fix PRs into `release-X.Y.x`.
2. Dispatch as above. release-please reads its config and manifest **from that branch** and opens
   the release PR into it (`chore(release-X.Y.x): release X.Y.Z`), and the run refreshes that PR's
   boot-record digests. A release PR for `main` open at the same time is left alone: each run
   handles only the release PR into its own branch.
3. Review and merge the release PR.
4. Dispatch again. The run tags the merge commit `vX.Y.Z` and publishes the GitHub Release.

This path has run end to end once, on the first maintenance branch: step 2 opened the release PR
into the branch, step 4 tagged and published it, and the run's log shows GitHub had moved the
"Latest" badge to the maintenance release and the run put it back (see below).

There is no backstop here: step 4 does not happen until someone dispatches. A changed set of
fixes after step 2 also needs a new dispatch to refresh the release PR.

`target_branch` needs `only=<one repository>`, the branch must exist, and it must carry the
default branch's rules ("Ruleset coverage"); otherwise the run is refused. Leaving it empty is an ordinary default-branch run.

By hand, when the App lane is unavailable, the same option on both scripts:

```
scripts/run-as-maintainer.sh <repo> release --target-branch release-X.Y.x [--yes]
scripts/cut-release.sh <repo> --target-branch release-X.Y.x [--yes]
```

## What follows from a tag that is not on `main`

- **The "Latest" badge stays where it was.** GitHub marks a newly published release as Latest,
  and release-please does not say otherwise. A `target_branch` run (and `cut-release.sh
  --target-branch`) reads the repository's latest release before tagging and puts the badge back
  if the maintenance release took it (seen on the first maintenance release: it did take it, and
  the run put it back). If that fails the run goes red and says so; fix it with
  `gh release edit <tag> -R unified-systems-com/<repo> --latest`.
- **Bot-run approval holds pins to it.** `scripts/approve_bot_runs.py` approves a pinned commit of
  one of our repositories only when it is on that repository's default branch (README, "Approving
  the bot's runs", check 7). A maintenance release's commit is not, so a bot PR that pins one is
  left for a human look. That is the safe direction and is not changed.
- **Renovate does not serve the branch.** It opens no dependency PRs into `release-X.Y.x`;
  whatever the line needs is cherry-picked like any other fix.
