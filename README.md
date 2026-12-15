# org-bots

This repository runs the unified-systems-com organisation's two bots from one small place.
Both run as GitHub Apps (`tap-renovate` and `tap-release-please`), and each App's private key is a
credential here that can write to org repositories, scoped per run as described below:

| Bot | Runs as | Where | Does |
| --- | --- | --- | --- |
| Renovate | the `tap-renovate` GitHub App (a short-lived token per run) | `.github/workflows/renovate.yml` | Opens dependency-update PRs from `renovate/*` branches in the repository itself |
| release-please | the `tap-release-please` GitHub App (a short-lived token per run) | `.github/workflows/release-please.yml` | Opens and refreshes each repository's release PR in the repository itself, and tags and publishes the release once a human has merged that PR |
| release-please, by hand (optional) | the maintainer, with their own `gh` login | `scripts/run-as-maintainer.sh`, `scripts/cut-release.sh` | The same two steps for any one repository, tap included, by hand: when the App lane is unavailable or a run fails, or when you would rather not wait for the next run (see "Cutting a release") |

The repository is **public** (since 2026-09-28). Nothing here is secret, and the controls are
designed to hold with the design known, not to depend on it being hidden. Merges to `main` need
one approving review from a code owner other than the author, including of the latest push (the
org ruleset `org-bots-two-person`, no bypass), and the `bots` environment, which holds the bots'
keys, admits runs from `main` only, with no required reviewer and admin bypass off (its one
protection rule is that deployment branch policy; checked 2026-12-15). A run reaches the keys
only from a workflow already merged to `main`. No workflow here runs
on `pull_request`, so a fork's PR can trigger only GitHub's read-only CodeQL scan.

## What is in it

| Path | What it is |
| --- | --- |
| `.github/workflows/renovate.yml` | Renovate as the `tap-renovate` App. Nightly (07:15 UTC) over the whole fleet: tap plus every discovered repository. By dispatch: the same (`fleet`, the default), or one repository (`only`) |
| `renovate/global.js` | Renovate's global config: tap (named) plus the discovered repositories, the bot identity (from environment variables), no onboarding, no dashboard. PR limits are Renovate's defaults |
| `renovate/preset.js` | The shared repository config every discovered repository gets, including tap's boot-record pin manager, exact pins for plugins' third-party Python dependencies (plugins have no lock file), and the TAP floor (`requires_tap`), which moves when TAP's minor version does and never for a patch |
| `renovate/boot-records/` | The digest refresh Renovate runs after bumping an in-package boot record: `refresh.py`, tap's `tap.boot_records` vendored at a pinned commit (`tap/`, `tap-vendor.json`), `vendor.py` to check or move the pin, and its offline tests |
| `.github/workflows/release-please.yml` | release-please as the App, over the discovered repositories and tap: `github-release`, then `release-pr`, then the boot-record digest refresh. Hourly over the whole fleet, tap included; by dispatch, the same (`fleet`, the default) or one repository (`only`) |
| `templates/release-trigger.yml` | The caller a fleet repository carries as `.github/workflows/release-trigger.yml`: on its release PR's merge to `main`, in its `release-trigger` environment, it dispatches `release-please.yml` here for itself, as the `tap-release-trigger` App (see [Release on merge](#release-on-merge)) |
| `scripts/provision-release-trigger.sh` | Creates or converges each fleet repository's `release-trigger` environment (default-branch-only policy, the App key as its secret, the client ID as its variable), as the org owner with their own `gh` login. Dry run by default |
| `scripts/discover_fleet.py` | Which repositories both bots and `approve_bot_runs.py` act on: see [The fleet](#the-fleet) |
| `scripts/cut-release.sh` | `github-release` run by the maintainer, by hand, for one repository. Optional: the App's run tags every merged release PR, tap's included, on its own. Dry run by default |
| `scripts/approve_bot_runs.py` | Approves the old fork bot's PR workflow runs that wait for "Approve and run", by fixed rules. Dry run by default. Not used by the App lane; delete it once nothing needs it |
| `tests/` | Offline tests for `approve_bot_runs.py`, `discover_fleet.py`, `renovate/global.js` and the pep621 and TAP-floor rules of `renovate/preset.js` (fixture JSON, no network; the `global.js` and `preset.js` tests, both in `tests/test_global_js.py`, need `node` and are skipped without it): `python3 -m unittest discover -s tests` |
| `renovate/boot-records/test_refresh.py` | Offline tests for the digest refresh and the vendored pin: `python3 -m unittest discover -s renovate/boot-records` (Python 3.11 or later, for `tomllib`) |
| `release-please/package.json`, `package-lock.json` | Pin the release-please CLI and its whole dependency closure, for CI and for the script |
| `.github/workflows/fleet-conformance.yml` | Nightly repository-scope conformance sweep (`validate_plugin --repo`) over every plugin repository in the org, discovered by name with tap's `tap.plugin_identity`. Read-only `GITHUB_TOKEN`; no App key, no `bots` environment; reports in the job summary and goes red on a failed check. A repository with no `pyproject.toml` (specs-only: no package yet) is skipped and listed as SPECS ONLY rather than failing |
| `.github/CODEOWNERS` | Every path needs the owner's review |

## The fleet

Both bots, and `scripts/approve_bot_runs.py`, act on the same set of repositories, and no file
lists them. `scripts/discover_fleet.py` finds them each time:

- every repository in `GET /orgs/unified-systems-com/repos` whose owner is `unified-systems-com`
  (checked per entry: a topic is a global string, so the owner is checked, not assumed from the
  URL), that carries the `tap-plugin` topic, and is neither archived nor disabled;
- plus `tap`, which is named rather than discovered (it is the host, and keeps its own
  `renovate.json5`), whether or not it carries the topic.

It refuses to answer (and the run stops) when no repository carries the topic, when a tagged
repository's name is not a plain name, or when `org-bots` itself carries the topic. The org's
repository list is public, so the workflows' `discover` job holds only its read-only
`GITHUB_TOKEN`, and runs before, and apart from, the job that holds the bot's token.

`org-bots` is refused because it holds the bots' keys: neither bot may hold a write token to the
repository that configures it, nor open PRs against it. So this repository's own dependencies
(the pinned release-please closure, the SHA-pinned actions) are kept by **Dependabot**
(`.github/dependabot.yml`), the one updater that runs on GitHub's side with no credential of
ours, and the rest of the org runs Renovate. Its PRs are ordinary PRs here: a code owner's
approval, no workflow on `pull_request`, nothing merging on its own.

```sh
scripts/discover_fleet.py        # prints {"core": ["tap"], "fleet": [...]}; the list goes to stderr
```

Renovate's own `autodiscover`/`autodiscoverTopics` cannot do this here: on GitHub, Renovate
autodiscovers from `GET /user/repos`, which lists the repositories the token's user owns or holds
a role on. That is not the fleet: the token is scoped per run to the run's repositories, and
which repositories a run covers is decided by the topic discovery below. The search API is not used either: its index lagged the topic by minutes when it
was first applied.

## How Renovate runs

The `renovate` job runs as the org-owned `tap-renovate` GitHub App, installed on all
repositories in the org. Each run:

1. mints an installation token for ONLY that run's repositories (the whole fleet, or the one a
   dispatch names), with `contents: write`, `pull-requests: write`, `workflows: write` and
   `vulnerability-alerts: read` (so it sees each repository's Dependabot alerts). The `workflows` permission is what lets
   Renovate bump the pinned `uses:` SHAs in `.github/workflows`; release-please does not have it.
   The token lasts an hour and is revoked when the job ends;
2. runs the pinned Renovate image over those repositories. Renovate pushes its `renovate/*` branches to the
   target repository itself and opens the PR from there, authored by `tap-renovate[bot]` (account
   type `Bot`). The repository's own checks run on it without an "Approve and run" step, a human
   reviews, a human merges;
3. after a boot-record bump, runs the digest refresh as Renovate's one allowed post-upgrade command.

The workflow names the same repositories `renovate/global.js` works on, because the token
must be scoped before Renovate starts. `all` and unknown names are refused for `only`; tap is allowed.

Until 2026-11-05 Renovate ran in fork mode as a machine user outside the org. That account was
suspended, and the fork-mode controls (the fork bot's token, its variables, "Approve and run" on
fork PRs, `scripts/approve_bot_runs.py`) are no longer used by this workflow.

## How release-please runs

The `release-please` job runs as the org-owned `tap-release-please` GitHub App, installed on
all repositories in the org. Each run:

1. mints an installation token for ONLY that run's repositories (the whole fleet, or the one a
   dispatch names), with `contents:
   write` and `pull-requests: write` and nothing else (no `workflows`, so it cannot edit a
   workflow file). The token lasts an hour and is revoked when the job ends;
