#!/usr/bin/env bash
# Cut a release by hand: release-please stage 2 (`github-release`), run from the maintainer's
# machine. OPTIONAL: org-bots' release-please workflow runs `github-release` as the
# tap-release-please App on every run, hourly and by dispatch, over tap and the fleet, so a merged
# release PR is tagged without this. Use it when the App lane is unavailable or its run failed, or
# to cut now rather than wait (a dispatch with `-f only=<repo>` does that too). README, "Cutting a
# release".
#
#   scripts/cut-release.sh <repo> [--dry-run | --yes] [--target-branch release-X.Y.x]
#
# <repo> is a repository name in unified-systems-com (or unified-systems-com/<name>).
# Default is --dry-run: print what would be tagged and change nothing. --yes cuts it.
# --target-branch cuts the release whose PR was merged into that maintenance branch, in place
# of the default branch, as the workflow's `target_branch` input does: the manifest is read
# from that branch, only release PRs into it are looked at, and the repository's "Latest"
# release is put back afterwards if the cut moved it (docs/maintenance-branches.md).
#
# Why this exists beside CI: it predates the App, when org-bots held no write credential and
# every tag had to be cut by hand. It now uses YOUR `gh auth token` in place of the App's, so a
# release can still be cut when the App cannot cut it.
#
# What --yes does, in order:
#   1. If the merged release PR lacks the `autorelease: pending` label (the fork bot cannot
#      apply labels: that needs triage access), add it with your token. release-please finds
#      the merged release PR by that label and nothing else.
#   2. Dry-run, and stop unless it would tag exactly the version in the repository's
#      .release-please-manifest.json on its default branch (or on --target-branch).
#   3. Run `release-please github-release`: tag the merge commit, publish the Release,
#      comment on the PR, and relabel it `autorelease: tagged`.
#   4. Confirm the tag exists, and list the workflow runs the tag push started, whatever the
#      target repository calls its release workflow.
#
# The CLI runs in a disposable container (--rm) from the same lockfile CI uses
# (release-please/package-lock.json, mounted read-only), so its whole dependency closure is
# pinned by integrity hash. The token reaches the container only as an environment variable;
# it is never written to disk and never printed.
set -euo pipefail
set +x

ORG="unified-systems-com"
# node:22-slim, pinned by digest: the container holds a write token. Resolved 2026-09-27.
IMAGE="node:22-slim@sha256:43ac6c60b8f89723f746e8a92ce91abd5017e627ce1ddfe4238355d3a30b772c"
PENDING="autorelease: pending"
TAGGED="autorelease: tagged"

usage() { echo "usage: $0 <repo> [--dry-run | --yes] [--target-branch release-X.Y.x]" >&2; exit 2; }

repo_arg="" ; mode="dry-run"; target_branch=""; target_given=0; want_target=0
for a in "$@"; do
  if (( want_target )); then target_branch="$a"; want_target=0; continue; fi
  case "$a" in
    --target-branch) want_target=1; target_given=1 ;;
    --target-branch=*) target_branch="${a#--target-branch=}"; target_given=1 ;;
    --dry-run) mode="dry-run" ;;
    --yes) mode="yes" ;;
    -h|--help) usage ;;
    -*) echo "unknown option: $a" >&2; usage ;;
    *) [[ -z "$repo_arg" ]] || usage; repo_arg="$a" ;;
  esac
done
(( want_target )) && usage
[[ -n "$repo_arg" ]] || usage
if (( target_given )) && [[ ! "$target_branch" =~ ^release-[0-9]+\.[0-9]+\.x$ ]]; then
  echo "--target-branch must be a maintenance branch named release-X.Y.x" >&2; exit 2
fi
name="${repo_arg#"${ORG}/"}"
if [[ ! "$name" =~ ^[A-Za-z0-9._-]+$ ]]; then
  echo "not a repository name in ${ORG}: ${repo_arg}" >&2; exit 2
