// Shared Renovate repository config for the unified-systems-com fleet.
//
// renovate/global.js spreads this object into every listed repository that has no renovate
// config of its own. It is tap's renovate.json5 (tap@3e4467ab), minus the two things that
// are tap's own business:
//   - the dependency dashboard (config:recommended turns it on; global.js forces it off), and
//   - the lockfile-maintenance exemption from the PR limits (tap#625: tap's uv.lock only
//     moves through that branch, and wolfi-base's daily digest used to starve it).
// It adds two rules that are the fleet's own: exact pins for third-party pep621 runtime
// dependencies (tap's uv.lock already pins every version it installs) and the AWS SDK group
// (tap has no boto3).
//
// Why a module inside the global config, not a `local>unified-systems-com/org-bots:...`
// preset: Renovate resolves a `local>` preset through the platform with the run's token.
// The run's token is the fork bot's. Loaded from disk here, the config needs no platform read at
// all, so the preset never depends on what that token can see (this repository was private when
// the choice was made; it is public now, and the reason still holds).
// A named capture group, `(?<name>pattern)`, built from its parts. Renovate requires the
// syntax; a static analyser in this repository's checks (Codacy's mixed-HTML rule) reads the
// literal `<name>` as an HTML tag stored in a non-HTML variable and fails the PR. Assembled
// here, the string Renovate receives is the same and no literal looks like markup. The two
// older managers below predate the check and keep their literals.
const named = (name, pattern) => "(?" + "<" + name + ">" + pattern + ")";