2. per repository, runs `release-please github-release` (tags and publishes a release whose PR a
   human has merged), then `release-please release-pr` (opens or refreshes the one rolling release
   PR), then the boot-record digest refresh. A repository that tags itself declares
   `"skip-github-release": true` at the top level of its `release-please-config.json`, and the run
   skips its `github-release` step by name (the release-please CLI honours the same key, so
   `scripts/cut-release.sh` does not tag it either). tap does, since tap#1683: its own release
   workflow creates the tag and the GitHub Release only after its release gate passes. Absent or
   `false`, the run tags as before; any other value fails that repository. The PR is on a branch in the repository itself,
   labelled `autorelease: pending` by release-please, so the repository's own checks run on it
   without an "Approve and run" step and release-please finds it again by the label.

The App's PRs and commits are authored by `tap-release-please[bot]` (account type `Bot`). A
repository's own checks that exempt bot authors by id need that id (see "tap").

Both Apps are installed on all repositories in the org, so a new repository is covered from the
start. Were a run ever to name a repository outside an installation, the token mint, and so the
whole run, would fail loudly.

## Threat model

**What an attacker wants here:** a credential that can push to, or tag in, org repositories.
There are two here: the private keys of the release-please and Renovate Apps.

**Who holds write:**

| Credential | Held by | Can write to |
| --- | --- | --- |
| `TAP_RELEASE_PLEASE_PRIVATE_KEY` | the `bots` environment of this repository | mints installation tokens for the `tap-release-please` App, which is installed on all repositories in the org; each run's token names only that run's repositories: `contents: write` (branches, tags, releases) and `pull-requests: write`; no `workflows` permission, no administration |
| `TAP_RENOVATE_PRIVATE_KEY` | the `bots` environment of this repository | mints installation tokens for the `tap-renovate` App, which is installed on all repositories in the org; each run's token names only that run's repositories: `contents: write`, `pull-requests: write`, `workflows: write` and `vulnerability-alerts: read`; no administration |
| `TAP_RELEASE_TRIGGER_PRIVATE_KEY` | the `release-trigger` environment of each fleet repository (default branch only; not in this repository) | nothing directly: mints tokens for the `tap-release-trigger` App, installed on THIS repository only, with Actions: write and nothing else. It can make the bots above run on demand, and so write what they write (see "What a stolen App key gets") |
| The maintainer's `gh` login | the maintainer's machine | whatever the maintainer can; used by `cut-release.sh` and `run-as-maintainer.sh` for tap |
| `FORK_BOT_TOKEN` | retired: delete it from the `bots` environment once the App pilot has run clean | the suspended fork bot's own forks |