fi
REPO="${ORG}/${name}"

for tool in docker gh jq; do
  command -v "$tool" >/dev/null || { echo "missing: $tool" >&2; exit 1; }
done
PIN_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../release-please" && pwd)"
[[ -f "$PIN_DIR/package-lock.json" ]] || { echo "missing $PIN_DIR/package-lock.json" >&2; exit 1; }

gh repo view "$REPO" --json name >/dev/null   # fails loudly on a typo or no access

# Fail closed on an unprotected maintenance branch: every rule in effect on the default branch
# must also be in effect on the maintenance branch, FROM THE SAME RULESET (rule type and ruleset
# id both match), so its parameters are the same ones and not a weaker rule of the same type. A new
# release-X.Y.x has no rules until the org rulesets name it (docs/maintenance-branches.md,
# "Ruleset coverage"). A read that fails refuses too. Same check as the workflow's.
require_branch_rules() {
  local branch=$1 default want have rule missing=""
  if ! { default="$(gh api "repos/${REPO}" --jq .default_branch)" && [[ -n "$default" ]] \
    && want="$(gh api "repos/${REPO}/rules/branches/${default}?per_page=100" --jq '[.[] | "\(.type)@\(.ruleset_id)"] | unique | join(" ")')" \
    && have="$(gh api "repos/${REPO}/rules/branches/${branch}?per_page=100" --jq '[.[] | "\(.type)@\(.ruleset_id)"] | unique | join(" ")')"; }; then
    echo "could not read the branch rules of ${REPO}; refusing to release from ${branch}" >&2; return 1
  fi
  # No rules at all on the default branch is not "nothing to require": it is nothing to compare
  # against, and an equally bare maintenance branch must not pass.
  [[ -n "$want" ]] || {
    echo "refusing: ${default} of ${REPO} reports no branch rules, so ${branch} cannot be shown to be protected; nothing is released from it. docs/maintenance-branches.md, \"Ruleset coverage\"" >&2
    return 1
  }
  for rule in $want; do
    [[ " ${have} " == *" ${rule} "* ]] || missing="${missing} ${rule}"
  done
  [[ -z "$missing" ]] || {
    echo "refusing: ${branch} lacks branch rules that ${default} has, as type@ruleset-id (${missing# }). Each rule must come from the same ruleset as on the default branch (a different ruleset with the same settings does not count), so an org owner extends those same rulesets to the maintenance pattern first: docs/maintenance-branches.md, \"Ruleset coverage\"" >&2
    return 1
  }
}

# The branch this cut is for: the maintenance branch when given, else the default branch. REF is
# empty for the default branch, so those reads are what they were before the option existed.
REF=""; TARGET=()
if [[ -n "$target_branch" ]]; then
  gh api "repos/${REPO}/branches/${target_branch}" --jq .name >/dev/null \
    || { echo "${REPO} has no branch ${target_branch}" >&2; exit 1; }
  require_branch_rules "$target_branch" || exit 1
  BASE="$target_branch"; REF="?ref=${target_branch}"; TARGET=(--target-branch="$target_branch")
else
  BASE="$(gh api "repos/${REPO}" --jq .default_branch)"
  [[ -n "$BASE" ]] || { echo "could not read ${REPO}'s default branch" >&2; exit 1; }
fi

# A repository that tags itself (`"skip-github-release": true` at the top of its
# release-please-config.json; tap since tap#1683) is never cut here: its own release workflow
# tags a release only after its gate passes, and step 1 below could relabel a release PR its
# maintainer deliberately took off `autorelease: pending`. The same marker the workflow reads.
tags_itself="$(gh api "repos/${REPO}/contents/release-please-config.json${REF}" --jq .content \
  | base64 --decode \
  | jq -r 'if has("skip-github-release") then .["skip-github-release"] | if type == "boolean" then tostring else "invalid" end else "false" end')" \
  || { echo "could not read ${REPO}'s release-please-config.json" >&2; exit 1; }
