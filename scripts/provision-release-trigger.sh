#!/usr/bin/env bash
# Give fleet repositories the `release-trigger` environment that the release-on-merge caller
# (templates/release-trigger.yml) runs in: the environment, a deployment branch policy that admits
# the repository's default branch ONLY, the tap-release-trigger App's private key as the
# environment secret TAP_RELEASE_TRIGGER_PRIVATE_KEY, and its client ID as the environment
# variable TAP_RELEASE_TRIGGER_CLIENT_ID. README, "Release on merge" and "Before the first run".
#
#   scripts/provision-release-trigger.sh --key-file <path.pem> --client-id <id> [--repo <name>]... [--dry-run | --yes]
#
# Without --repo: every discovered fleet repository (scripts/discover_fleet.py; tap is not one, and
# needs no caller). Default is --dry-run: print what each repository has and would get, change
# nothing. --yes applies it. Idempotent: run it again after adding a repository, rotating the key,
# or to put a drifted policy back; each run converges every named repository to the same state.
#
# Run it as the org owner with your own `gh` login: configuring an environment and its secrets in
# an organisation repository needs admin access. The key is never printed, never held in a shell
# variable and never put on a command line: `gh secret set` reads it from the file on stdin and
# encrypts it locally with the environment's public key before it is sent. Delete the .pem after.
set -euo pipefail
set +x

ORG="unified-systems-com"
ENV_NAME="release-trigger"
SECRET_NAME="TAP_RELEASE_TRIGGER_PRIVATE_KEY"
VAR_NAME="TAP_RELEASE_TRIGGER_CLIENT_ID"

usage() {
  echo "usage: $0 --key-file <path.pem> --client-id <id> [--repo <name>]... [--dry-run | --yes]" >&2
  exit 2
}

