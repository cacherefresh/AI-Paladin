<!-- Title: Package log and vulnerability (CVE) panel - v0.5.0, install guard - v0.6.0 -->

## Summary

Log the packages that arrive through AI work (BIG-AI agents and the
on-prem bot), scan them and the system's packages for known
vulnerabilities, show the highest open CVSS score in the dashboard's top
bar, and offer **Explore solutions** and **Suggest hardening** for the
worst finding. Then, in a second release, block known-vulnerable installs.

Two releases. Full design and limits: `ai-paladin/docs/ROADMAP.md`,
section 10. **v0.5.0 is built on `feature/v0.5.0-off-grid-posture`
(PR #26)**, where this plan was merged on 2026-11-30 at Rob's request.
Section 10 was first written when `sovereign` meant the sealed posture;
since v0.5.0 that is `off-grid`, and the text uses the new names.

| | v0.5.0 | v0.6.0 |
|---|---|---|
| Package log, scan, panel, top-bar chip, Explore solutions, Suggest hardening | yes | |
| Sovereign no longer refuses `ai-paladin setup` or model downloads (logged and scanned) | yes (task S1) | |
| System packages logged and scanned | yes | |
| A known-vulnerable install by an AI agent | logged with its score, warning raised, **not blocked** | blocked by default |
| Install guard: block / log-only toggle, severity drop-down, colours | | yes |
| System install guard | | yes |

## v0.5.0: log, scan, show

- **Package log** (`packages.jsonl`): install commands a Claude Code agent
  asks to run (seen by the hook), dependency changes the on-prem model
  proposes as reviewed edits, and AI-Paladin's own downloads. Each install
  is logged with the highest known score for that version and the level
  at which the v0.6.0 guard would have blocked it.
- **Vulnerability scan**: on by default. Four scopes, each with its own
  switch and each on by default: the package log, the project folder,
  AI-Paladin's own environment, system packages. Queries OSV.dev; runs at
  start, on change and on a Scan now button, not as a live feed.
- **What is sent, by posture (Rob, 2026-11-30).** Off-grid: nothing is
  sent to OSV.dev. Sovereign: nothing, unless `api.osv.dev` is on
  `internet_access.allow_domains`. Slow, fast, superfast: queried as
  normal. When nothing is sent, stored results are shown, marked as not
  refreshed. The rule lives in one function (`osv_query_allowed()` in
  `server/vulns.py`) so it can be changed in one place. The README must say
  what is sent and when nothing is.
- **Setup under sovereign (Rob, 2026-11-30: "The setup should not block
  things.").** Sovereign does not refuse `ai-paladin setup` or a confirmed
  model download; off-grid still refuses them (loopback only, unchanged).
  They are still confirmed one at a time, audited, logged in
  `packages.jsonl` and scanned (log-only). The code still refuses them
  under sovereign today: task S1.
- **Top bar**: project and system scores side by side, for example
  `CVE 9.1 critical · system 7.8 high`. Fix or accept the 9 and it shows
  the next one down. System findings count only when the distribution has
  published a fix (switchable).
- **Vulnerabilities panel**: a third fold-away menu, two groups (Project
  and AI-installed; System), worst first, each linked to its CVE record.
- **Explore solutions**: a dialog explaining the highest finding, from the
  database record, with an optional on-prem explanation.
- **Suggest hardening**: on-prem advice; for a project package with a
  fixed version, the manifest change as a reviewed edit; for a system
  package, a command for an administrator, as text. AI-Paladin never runs
  sudo and never installs anything itself.

## v0.6.0: the install guard

- A **block / log-only toggle that defaults to block**, and a drop-down
  for the highest severity an install may carry and still go ahead
  (always logged). In block mode, an AI agent's install command, or an
  on-prem edit adding a dependency, is refused when the named version is
  over that level.
- The same for **system packages**, with their own toggle and drop-down.
  The system guard runs the package manager's own simulation first, so it
  checks everything an install would bring in.
- **Colours**: blue border when the guard is on (protected), red border
  when it is off (vulnerable); green means active. Drop-down levels run
  red (critical), orange, amber, yellow, blue (none allowed). Every colour
  comes with words.
- Switching to log-only or raising the level needs a confirmation, is
  audited, and is reported as WEAKENED.

## What it will not do

- See packages a person installs by hand in a terminal, or block them.
- Stop a vulnerable install in v0.5.0: it records it and tells you.
- Judge an install with no version pinned before it runs (scanned
  afterwards and flagged).
- Prove what was installed from the command alone (resolved versions come
  from lockfiles afterwards).
- Scan system packages on a distribution the database does not cover, or
  software installed by hand outside the package manager.
- Find flaws in your own code, or call anything "safe".
- Install, upgrade or remove anything by itself.

## Tasks - v0.5.0

Built on `feature/v0.5.0-off-grid-posture`. Step-by-step detail, files and
tests for each task: ROADMAP section 10, "Todo list - v0.5.0". Nothing in
v0.5.0 blocks an install.

- [x] 0. Offline vulnerability database asked again: deferred to a later
      release, not yet confirmed by Rob. Not built in v0.5.0.
- [ ] S1. Sovereign stops refusing `ai-paladin setup` and model downloads
      (downloads, setup window, `setup_cmd.sealed_by_policy`, tests, docs);
      off-grid unchanged
- [ ] 1. `packages.jsonl` writer and reader
- [ ] 2. Package-command parser, called from the hook (gate change)
- [ ] 3. Resolved versions after an install (PostToolUse; gate change)
- [ ] 4. Dependency changes in reviewed edits
- [ ] 5. Setup downloads in the package log
- [ ] 6. `vulnerability_scan` setting in `policy.yaml` (gate change)
- [ ] 7. Scanner: inventory, OSV query, cache, sealed refusal, scores
- [ ] 7a. Per-scope switches; the posture rule in `osv_query_allowed()`,
      tested for off-grid, sovereign without and with `api.osv.dev`, and
      slow / fast / superfast (OSV mocked)
- [ ] 8. Accepting a finding, with a reason, audited
- [ ] 8a. Log-only check in the hook: score and would-block level logged,
      decision unchanged (gate change)
- [ ] 8c. High or critical versions found after the fact are flagged
- [ ] 9. API endpoints
- [ ] 10. Dashboard chip, panel, scan and scope switches
- [ ] 11. Explore solutions dialog
- [ ] 12. Suggest hardening
- [ ] 13. Extension status bar shows the highest score
- [ ] 13a. System-package settings in `policy.yaml` (gate change)
- [ ] 13b. Installed-package reader per distribution family
- [ ] 13c. System scan: batches, daily limit, fixable-only, distro ratings
- [ ] 13e. Dashboard: System group, its switch, two-part chip
- [ ] 13f. Hardening suggestion for system packages (admin command, text)
- [ ] 14. Docs, README note, manual
- [ ] 15. Live check with a known-vulnerable dependency; version 0.5.0

## Tasks - v0.6.0

- [ ] 1. Install guard: policy setting, router check, hook refusal (gate
      change)
- [ ] 2. Weakening the guard needs a confirmation; reported WEAKENED
- [ ] 3. System install guard using the package manager's simulation
      (gate change)
- [ ] 4. System guard settings in `policy.yaml` (gate change)
- [ ] 5. Guard toggles (blue / red border), severity drop-downs, legend
- [ ] 6. Reviewed edits adding an over-limit dependency are refused in
      block mode
- [ ] 7. Docs, manual; version 0.6.0
- [ ] 8. Live check

## Decided (Rob, 2026-11-29)

- Scan the package log, the project folder and AI-Paladin's own
  environment by default, each switchable; system packages too.
- The OSV.dev lookup is on by default and switchable. The whole system
  package list is included, with its own switch.
- v0.5.0 logs installs and does not block; the guard is v0.6.0, a toggle
  defaulting to block.
- System findings count only when a fix is available (switchable).
- The top bar shows project and system scores side by side.

## Decided (Rob, 2026-11-30)

- The package log and CVE panel are part of v0.5.0, on
  `feature/v0.5.0-off-grid-posture`.
- Sovereign does not block `ai-paladin setup` or model downloads; they are
  still logged and scanned, log-only. Off-grid stays loopback only.
- Off-grid sends nothing to OSV.dev. Sovereign queries OSV.dev only when
  `api.osv.dev` is on `internet_access.allow_domains`. Slow, fast and
  superfast query normally.

## Tabled, to ask again when work starts

Set aside by Rob on 2026-11-29 so v0.4.0 can be finished first. Question 1
is asked again when v0.5.0 starts; questions 2 to 4 when v0.6.0 starts.
The working answers are recommendations, not decisions.

1. Offline vulnerability database for off-grid nodes: raised again
   2026-11-30, still deferred to a later release; not yet confirmed by
   Rob.
2. v0.6.0: which severity the guard allows by default (working answer:
   medium, so 7.0 and up is blocked; to be checked against the v0.5.0
   log).
3. v0.6.0: when the guard cannot get an answer (working answer: allow and
   log as not checked, with a strict setting).
4. v0.6.0: a finding with no CVSS score (working answer: over the limit).