case "$tags_itself" in
  false) ;;
  true) echo "${REPO} tags itself (skip-github-release: true); nothing to cut by hand." >&2; exit 1 ;;
  *) echo "${REPO}'s release-please-config.json sets skip-github-release to something other than true or false" >&2; exit 1 ;;
esac

RP_TOKEN="$(gh auth token)"
[[ -n "$RP_TOKEN" ]] || { echo "gh auth token returned nothing: run gh auth login" >&2; exit 1; }
export RP_TOKEN REPO

# Run the pinned release-please CLI's github-release against $REPO; extra args pass through.
# Output is captured, checked for the token, and only then printed.
rp() {
  local out
  out="$(docker run --rm -e RP_TOKEN -e REPO -v "${PIN_DIR}:/pin:ro" "$IMAGE" sh -c '
      set -eu
      export NPM_CONFIG_UPDATE_NOTIFIER=false
      mkdir /work && cp /pin/package.json /pin/package-lock.json /work/ && cd /work
      npm ci --ignore-scripts --no-audit --no-fund --loglevel=error >/dev/null
      exec npx --no-install release-please github-release \
        --token="$RP_TOKEN" --repo-url="$REPO" \
        --config-file=release-please-config.json \
        --manifest-file=.release-please-manifest.json "$@"
    ' sh "$@" ${TARGET[@]+"${TARGET[@]}"} 2>&1)" || { scrub "$out"; return 1; }
  scrub "$out"
}
scrub() {
  if [[ "$1" == *"$RP_TOKEN"* ]]; then
    echo "(output withheld: it contained the token)" >&2
  else
    printf '%s\n' "$1"
  fi
}

echo "== ${REPO} (${mode})"