key_file="" ; client_id="" ; mode="dry-run" ; repos=()
while (( $# )); do
  case "$1" in
    --key-file) [[ $# -ge 2 ]] || usage; key_file="$2"; shift 2 ;;
    --client-id) [[ $# -ge 2 ]] || usage; client_id="$2"; shift 2 ;;
    --repo) [[ $# -ge 2 ]] || usage; repos+=("${2#"${ORG}/"}"); shift 2 ;;
    --dry-run) mode="dry-run"; shift ;;
    --yes) mode="yes"; shift ;;
    -h|--help) usage ;;
    *) echo "unknown argument: $1" >&2; usage ;;
  esac
done
[[ -n "$key_file" && -n "$client_id" ]] || usage

# The key file: a readable regular file that looks like a PEM private key. Checked without
# printing any of it.
if [[ ! -f "$key_file" || ! -r "$key_file" ]]; then
  echo "key file is not a readable regular file: ${key_file}" >&2; exit 2
fi
if ! head -n 1 -- "$key_file" | grep -qE '^-----BEGIN ([A-Z]+ )?PRIVATE KEY-----$'; then
  echo "key file does not start with a PEM private-key header (contents not shown): ${key_file}" >&2
  exit 2
fi
# A GitHub App client ID is public: "Iv" plus alphanumerics. Refuse anything else, so a key or
# token pasted into the wrong argument is not stored as a variable.
if [[ ! "$client_id" =~ ^Iv[0-9A-Za-z.]{4,40}$ ]]; then
  echo "--client-id does not look like a GitHub App client ID (Iv...)" >&2; exit 2
fi

# Which repositories: the ones named, each of which must be in the fleet, or the whole fleet.
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fleet_json="$(python3 -I "${here}/discover_fleet.py" 2>/dev/null)"
mapfile -t fleet < <(jq -r '.fleet[]' <<< "$fleet_json")
(( ${#fleet[@]} )) || { echo "discovery produced no repositories" >&2; exit 1; }
if (( ${#repos[@]} == 0 )); then
  repos=("${fleet[@]}")
else
  for r in "${repos[@]}"; do
    if ! printf '%s\n' "${fleet[@]}" | grep -qxF -- "$r"; then
      echo "not a discovered fleet repository: ${r} (tap and org-bots are not targets)" >&2; exit 2
    fi
  done
fi
for r in "${repos[@]}"; do
  if [[ ! "$r" =~ ^[A-Za-z0-9._-]+$ || "$r" == "." || "$r" == ".." || "$r" == "org-bots" ]]; then
    echo "unusable repository name: ${r}" >&2; exit 1
  fi
done

echo "mode: ${mode}; ${#repos[@]} repositories; environment ${ENV_NAME}"
failed=()
for name in "${repos[@]}"; do
  repo="${ORG}/${name}"
  echo "== ${repo}"
  if ! branch=$(gh api "repos/${repo}" --jq .default_branch); then
    echo "   could not read the default branch"; failed+=("$repo"); continue
  fi

  # What is there now.
  have_env=no; policies="" ; have_secret=no; have_var=no
  if env_json=$(gh api "repos/${repo}/environments/${ENV_NAME}" 2>/dev/null); then
    have_env=yes
    custom=$(jq -r '.deployment_branch_policy.custom_branch_policies // false' <<< "$env_json")
    if [[ "$custom" == "true" ]]; then
      policies=$(gh api --paginate "repos/${repo}/environments/${ENV_NAME}/deployment-branch-policies" \
                   --jq '.branch_policies[] | "\(.id) \(.type // "branch") \(.name)"')
    fi
    gh api "repos/${repo}/environments/${ENV_NAME}/secrets/${SECRET_NAME}" >/dev/null 2>&1 && have_secret=yes
    gh api "repos/${repo}/environments/${ENV_NAME}/variables/${VAR_NAME}" >/dev/null 2>&1 && have_var=yes
  fi
  echo "   default branch: ${branch}; environment: ${have_env}; secret: ${have_secret}; variable: ${have_var}"
  echo "   branch policies now: ${policies:-<none>}"
  echo "   wants: custom branch policy '${branch}' (branch) only; secret set from the key file; variable ${VAR_NAME}"

  [[ "$mode" == "yes" ]] || continue

  # 1. The environment, restricted to custom (selected) branch policies, no reviewers, no wait.
  if ! jq -n '{wait_timer: 0, reviewers: [],
               deployment_branch_policy: {protected_branches: false, custom_branch_policies: true}}' \
       | gh api -X PUT "repos/${repo}/environments/${ENV_NAME}" --input - >/dev/null; then
    echo "   could not create or update the environment"; failed+=("$repo"); continue
  fi

  # 2. Exactly one branch policy: the default branch. Any other pattern is removed.
  ok=yes
  if ! policies=$(gh api --paginate "repos/${repo}/environments/${ENV_NAME}/deployment-branch-policies" \
                    --jq '.branch_policies[] | "\(.id) \(.type // "branch") \(.name)"'); then
    echo "   could not list branch policies"; failed+=("$repo"); continue
  fi
  found=no
  while read -r id type pname; do
    [[ -n "${id:-}" ]] || continue
    if [[ "$type" == "branch" && "$pname" == "$branch" ]]; then
      found=yes
    elif gh api -X DELETE "repos/${repo}/environments/${ENV_NAME}/deployment-branch-policies/${id}" >/dev/null; then
      echo "   removed branch policy ${type} '${pname}'"
    else
      echo "   could not remove branch policy ${type} '${pname}'"; ok=no
    fi
  done <<< "$policies"
  if [[ "$found" == "no" ]]; then
    if gh api -X POST "repos/${repo}/environments/${ENV_NAME}/deployment-branch-policies" \
         -f name="$branch" -f type=branch >/dev/null; then
      echo "   added branch policy '${branch}'"
    else
      echo "   could not add branch policy '${branch}'"; ok=no
    fi
  fi
  [[ "$ok" == "yes" ]] || { failed+=("$repo"); continue; }

  # 3. The secret, from the file on stdin (encrypted locally by gh), and 4. the variable.
  if ! gh secret set "$SECRET_NAME" --env "$ENV_NAME" -R "$repo" < "$key_file" >/dev/null; then
    echo "   could not set the secret"; failed+=("$repo"); continue
  fi
  if ! gh variable set "$VAR_NAME" --env "$ENV_NAME" -R "$repo" --body "$client_id" >/dev/null; then
    echo "   could not set the variable"; failed+=("$repo"); continue
  fi

  # Read back what GitHub now holds.
  after=$(gh api --paginate "repos/${repo}/environments/${ENV_NAME}/deployment-branch-policies" \
            --jq '[.branch_policies[] | "\(.type // "branch"):\(.name)"] | join(",")')
  if [[ "$after" != "branch:${branch}" ]]; then
    echo "   branch policies after: ${after} (expected branch:${branch})"; failed+=("$repo"); continue
  fi
  echo "   done: policy branch:${branch}, secret and variable set"
done

if (( ${#failed[@]} )); then
  echo "failed: ${failed[*]}" >&2
  exit 1
fi
[[ "$mode" == "yes" ]] || echo "dry run: nothing changed. Re-run with --yes to apply."