**Where the key is.** `TAP_RELEASE_PLEASE_PRIVATE_KEY` is a secret of the `bots` **environment**,
never a repository-level secret, and the client ID is the environment variable
`TAP_RELEASE_PLEASE_CLIENT_ID`. The environment's deployment branch policy allows `main` only, so
the key reaches only a workflow already merged to `main`, and getting a workflow onto `main`
takes a PR the code owner reviewed. `TAP_RENOVATE_PRIVATE_KEY` is held the same way, with the
client ID as the variable `TAP_RENOVATE_CLIENT_ID`.

**What can run with the key.** For release-please, the CLI, installed with `npm ci
--ignore-scripts` from a lockfile that pins every package by integrity hash, plus the runner's
`gh`, plus the boot-record digest refresh, `renovate/boot-records/refresh.py`. For Renovate, the
container pinned by image digest and the same refresh as its one post-upgrade command. Every
action is pinned by full commit SHA, and every workflow starts from `permissions: {}` with a
read-only `GITHUB_TOKEN` (`contents: read`, to check this repository out).

**What a stolen App key gets.** The ability to mint tokens for any repository the App is
installed on, until the key is deleted in the App's settings. The release-please key: push
branches, open PRs, and create tags and releases there. The Renovate key: push branches and open
PRs, and, because it holds `workflows: write`, put a change to a workflow file on a branch (not
on `main`). Neither gets `main` or a merge, if the rulesets below hold. The release-trigger key
(readable only by a job in a fleet repository's `release-trigger` environment, which admits that
repository's default branch only, so only by a workflow already merged there) gets Actions: write
on this repository only. That is everything GitHub lists under "Repository permissions for
Actions", and it reaches further than dispatching one workflow:

- **Start the write-capable bots.** It can dispatch any workflow here on `main`: `release-please.yml`
  (`only`, checked against fleet discovery), `renovate.yml` (`only`, the same check, and
  `logLevel`, a choice of `info` or `debug`), `boot-records-check.yml` and
  `fleet-conformance.yml` (no inputs). A dispatched release-please or Renovate run holds its App's
  write token, so the key can cause tags, releases, branches and PRs in fleet repositories. It
  cannot choose what they are: the run does what the reviewed `main` workflow and config would do
  on the next scheduled run, early. `debug` makes Renovate's log (public, since this repository
  is) more verbose.
- **Re-run old runs.** A re-run uses the workflow file of the run's own commit, so it can run an
  older, once-reviewed `main` version of a bot workflow with today's key. A workflow fix that
  narrows what a bot does is not complete until the old runs it fixes are past re-running (GitHub
  allows a re-run for 30 days) or deleted.
- **Approve runs.** It can approve a waiting fork PR run here. The only `pull_request` workflow is
  the unprivileged AI-review capture; approving it lets `ai-review.yml` spend model quota on that
  PR and post its advisory comment.
- **Cancel, delete, disable.** Cancel runs, delete runs, their logs, artifacts and caches, and
  enable or disable a workflow: a stalled or blinded bot lane. GitHub's audit log still records
  each call.
- **Set the OIDC subject template.** No workflow here requests an OIDC token (none grants
  `id-token: write`; checked 2026-12-15, and the repository uses the default subject), so a
  changed template affects no token issued today. If a workflow here ever gains
  `id-token: write` for a cloud trust, this permission lets the key holder change the subject that
  trust matches on, and the trust must then pin an immutable claim (`repository_id`,
  `job_workflow_ref`), not only the subject.

It can also dispatch a workflow on another existing branch here (a PR or Dependabot branch). That
runs the branch's own copy of the workflow, which only someone with push access here (or
Dependabot) wrote, and the `bots` environment admits `main` only, so no App key reaches it. The
org secrets this repository sees (`OPENAI_API_KEY`, `XAI_API_KEY`) are used only by
`ai-review.yml`, which runs on `workflow_run` and cannot be dispatched. It cannot push, tag
or open a PR itself, create a branch, read a secret or variable, or reach any repository but this
one. Revoke it the same way. Revoke: App settings, Credentials, Key pairs: delete the key, generate a new one, and
replace the secret.

**What the rulesets must keep true** (the App relies on them; recheck after changing a ruleset):
the App is not a bypass actor on any branch ruleset, so it cannot push `main`; no branch rule
blocks creating `release-please--*` branches; and the org `tag-protection` ruleset blocks
deleting and updating a tag. Reading the org rulesets needs `admin:org`, so they are checked in
the org's settings, not from here.

**What the bots cannot do.** Neither bot merges anything. Renovate runs with automerge off and
creates no tag. A release happens only when a maintainer merges the release PR in the target
repository, through its own rulesets and checks; the App then tags that merge on its next run.
The tag is the one write a human does not make by hand for a fleet repository.