module.exports = {
  extends: [
    "config:recommended",
    // Every `uses:` becomes an immutable commit-SHA pin (`@<sha> # vX.Y.Z`), kept current
    // by reviewable PRs. A moved upstream tag is then a no-op here (the 2026-03-19
    // trivy-action compromise shipped through moved tags).
    "helpers:pinGitHubActionDigests",
  ],
  // `custom.regex` must be listed for customManagers to run at all: an enabledManagers
  // list without it silently disables them (tap#635).
  enabledManagers: ["dockerfile", "github-actions", "npm", "pep621", "custom.regex"],
  labels: ["renovate"],
  automerge: false,
  osvVulnerabilityAlerts: true,
  vulnerabilityAlerts: {
    labels: ["renovate", "security"],
  },
  // No schedules while PRs are merged by hand: a schedule window only defers PR creation
  // where nobody sees it (tap's 2026-08-09 first run: four green runs, zero PRs).
  packageRules: [
    {
      // Our own published images: never chase our own tags.
      matchPackageNames: ["ghcr.io/unified-systems-com/**"],
      enabled: false,
    },
    {
      // aquasecurity's org IP allow list rejects App-token API lookups from Actions
      // runners (github.com/orgs/community/discussions/178332), so every run would WARN
      // "no-result" here. The pin is a hand-verified commit SHA. Revisit quarterly.
      matchPackageNames: ["aquasecurity/trivy-action"],
      enabled: false,
    },
    {
      // wolfi-base rotates its digest daily: one rolling PR carries Chainguard's patches.
      matchManagers: ["dockerfile"],
      groupName: "base-image digests",
    },
    {
      matchManagers: ["github-actions"],
      groupName: "github-actions",
    },
    {
      matchManagers: ["pep621"],
      groupName: "python dependencies (uv.lock)",
    },
    {
      // A plugin has no lock file, so a floor (`boto3>=1.43.9`) is never "out of date" and
      // never gets a PR, while every fresh install resolves whatever is newest that day. That
      // is how botocore 1.44.4 broke aws-core-tap's CI on 2026-11-16 with no change of ours.
      // Ruling (aws-build Q72a, 2026-11-17): "we shouldn't get hit by floating library
      // changes, they should be intentionally updated after we've run tests." So third-party
      // runtime dependencies are pinned exactly: Renovate first opens a PR turning each range
      // into `==<current>`, then a PR per new release. Every bump is a PR that runs CI, and
      // automerge stays off, so nothing moves until a human merges it green.
      //
      // Scope:
      //   - matchPackageNames: our own packages (`computing-core-tap>=0.5.0,<0.11`) are
      //     ranges on purpose and are never pinned. The pep621 manager normalises packageName
      //     per PEP 503 (lowercase, runs of `-_.` to `-`), and globs match case-insensitively,
      //     so `!*-tap` also covers `Computing_Core_Tap`. Every fleet package name ends in `-tap`.
      //     `!tap` is the core distribution, should a plugin ever declare it: PyPI's `tap` is
      //     someone else's project, so a lookup would pin a stranger's package. A list of only
      //     negations matches every name the negations allow; `["*", "!*-tap"]` reads the same
      //     but the config validator rejects `*` beside other patterns.
      //   - matchDepTypes: what installs into tap alongside the plugin. Not
      //     `dependency-groups` (dev tools; plugin CI tests under tap's own uv.lock and never
      //     installs them), `build-system.requires` (the build backend, not a library the
      //     plugin runs), or `requires-python` (the interpreter, packageName `python`).
      matchManagers: ["pep621"],
      matchDepTypes: ["project.dependencies", "project.optional-dependencies"],
      matchPackageNames: ["!*-tap", "!tap"],
      rangeStrategy: "pin",
    },
    {
      // Except the libraries tap itself locks: a plugin installs into tap's environment, and
      // pre-boot's per-plugin `uv pip install` keeps an installed version that satisfies the
      // plugin's range but replaces it to satisfy a pin. So a plugin pin that Renovate moves
      // apart from tap's uv.lock silently moves tap's locked version (tap#1220). Left as
      // ranges, these follow tap's lock, which tap's own Renovate PRs move under tap's CI:
      // pinned in effect, by the one lock that can see the whole environment. A PR still
      // comes when a release falls outside the range (`replace`).
      //
      // Hand-kept: the third-party runtime libraries tap's uv.lock pins that a fleet plugin
      // also declares (2026-11-17: requests 2.34.2 for anchore, nh3 0.3.7 for stackarmor-vdr,
      // PyYAML 6.0.3 for github-core). PyYAML is locked only through tap's dev group, which
      // the entrypoint's `uv sync --all-packages` installs by default; an install without dev
      // groups would leave github-core's PyYAML floating. A plugin adding another library
      // tap locks adds it here.
      matchManagers: ["pep621"],
      matchDepTypes: ["project.dependencies", "project.optional-dependencies"],
      matchPackageNames: ["requests", "nh3", "pyyaml"],
      rangeStrategy: "replace",
    },
    {
      // boto3 X requires botocore >= X (within X's minor), so with both pinned exactly, a
      // boto3 bump and a botocore bump in separate PRs each fail resolution on their own. One
      // PR moves both. After the pep621 group above, because later rules win.
      matchManagers: ["pep621"],
      matchPackageNames: ["boto3", "botocore"],
      groupName: "AWS SDK",
    },
    {
      matchManagers: ["npm"],
      groupName: "browser libraries (package-lock.json)",
    },
    {
      // One PR per plugin-pin bump, ahead of the daily digest churn (tap#625).
      matchManagers: ["custom.regex"],
      groupName: "plugin pins (boot records)",
      prPriority: 5,
    },
    {
      // An in-package boot record (tap_plugin/<slug>/boot/<name>.boot.json) is guarded by a
      // sha256 in its package's tap-plugin.toml ([[boot.records]]), and the plugin's checks
      // fail when the two disagree. So after bumping a record, rewrite that digest with tap's
      // own derivation (tap.boot_records, vendored at a pinned commit in renovate/boot-records/)
      // and commit the toml with the record. The command is allowed, exactly, by
      // `allowedCommands` in renovate/global.js; any other command is refused there.
      matchManagers: ["custom.regex"],
      matchFileNames: ["tap_plugin/*/boot/*.boot.json"],
      postUpgradeTasks: {
        commands: ["python3 -I /github-action/boot-records/refresh.py"],
        fileFilters: ["tap_plugin/*/tap-plugin.toml"],
      },
    },
    {
      // Reusable-workflow pins into unified-ai-review belong to the custom manager below, and
      // pins into tap belong to no manager (the rule after next). The built-in github-actions
      // manager also extracts both: it skips a bare or dated-comment pin
      // (unversioned-reference) but tracks a `@<sha> # main` pin through github-digest, which
      // would open a second PR editing the same line, and it reads a `@<sha> # v0.8.0` pin as
      // version v0.8.0 and would offer tap's next tag. Off here for both, so each pin has at
      // most one owner. RE2, which Renovate compiles matchStrings with, has no lookahead, so a
      // matchStrings negative case cannot express this.
      matchManagers: ["github-actions"],
      matchDepTypes: ["workflow"],
      matchPackageNames: ["unified-systems-com/tap", "unified-systems-com/unified-ai-review"],
      enabled: false,
    },
    {
      // A reusable-workflow call on the branch itself (`...yml@main`) has no digest yet. The
      // custom manager below extracts it with currentValue `main` and no currentDigest, and
      // pinDigests turns that into a pinDigest update to the head of main, so the call is
      // pinned by the same PR that later keeps it current. unified-ai-review only: tap's
      // calls are not tracked at all (next rule).
      matchManagers: ["custom.regex"],
      matchDatasources: ["git-refs"],
      matchDepNames: ["unified-systems-com/unified-ai-review"],
      pinDigests: true,
    },
    {
      // Calls into tap's reusable workflows (plugin-ci.yml, the nightly, plugin-release-sbom.yml)
      // are pinned to the commit of the plugin's TAP floor release (`@<sha> # v0.8.0`), and
      // moved by hand. That is the floor rule set out with the `requires_tap` rules below
      // (coley Q17a/Q19, 2026-11-20): the floor is the baseline a plugin is proved on, it moves
      // only when TAP's minor does, and the fleet is cut over together. The workflow a
      // plugin's checks run is part of that baseline, so it moves with the floor, not with
      // tap's main. Followed through git-refs, every tap merge offered each plugin a PR moving
      // its pin to an untagged main commit, under a `# vX.Y.Z` comment that no longer told the
      // truth (2026-12: six such PRs to tap 8cfafca, all closed by hand). Off (Q187, 2026-12-16).
      //
      // Off for `@main` calls too: a plugin that calls tap at `@main` is outside the floor rule
      // and gets no pin PR from here; it is pinned by hand to its floor's tag commit. (On
      // 2026-12-16 no repository with the tap-plugin topic called tap at `@main`.)
      //
      // This is the git-refs dependency only. The `requires_tap` manager (github-releases,
      // below) shares the depName unified-systems-com/tap but is a different dependency: it
      // reads the manifest's floor and offers tap's next minor RELEASE, a tag, riding with the
      // boot-record pins in one PR. It stays on; that PR is where the fleet's floor moves.
      matchManagers: ["custom.regex"],
      matchDatasources: ["git-refs"],
      matchDepNames: ["unified-systems-com/tap"],
      enabled: false,
    },
    {
      // Later rules win: this replaces the boot-record groupName above for the
      // unified-ai-review reusable-workflow pins, which follow the head of its main, in one PR.
      // The package rules run again after the update-type config is merged, so it also
      // replaces pinDigest's default "Pin Dependencies" group.
      matchManagers: ["custom.regex"],
      matchDatasources: ["git-refs"],
      matchDepNames: ["unified-systems-com/unified-ai-review"],
      groupName: "unified-ai-review reusable workflows",
    },
    // The TAP floor (`requires_tap` in tap-plugin.toml, the third custom manager below) is the
    // core version a plugin's PR checks run against, so it is also the baseline the plugin is
    // proved on. Ruling (coley Q17a/Q19, 2026-11-20): the baseline is reset when TAP's MINOR
    // version moves, and the fleet is cut over together. So a new minor raises the floor to
    // the newest release of that minor, and the PR's own checks then run on that core.
    // Renovate offers the newest release, not the next minor in sequence: a repository two
    // minors behind jumps straight to the newest. Nothing here stages intermediate minors.
    //
    // It has NO group of its own, on purpose: it rides in "plugin pins (boot records)" above
    // with the pins. The two cannot move apart. A shared plugin's first release on the new
    // minor requires that core (aws_core 0.8.3 requires tap 0.4), so a pin PR alone fails on
    // the old floor; and the releases pinned before it were built for the old core, so a
    // floor PR alone fails on the old pins. One PR carries both, and is red only when the
    // plugin itself has work to do.
    {
      // Patch releases never move the floor: a plugin tested on 0.4.2 is not re-floored for
      // 0.4.3. (Before 1.0 a breaking change goes in the minor, which Renovate also reports
      // as `minor`; `major` stays enabled for 1.0.)
      matchManagers: ["custom.regex"],
      matchDatasources: ["github-releases"],
      matchDepNames: ["unified-systems-com/tap"],
      matchUpdateTypes: ["patch"],
      enabled: false,
    },
  ],
  // Boot-record plugin pins (tap#635): a `rev` (the tag a human reads) and a `commit` (what
  // actually installs, tap#493) that must move together in one edit, or `tap.git_pin
  // --check` fails and the boot raises a moved-tag Flaw. Lookup returns the PEELED commit
  // of an annotated tag (verified on Renovate 44.103.1 in the tap#635 spike).
  //
  // Matches only entries that carry a `commit`. Since 2026-09-27 every fleet repository's
  // in-package CI record (tap_plugin/<slug>/boot/ci.boot.json) pins `commit`, as do some
  // entries of the product records; entries that pin `url` + `rev` alone are not matched.
  // Every such record's digest is refreshed by the postUpgradeTasks rule above.
  //
  // No autoReplaceStringTemplate: Renovate then edits the matched text in place, replacing
  // the old `rev` value and the old commit, so the record keeps its own indentation and line
  // breaks. (The digest is over canonicalized JSON, so layout would not move it anyway.)
  customManagers: [
    {
      customType: "regex",
      managerFilePatterns: ["/boot/.*\\.boot\\.json$/"],
      matchStrings: [
        "\"url\": \"https://github\\.com/(?<packageName>[^\"]+)\",\\s*\"rev\": \"(?<currentValue>[^\"]+)\",\\s*\"commit\": \"(?<currentDigest>[0-9a-f]{40})\"",
      ],
      datasourceTemplate: "github-tags",
      versioningTemplate: "semver",
    },
    // Reusable-workflow calls (`uses: unified-systems-com/tap/.github/workflows/<f>.yml@<ref>`,
    // and the same into unified-ai-review). The manager extracts both; only unified-ai-review's
    // are updated, to the head of its `main`. tap's are switched off by a package rule above:
    // they are pinned to the plugin's TAP floor release and moved by hand with it.
    // The ref is either a pin, a bare 40-character SHA (any trailing comment is optional and
    // never read), or the branch `main` itself, which the pinDigests rule above pins.
    //
    // ONE matchString with an alternation, not one per form: the regex manager lists deps
    // matchString by matchString, and a pin moves a line from one form to the other, so two
    // matchStrings would renumber the deps and fail Renovate's post-edit re-extraction. It
    // also means one line is only ever matched once.
    //
    // The match stops at the ref, and the template rewrites only the ref at its end, so the
    // rest of the line (quoting, spacing, a trailing comment) stays as it was. The template
    // is needed because a pin has no currentDigest to substitute: without it Renovate would
    // replace `main` with `main`.
    {
      customType: "regex",
      managerFilePatterns: ["/^\\.github/workflows/[^/]+\\.ya?ml$/"],
      matchStrings: [
        "uses:\\s*[\"']?unified-systems-com/(?<repo>tap|unified-ai-review)/\\.github/workflows/[^@\\s\"']+\\.ya?ml@(?:(?<currentDigest>[0-9a-f]{40})|main)\\b",
      ],
      depNameTemplate: "unified-systems-com/{{{repo}}}",
      packageNameTemplate: "https://github.com/unified-systems-com/{{{repo}}}",
      currentValueTemplate: "main",
      datasourceTemplate: "git-refs",
      autoReplaceStringTemplate: "{{{replace '(?:[0-9a-f]{40}|main)$' newDigest replaceString}}}",
    },
    // The TAP floor: `requires_tap = ">=0.4.2"` in a plugin's manifest, looked up as a GitHub
    // release of tap (tags are `v0.4.2`; semver versioning reads them with or without the
    // `v`, and the edit keeps the manifest's bare form). Only the plain one-bound form is
    // matched: a manifest that states an upper bound or a second clause has made a decision
    // this rule must not rewrite. A trailing comment on the line is left as it is. Which
    // updates are offered is decided by the package rule above (minor steps only).
    {
      customType: "regex",
      managerFilePatterns: ["/^tap_plugin/[^/]+/tap-plugin\\.toml$/"],
      matchStrings: [`(?:^|\\n)requires_tap\\s*=\\s*">=\\s*${named("currentValue", "\\d+\\.\\d+\\.\\d+")}"`],
      depNameTemplate: "unified-systems-com/tap",
      datasourceTemplate: "github-releases",
      versioningTemplate: "semver",
      extractVersionTemplate: `^v${named("version", ".+")}$`,
    },
  ],
  lockFileMaintenance: {
    enabled: true,
    // config:recommended's built-in Monday-4am window would defer these PRs invisibly.
    schedule: ["at any time"],
  },
};