# 1. The merged release PR into this cut's branch, if it is not labelled. More than one is
# ambiguous: stop.
unlabelled="$(gh pr list -R "$REPO" --state merged --base "$BASE" --limit 50 \
  --json number,title,headRefName,labels \
  --jq "[.[] | select(.headRefName | startswith(\"release-please--\"))
             | select(any(.labels[]; .name == \"${PENDING}\" or .name == \"${TAGGED}\") | not)]")"
count="$(jq 'length' <<< "$unlabelled")"
if (( count > 1 )); then
  echo "more than one merged, unlabelled release PR; label the right one '${PENDING}' by hand:" >&2
  jq -r '.[] | "  #\(.number) \(.title)"' <<< "$unlabelled" >&2
  exit 1
fi
label_pr=""
if (( count == 1 )); then
  label_pr="$(jq -r '.[0].number' <<< "$unlabelled")"
  echo "merged release PR #${label_pr} ($(jq -r '.[0].title' <<< "$unlabelled")) has no '${PENDING}' label"
fi

# The version a correct release tags: the manifest's root package on this cut's branch.
expected=""
if manifest="$(gh api "repos/${REPO}/contents/.release-please-manifest.json${REF}" --jq .content 2>/dev/null)"; then
  version="$(base64 --decode <<< "$manifest" | jq -r '."." // empty')"
  [[ -n "$version" ]] && expected="v${version}"
fi
echo "manifest on ${BASE}: ${expected:-"(no root package; tag check skipped)"}"

if [[ "$mode" == "dry-run" ]]; then
  [[ -z "$label_pr" ]] || echo "would add '${PENDING}' to #${label_pr} first; until then the dry run below cannot see that PR"
  rp --dry-run
  echo "dry run only: nothing changed. Re-run with --yes to cut it."
  exit 0
fi

# 2. Label, then dry-run and check the tag before anything is created.
if [[ -n "$label_pr" ]]; then
  echo "adding '${PENDING}' to #${label_pr} with your token"
  gh pr edit "$label_pr" -R "$REPO" --add-label "$PENDING" >/dev/null
fi
plan="$(rp --dry-run)"
printf '%s\n' "$plan"
tags=()
# The plan indents each field; the leading spaces are part of the line, not the tag name.
while IFS= read -r t; do [[ -n "$t" ]] && tags+=("$t"); done \
  < <(grep -oE "^  tag: '[^']+'" <<< "$plan" | sed -E "s/^ *tag: '(.*)'$/\1/")
prs="$(grep -oE "^  pullNumber: [0-9]+" <<< "$plan" | awk '{print $2}' | sort -u)"
if (( ${#tags[@]} == 0 )); then
  echo "nothing to release."
  exit 0
fi
for t in "${tags[@]}"; do
  if [[ ! "$t" =~ ^[A-Za-z0-9._/-]+$ ]]; then
    echo "refusing: the plan names a tag that is not a plain tag name: ${t}" >&2
    exit 1
  fi
done
if [[ -n "$expected" && ! " ${tags[*]} " == *" ${expected} "* ]]; then
  echo "refusing: would tag ${tags[*]}, but the manifest says ${expected}" >&2
  exit 1
fi

# 3. Cut it. A maintenance release must never take the repository's "Latest" badge:
# release-please does not say which release is latest, and GitHub then marks the one just
# created. So for --target-branch the latest release is read first (a failed read stops here,
# before anything is tagged) and put back after the cut if the cut moved it.
latest_before=""
if [[ -n "$target_branch" ]]; then
  latest_before="$(gh api "repos/${REPO}/releases/latest" --jq .tag_name)" \
    || { echo "could not read ${REPO}'s latest release; nothing tagged" >&2; exit 1; }
  [[ "$latest_before" =~ ^[A-Za-z0-9._/-]+$ ]] \
    || { echo "${REPO}'s latest release has an unusable tag name; nothing tagged" >&2; exit 1; }
fi
rp
badge_ok=1
if [[ -n "$latest_before" ]]; then
  if ! latest_after="$(gh api "repos/${REPO}/releases/latest" --jq .tag_name)"; then
    echo "could not read ${REPO}'s latest release after the cut; check its Latest badge by hand" >&2; badge_ok=0
  elif [[ "$latest_after" != "$latest_before" ]]; then
    if gh release edit "$latest_before" -R "$REPO" --latest >/dev/null; then
      echo "${latest_after} took the Latest badge; put back on ${latest_before}"
    else
      echo "${latest_after} took the Latest badge and it could not be put back on ${latest_before}" >&2; badge_ok=0
    fi
  fi
fi

# 4. Verify.
ok=1
for t in "${tags[@]}"; do
  if gh api "repos/${REPO}/git/ref/tags/${t}" --jq '"tag \(.ref) -> \(.object.sha)"'; then :; else
    echo "MISSING: tag ${t}" >&2; ok=0
  fi
done
for n in $prs; do
  labels="$(gh pr view "$n" -R "$REPO" --json labels --jq '[.labels[].name] | join(", ")')"
  echo "#${n} labels: ${labels}"
  [[ "$labels" == *"$TAGGED"* ]] || { echo "#${n} was not relabelled '${TAGGED}'" >&2; ok=0; }
done
gh release list -R "$REPO" --limit 3
# The runs the tag push started: every run on the tagged commit whose ref is the tag. A plugin's
# is release-sbom.yml, tap's is publish-release-tags.yml; no workflow name is assumed.
echo "runs the tag push started (they can take a minute to appear):"
for t in "${tags[@]}"; do
  sha="$(gh api "repos/${REPO}/commits/${t}" --jq .sha 2>/dev/null || true)"
  if [[ -z "$sha" ]]; then
    echo "  ${t}: could not resolve the tagged commit" >&2
    continue
  fi
  gh api "repos/${REPO}/actions/runs?head_sha=${sha}&per_page=50" \
    --jq ".workflow_runs[] | select(.head_branch == \"${t}\") | \"  ${t}: \(.name) \(.status) \(.conclusion // \"\") \(.html_url)\"" \
    || true
done
(( ok && badge_ok )) || exit 1