## Who may change it

- **Code:** anything merged to `main` needs a PR with the code owner's review (`.github/CODEOWNERS`,
  enforced by the org `org-require-pr` ruleset).
- **The App key, the bot token, variables and the `bots` environment:** repository admins only, which in
  practice means the org owner. Keep the admin list to the minimum.

## Cutting a release

**Any repository, tap included:** review and merge its release PR. That is the whole human step.
The next release-please run that covers the repository tags the merge commit and publishes the
GitHub Release, which starts the repository's tag-push workflows (`release-sbom.yml`). To do it now
instead of waiting for the next hourly run:

```sh
gh workflow run release-please.yml -R unified-systems-com/org-bots -f only=github-core-tap
```

The hourly schedule is GitHub's, and it is best-effort: a scheduled run can start late or be
skipped, sometimes for hours ("The `schedule` event can be delayed during periods of high loads
... some queued jobs may be dropped", GitHub's events reference). From 2026-11-26 to 2026-12-15
it started 40 times, not ~460. A repository that carries the caller below needs no dispatch by
hand; for one that does not yet, a dispatch is the usual way to hurry one.

### Release on merge

A fleet repository that carries `templates/release-trigger.yml` (as
`.github/workflows/release-trigger.yml`) starts this repository's release-please run for itself
the moment its release PR is merged, and the hourly run stays as the backstop (Q154 a).

- **The caller** runs on `push` to `main` that moves `.release-please-manifest.json`, in the
  repository's `release-trigger` environment. It first asks GitHub which PR the pushed commit
  merged, and goes on only for a merged PR from a `release-please--*` branch in the repository
  itself still labelled `autorelease: pending`; a hand edit of the manifest dispatches nothing.
  It then mints a token from the `tap-release-trigger` App for org-bots only, with
  `actions: write` only, and runs
  `gh workflow run release-please.yml -R unified-systems-com/org-bots --ref main -f only=<its name>`.
- **The key is in an environment, not an org secret.** Each fleet repository holds it as the
  secret `TAP_RELEASE_TRIGGER_PRIVATE_KEY` of its own `release-trigger` environment, whose
  deployment branch policy admits the default branch only. GitHub matches that policy against
  the run's `GITHUB_REF` ("The deployment branch or tag rule is matched against the `GITHUB_REF`
  of the workflow run"), and "A job that references an environment must follow any protection
  rules for the environment before running or accessing the environment's secrets" (GitHub,
  "Deployments and environments" and "Managing environments for deployment"). So a job from any
  other branch, including one that edits the caller, is refused the environment and never
  receives the key; only a workflow merged to the default branch, through that repository's
  review, can use it. An org secret, by contrast, is readable by any workflow on any branch of a
  selected repository. This is also why the caller runs on `push` and not on `pull_request`
  `closed`: a `pull_request` run's `GITHUB_REF` is `refs/pull/<n>/merge`, which a
  default-branch policy refuses, and admitting `refs/pull/*/merge` would admit every PR.
- **Here,** the dispatch is an ordinary `workflow_dispatch`: `only` is checked against fleet
  discovery as it always was (an unknown name fails the run before any token is minted), and the
  run tags, releases and opens the next release PR for that one repository.
- **A burst of merges loses nothing.** Runs are serialised in the `release-please` group with
  `queue: max`: a run that arrives while another runs waits, in arrival order, up to 100 pending.
  (Without `queue: max`, GitHub keeps one pending run and cancels the older pending one when a
  newer one arrives, so of three quick merges the middle one would wait for the backstop.)
  `cancel-in-progress` stays false.

**Why a second App, and why this shape.** A workflow's `GITHUB_TOKEN` is scoped to its own
repository, so a fleet repository cannot dispatch a workflow here with it; GitHub's answer is "a
GitHub App installation access token or a personal access token instead of `GITHUB_TOKEN`"
(Triggering a workflow from a workflow). Of the ways in:

| Way | Needs on org-bots | Verdict |
| --- | --- | --- |
| `workflow_dispatch` (`POST .../actions/workflows/{id}/dispatches`) | Actions: write | **Chosen.** The narrowest permission that starts a run here, and `only` is already validated |
| `repository_dispatch` (`POST .../dispatches`) | Contents: write | Refused: push access to the repository that holds the bots' keys |
| a reusable workflow (`workflow_call`) | none | Does not help: it runs in the caller's repository, where the release-please key is not, and must not be |
| release-please-action in each repository, on `push` to `main` | none | Refused: with `GITHUB_TOKEN` its tag starts no tag-push workflow (release-please-action README), and with a token it would put a write key in every repository |
| a fine-grained PAT, org-bots only, Actions: write | Actions: write | Works, but is tied to a person and expires; an App is not and its tokens last an hour |

GitHub has no permission narrower than Actions: write on a repository, so the App can do more
than dispatch this one workflow: it can start, re-run, approve, cancel or delete runs of any
workflow here, disable one, and set the OIDC subject template (GitHub's App permission table,
"Repository permissions for Actions"). Starting or re-running a bot's run makes that bot write
to fleet repositories, within what its `main` workflow does. See the threat model for each.

**Cutting by hand (optional).** `scripts/cut-release.sh` makes the same `github-release` call with
your own `gh` login instead of the App's token. Nothing requires it. Reach for it when the App
lane is unavailable (the key is revoked, or the `bots` environment refuses the run), when a run
failed for that repository, or when the merged release PR lacks `autorelease: pending` and you
would rather the script add it than add it yourself. A tag cut by hand and a tag the App makes
are the same tag; whichever runs first wins, and the other finds nothing to release.

1. Merge the repository's release PR (it must carry `autorelease: pending`; the script adds it if
   it does not).
2. Dry run, and read what it would tag:

   ```sh
   scripts/cut-release.sh github-core-tap
   ```

3. Cut it:

   ```sh
   scripts/cut-release.sh github-core-tap --yes
   ```

   It labels the merged release PR if needed, dry-runs again and refuses unless the tag matches
   the repository's `.release-please-manifest.json`, runs `release-please github-release` with
   your `gh auth token`, then confirms the tag, checks the PR was relabelled
   `autorelease: tagged`, and lists the target's `release-sbom.yml` runs, which the tag push
   starts.

The CLI runs in a disposable `node:22-slim` container (pinned by digest) from this repository's
lockfile. Your token reaches the container only as an environment variable. The script never
writes it to disk and never prints it.

## Running a bot by hand

`scripts/run-as-maintainer.sh <repo> renovate|release [--yes]` runs the same pinned Renovate or
release-please (stage 1) against ONE repository with your own `gh` login, from your machine. It
was how tap was served between its own lanes' retirement (George, 2026-09-29) and the App
covering it again, and it stays the stopgap for any repository while the App is unavailable. Dry run by default.

- **renovate** needs the repository's own Renovate config (tap has `renovate.json5`), runs
  without fork mode, and commits as you with the subject suffixed `[via maintainer-run]`.
- **release** opens or refreshes the release PR (`release-please release-pr`, not `--fork`),
  labelled. Once it is merged, the App's next run tags it, as for any release PR;
  `scripts/cut-release.sh` is the optional hand cut (see "Cutting a release").
- **Sign-off:** the tools' commits carry no `Signed-off-by`, and tap's DCO check wants one on
  every commit. With `--yes`, each branch the tool wrote whose one commit is yours and unsigned is
  amended with `git commit -s` and a `No-issue:` trailer and force-pushed with a lease: your
  tooling applying your trailer at your command. The certification is still your review and
  merge.
- **Pacing, enforced by the script:** one repository per run; a `--yes` run refuses to start
  within 30 minutes of the previous one on the same machine (so a loop over the fleet cannot
  burst), starts after a random 0-3 minute delay, and waits a random 20-60 s between sign-off
  pushes. See "The ramp".

## Approving the bot's runs

```sh
scripts/approve_bot_runs.py                 # dry run over the whole fleet (see The fleet)
scripts/approve_bot_runs.py --repo zizmor-tap
scripts/approve_bot_runs.py --yes           # approve what passed, with your gh login
```

Approving a run executes the PR's code, and its workflow files, in the target repository's
Actions. So the decision is made only from structured API fields, never from PR titles, bodies,
comments, commit messages or branch names, which the PR's author writes. A run is approved only
when all of these hold, and otherwise it is left waiting with a one-line reason:

1. it is a `pull_request` run waiting for approval (`conclusion` `action_required`);
2. its actor and triggering actor are the fork bot **by numeric id** (the script's `BOT_ID`);
3. its head repository is a fork owned by the bot (by id) whose parent is the target;
4. exactly one open PR matches it, authored by the bot (by id, type `User`), from that fork and
   branch, at the run's head sha, into the default branch;
5. every changed file is on the script's `ALLOWED_PATHS`, none is removed, renamed or copied, no
   workflow file or composite action (`.github/actions/*/action.yml`) is added, and there are at
   most 50;
6. every changed **line** has a shape the bots produce, read from the file's diff. A path on the
   allowlist is not enough: without this, an added `run:` step or a `postinstall` script would
   pass. Each change replaces one line with one line, and:

   | Path | What may change |
   | --- | --- |
   | `.github/workflows/*.yml` / `*.yaml`, `.github/actions/*/action.yml` | a `uses:` ref, to a 40-hex commit sha; the rest of the line identical except a version comment (`# v7`, `# main`) that may be added or rewritten |
   | `**/*.boot.json` | the value of `"rev"` (a tag name) or `"commit"` (40 hex) |
   | `**/tap-plugin.toml` | the value of `sha256` (64 hex), only when the same PR also changes a `*.boot.json` in the same `tap_plugin/<slug>/` package; `plugin_version` in a release PR |
   | `Dockerfile` (root), `docker/postgres/Dockerfile` | the tag and digest of a `FROM` or `COPY --from=` image: same image, same stage, pinned by sha256 |
   | `pyproject.toml` | a dependency's version specifier (same name, extras, marker); the project `version` in a release PR |
   | `package.json` | a dependency's version, inside a dependency section the diff itself shows (never `scripts`) |
   | `.env` | `TAP_VERSION=` in a release PR |
   | `.release-please-manifest.json` | a value, to a version |
   | `CHANGELOG.md` | lines only added, in one place at the top, in a release PR |
   | `uv.lock` | in a release PR, one line only: the `version` of the `[[package]]` whose `name` is the project's own and whose `source = { virtual = "." }`, moved to the manifest's version |

   A **release PR** is recognised from the diff, never its title or branch: it changes
   `.release-please-manifest.json` by version moves only, and the other release files must move
   to a version the manifest names. For `uv.lock`, the `[[package]]` header, the `name` and the
   `source` must all be visible in the diff's own context lines, and the project name is read
   from `pyproject.toml`'s context under `[project]`; if any of it is not shown, it waits for a
   human. Any other `uv.lock` change, and `package-lock.json`, `renovate.json5` and
   `release-please-config.json`, are left for a human ("needs a human look"), as is any file
   whose diff GitHub does not return (large or binary);
7. every commit sha the PR pins **in one of our own repositories** is on that repository's
   default branch: a changed `uses: unified-systems-com/<repo>/...@<sha>` line (workflows and
   composite actions), and a changed boot-record `"commit"` (or a 40-hex `"rev"`) whose entry's
   `"url"`, read from the diff's context, is `https://github.com/unified-systems-com/<repo>`.
   This is the *impostor commit* check: GitHub resolves a sha that exists only in a fork through
   the parent's name, so `unified-systems-com/tap@<sha>` can run code that was never on tap.
   `GET repos/unified-systems-com/<repo>/compare/<sha>...<default branch>` must say `ahead` or
   `identical`; `behind`, `diverged`, a 404, any API error, or a boot `commit` whose `url` the
   diff does not show, leaves the run waiting. zizmor's `impostor-commit` audit accepts a sha on
   any branch or tag; this is stricter (default branch only) because every release tag in the
   fleet is on its default branch: all 94 tags of the 25 repositories then in the fleet were checked with
   the same compare call on 2026-09-27, and the only one off `main` was tap's
   `park/steampipe-tooling`, not a release. A boot record pinned to a tag's commit is therefore
   held to the same rule. Shas of third-party actions and records (any other owner) are not
   checked here;
8. the repository is in the fleet, as `scripts/discover_fleet.py` finds it when the script
   starts: tap, plus the `unified-systems-com` repositories carrying the `tap-plugin` topic. A
   `--repo` outside it is refused, and a discovery failure (no repository, `org-bots` tagged, an
   API error) stops the script before it checks anything.

The line shapes are those of the fleet's merged Renovate and release-please PRs; a shape not seen
there is refused. Widening `ALLOWED_PATHS`, `CONTENT_RULES` or any other rule is the code owner's
decision. The script uses only the
Python standard library and your `gh` login; it calls `gh` with an argument list, never a shell.

## The TAP floor

A plugin's manifest states the oldest core it supports: `requires_tap = ">=0.4.2"` in
`tap_plugin/<slug>/tap-plugin.toml`. Its PR checks run on exactly that core, so the floor is also
the baseline the plugin is proved on. The preset's third custom manager reads that line and looks
up tap's GitHub releases; two package rules then decide what is offered:

- a new TAP **minor** raises the floor to the newest release of that minor. The change rides in
  the same PR as the plugin pins (`plugin pins (boot records)`), because the two cannot move
  apart: a shared plugin's first release on the new minor requires that core, and the releases
  pinned before it were built for the old one. The PR's checks run on the new core, so a red one
  names a plugin that has work to do before the fleet cuts over;
- a **patch** release never moves the floor.

The floor goes to the newest release Renovate finds, not to the next minor in sequence: a
repository left two minors behind is offered the newest one directly. The rule does not stage
intermediate minors.

Only the plain one-bound form is matched. A manifest with an upper bound or a second clause is
left alone, as is one that carries no `requires_tap` at all. Like every Renovate PR here, a floor
PR is merged by a human.

## Boot-record digests

A plugin's in-package boot record, `tap_plugin/<slug>/boot/<name>.boot.json`, is guarded by a
sha256 in the package's `tap_plugin/<slug>/tap-plugin.toml` (`[[boot.records]]`), and the plugin's
checks (`validate_plugin`, plugin-ci conformance) fail when the two disagree. Renovate's boot-record
manager bumps a pin's `rev` and `commit` together, which moves that digest. So the preset attaches
a `postUpgradeTasks` step to boot-record updates: after the bump, Renovate runs

```sh
python3 -I /github-action/boot-records/refresh.py
```

in its checkout of the repository, and commits the rewritten `tap-plugin.toml` with the record
(`fileFilters: tap_plugin/*/tap-plugin.toml`; nothing else the command touches is committed).

- **Same derivation as tap.** `refresh.py` does not compute digests itself. It imports
  `tap.boot_records`, copied byte for byte from tap at the commit named in
  `renovate/boot-records/tap-vendor.json`, and calls its `refresh()` and `check()` on a temporary
  root holding `plugins/<repo> -> <checkout>`, which is the layout that module discovers. It
  checks each vendored file against its sha256 in `tap-vendor.json` before importing it, and
  exits non-zero if any digest still disagrees afterwards, so Renovate reports an artifact error
  on the PR instead of committing a digest that is wrong.
- **No network, no install.** The module is standard library only, and the pinned Renovate image
  ships Python 3.12. The directory is mounted read-only into the container beside `preset.js`
  (`docker-volumes` in `renovate.yml`).
- **The allowlist.** `allowedCommands` in `renovate/global.js` is a global-only option; it allows
  exactly `^python3 -I /github-action/boot-records/refresh\.py$` and nothing else, so no repository's
  own config can run another command. Commands run without a shell
  (`allowShellExecutorForPostUpgradeCommands: false`), and Renovate passes a child command only a
  short list of basic environment variables, not its token. `-I` keeps `PYTHONPATH`, user site
  packages and the checkout itself off the import path.
- **Keeping the pin current.** `renovate/boot-records/vendor.py` (your `gh` login, read-only)
  compares the vendored files with tap at the pinned commit, and says when tap's `main` has moved
  them (exit 3). To move the pin, read the change in tap, then
  `renovate/boot-records/vendor.py --update <full commit sha>`; it rewrites the files and their
  sha256s in `tap-vendor.json` from tap itself, never by hand.
- **The PR this produces** changes a `"rev"`/`"commit"` pair per bumped dependency and one
  `sha256` line per record, which are shapes `approve_bot_runs.py` already accepts.

**Release PRs.** A plugin's CI record names the plugin itself (the "self entry") at its latest
release tag, and release-please moves that `rev` to the new tag through an `extra-files` entry in
the repository's `release-please-config.json`:

```json
{"type": "json", "path": "tap_plugin/<slug>/boot/ci.boot.json",
 "jsonpath": "$.install.plugins[?(@.slug=='<slug>')].source.rev"}
```

release-please keeps the tag's `v` (`"v0.2.1"` becomes `"v0.2.2"`, one line). The self entry carries
no `commit`: a record cannot name its own release commit (tap#865; tap#869 is the follow-up that
binds it at boot). The move changes the record's digest, so after `release-pr` the release-please
job clones the release branch from the bot's fork, runs the same `refresh.py` on it, and pushes one
more commit, as the bot and without `Signed-off-by`, when a digest changed. release-please rewrites
the branch only when the release notes change, and the job refreshes it again straight after.

tap's own deployment profiles (`boot/*.boot.json` at tap's root) are not in-package records and
carry no digest, and tap has its own renovate config, so none of this applies to tap.

## Adding a repository

Give the repository the `tap-plugin` topic (`gh repo edit unified-systems-com/<name>
--add-topic tap-plugin`; `new-plugin` applies it to a repository it creates). Nothing in this
repository changes. Removing the topic, or archiving the repository, takes it out.

- **Renovate:** it gets `renovate/preset.js`. A repository with a renovate config of its own
  would get both, so name it in `SELF_CONFIGURED` in `renovate/global.js` the way `tap` is named;
  a named entry wins over discovery. (No discovered repository has its own config today.)
  The `tap-renovate` App is installed on all repositories, so there is no installation step.
- **release-please:** a discovered repository without `release-please-config.json` and
  `.release-please-manifest.json` at its root is skipped with a notice; add them, the way
  github-core-tap has them, plus the self-entry `extra-files` entry in "Release PRs"
  above when the plugin has a CI record, and the next run picks it up. A repository that still runs its
  own `release-please.yml` is skipped with a warning until that workflow is retired.
  The `tap-release-please` App is installed on all repositories, so there is no installation step.
- **Release on merge:** copy `templates/release-trigger.yml` to
  `.github/workflows/release-trigger.yml`, and give the repository its `release-trigger`
  environment: `scripts/provision-release-trigger.sh --key-file <pem> --client-id <id> --repo
  <name> --yes` (the key comes from the App's settings: generate a new key pair if the old one was
  deleted, and re-run the script over the whole fleet). Without either it is released by the
  hourly run as before.

## Before the first run

- **Renovate:** create the `tap-renovate` GitHub App in the org (webhook off; repository
  permissions Contents, Pull requests and Workflows: Read and write, Dependabot alerts and
  Metadata: Read-only, nothing else), install it on all repositories,
  generate a key pair (Credentials, Key pairs), and put it in the `bots` environment as the secret
  `TAP_RENOVATE_PRIVATE_KEY`, with the App's client ID as the variable `TAP_RENOVATE_CLIENT_ID`.
  The bot's numeric id, `gh api 'users/tap-renovate[bot]' --jq .id`, is `RENOVATE_BOT_ID` in the
  workflow. Delete the downloaded `.pem`. A run with the secret or variable missing fails at the
  token mint, before touching any repository.
- **release-please:** create the `tap-release-please` GitHub App in the org (webhook off;
  repository permissions Contents and Pull requests: Read and write, Metadata: Read-only, nothing
  else), install it on all repositories, generate a key pair (Credentials, Key pairs), and
  put it in the `bots` environment as the secret `TAP_RELEASE_PLEASE_PRIVATE_KEY`, with the
  App's client ID as the variable `TAP_RELEASE_PLEASE_CLIENT_ID`. The bot's numeric id,
  `gh api 'users/tap-release-please[bot]' --jq .id`, is the `BOT_ID` in the workflow and the id
  a repository's bot-author checks need. Delete the downloaded `.pem`. Then check the rulesets
  listed under "Threat model".
- **Release on merge:**
  1. Create the `tap-release-trigger` GitHub App in the org: webhook off; repository permission
     Actions: Read and write, Metadata: Read-only, nothing else; no organisation or account
     permissions; "Only on this account".
  2. Install it on **Only select repositories: org-bots**, and nothing else.
  3. Generate a key pair (Credentials, Key pairs) and note the App's client ID (`Iv...`).
  4. Dry run, then apply, with your own `gh` login (admin on the fleet repositories):

     ```sh
     scripts/provision-release-trigger.sh --key-file ~/Downloads/<app>.private-key.pem --client-id Iv...
     scripts/provision-release-trigger.sh --key-file ~/Downloads/<app>.private-key.pem --client-id Iv... --yes
     ```

     In every discovered fleet repository it creates the `release-trigger` environment (no
     reviewers, no wait), sets its deployment branch policy to the default branch only and
     removes any other pattern, stores the key as the environment secret
     `TAP_RELEASE_TRIGGER_PRIVATE_KEY` (read from the file by `gh secret set`, never printed)
     and the client ID as the environment variable `TAP_RELEASE_TRIGGER_CLIENT_ID`, then reads
     the policy back. It is idempotent: run it again for a new repository (`--repo <name>`) or a
     rotated key.
  5. Delete the downloaded `.pem`. No org secret and no org variable is created; org-bots holds
     no copy of this key.

  A repository without the environment fails at the caller's job, visibly, and is still released
  by the hourly run.

## The earlier Apps

release-please first ran as an App (the `tap-release-please` App, hourly, `github-release` then
`release-pr`), then moved to fork mode on 2026-09-28 to hold no write key. On 2026-09-29 tap's own
lanes were retired and the two Apps were to be uninstalled and their keys deleted (tap#857). The
fork bot's account was then suspended (2026-11-04), and release-please returned to an App on
2026-11-05, a NEW App with a new id, key and bot user. Anything that recorded the old App's bot
id (315811092) is stale. A key that is only deleted from one place can still mint tokens wherever
it is held elsewhere: revoke it in the App's settings as well.

## tap

tap is in scope for both bots, named rather than discovered, alongside the discovered
repositories (`only=tap` runs it alone). tap does not need the release-on-merge caller: it tags
itself (`skip-github-release`, its `publish-release-tags.yml` runs on the merge), and the next
release PR cannot open until that workflow relabels the merged one `autorelease: tagged`, which
a dispatch at merge time would come too early to see. Its `tap/tap.pr-bots.json` names `tap-release-please[bot]`
under its current id (352957841; see the bot-id command under "Before the first run"), so the
App's release PRs pass tap's DCO and issue-link checks. `scripts/run-as-maintainer.sh` stays as a
hand fallback; tap's release PR title pattern still ends `[via maintainer-run]`, which the title
check accepts and which a maintainer-run PR needs (an approved bot's PR is exempt from it). The notes below were
written for fork mode and are kept for the history of those decisions; where they say "the bot's
fork", an App-authored release branch is in tap itself.

### tap's PR checks

tap's sign-off (DCO) and issue-link checks exempt only the identities approved in tap's
`tap/tap.pr-bots.json`, and an entry there must have GitHub account type `Bot`, taken from the
authenticated PR event. `tap-renovate[bot]` (id 315114127, type `Bot`) is approved there, so the
App's PRs pass both checks. (The old fork bot was a user account, type `User`, which is why this
was once an open decision.) Renovate and release-please must **not** add a `Signed-off-by`
trailer: an automated system never certifies the DCO.

### tap's own lanes

tap's own `renovate.yml` and `release-please.yml` were retired on 2026-09-29 (tap@b62b5f5e).
Renovate and release-please here now cover tap like any other repository: it is in every Renovate
run of both, and `only=tap` runs either alone. The App must be installed on tap for each.

### tap's uv.lock refresh

tap's `uv.lock` records tap's own version, so a version-only bump makes `uv lock --check` fail on
the release PR. Today tap's `lock-refresh` job pushes a lock refresh onto the in-repo release
branch with the App token. In fork mode the branch is in the bot's fork. The options:

1. **Let release-please bump the lock line itself (recommended).** A TOML extra-file in tap's
   `release-please-config.json`:

   ```json
   { "type": "toml", "path": "uv.lock", "jsonpath": "$.package[?(@.name.value==\"tap\")].version" }
   ```

   The release PR is then coherent when it is opened, and no job pushes anything. Checked against
   tap's `pyproject.toml` and `uv.lock` at main: release-please 17.11.2's TOML updater changes
   exactly the one `version` line, and `uv lock --check` passes after the pyproject bump plus that
   edit (and fails on the pyproject bump alone).
2. **Refresh the lock from here, as the bot, on its own fork branch.** Possible: the bot can push
   to its fork. But it runs `uv lock` on tap's code in a job that holds the bot token, and adds a
   third-party setup step next to it.
3. **A maintainer pushes the refresh.** release-please opens fork PRs with "allow edits by
   maintainers" on, so a maintainer can push to the branch. A check on tap's release PR would say
   when that is needed. Manual every release.

### Follow-up in tap

1. **Renovate:** delete tap's `.github/workflows/renovate.yml`; the `prConcurrentLimit`
   override for tap in `renovate/global.js` is gone (2026-11-19: no limits are set there). tap keeps its own
   `renovate.json5`: a `local>unified-systems-com/org-bots` preset is not used: the global
   config loads its preset from disk, which needs no platform read.
2. **release-please:** add the uv.lock extra-file (option 1 above) and delete tap's
   `.github/workflows/release-please.yml`, including its `lock-refresh` job.
3. **The PR-check decision above.**
4. **Keys:** delete tap's `RENOVATE_APP_ID`, `RENOVATE_APP_PRIVATE_KEY`,
   `TAP_RELEASE_PLEASE_APP_PRIVATE_KEY` and the `TAP_RELEASE_PLEASE_APP_ID` variable.
