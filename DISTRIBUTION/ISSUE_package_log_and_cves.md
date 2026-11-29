<!-- Title: Package log and vulnerability (CVE) panel - v0.5.0 -->

## Summary

Log the packages that arrive through AI work (BIG-AI agents and the
on-prem bot), scan them for known vulnerabilities, show the highest open
CVSS score in the dashboard's top bar, and offer **Explore solutions** and
**Suggest hardening** for the worst finding.

Planned for v0.5.0, after v0.4.0 is merged. Full design and limits:
`ai-paladin/docs/ROADMAP.md`, section 10, on branch
`feature/package-log-and-cve-panel`.

## What it will do

- **Package log** (`packages.jsonl`): install commands a Claude Code agent
  asks to run (seen by the hook), dependency changes the on-prem model
  proposes as reviewed edits, and AI-Paladin's own downloads.
- **Vulnerability scan**: on by default, a setting in `policy.yaml` with a
  dashboard toggle. Queries OSV.dev for the package versions it knows
  about; runs at start, on change and on a Scan now button, not as a live
  feed. Refused in the sovereign posture.
- **Install guard**: a toggle, **block** by default, with a drop-down for
  the highest severity an install may carry and still go ahead (always
  logged). In block mode, an AI agent's install command, or an on-prem edit
  adding a dependency, is refused when the named version is over that
  level. Switching to log-only or raising the level needs a confirmation
  and is reported as WEAKENED.
- **System packages** (apt, dnf, zypper, apk, pacman): the same treatment
  as a separate scope with its own settings and the same defaults - logged,
  scanned (the installed system, at most daily), and guarded with its own
  block / log-only toggle and severity drop-down. The system guard runs
  the package manager's own simulation first, so it checks everything an
  install would bring in before anything is installed. Fixes are shown as
  a command for an administrator; AI-Paladin never runs sudo.
- **Colours**: the guard toggle has a blue border when on (protected) and a
  red border when off (vulnerable); green means active. The drop-down's
  levels run red (critical), orange, amber, yellow, blue (none allowed).
  Every colour comes with words.
- **Top bar**: the highest open CVSS score, for example `CVE 9.1 critical`.
  Fix or accept the 9 and it shows the next one down.
- **Vulnerabilities panel**: a third fold-away menu listing findings worst
  first, each linked to its CVE record.
- **Explore solutions**: a dialog explaining the highest finding, from the
  database record, with an optional on-prem explanation.
- **Suggest hardening**: on-prem advice; where a fixed version exists, the
  manifest change as a reviewed edit a person accepts or rejects.

## What it will not do

- See packages a person installs by hand in a terminal.
- Prove what was installed from the command alone (resolved versions come
  from lockfiles afterwards).
- Block a person installing by hand, or judge an install with no version
  pinned before it runs (those are scanned afterwards and flagged).
- Scan system packages on a distribution the database does not cover, or
  software installed by hand outside the package manager.
- Find flaws in your own code, or call anything "safe".
- Install, upgrade or remove anything by itself.

## Tasks

- [ ] 0. Open questions answered (see ROADMAP section 10)
- [ ] 1. `packages.jsonl` writer and reader
- [ ] 2. Package-command parser, called from the hook (gate change)
- [ ] 3. Resolved versions after an install (PostToolUse; gate change)
- [ ] 4. Dependency changes in reviewed edits
- [ ] 5. Setup downloads in the package log
- [ ] 6. `vulnerability_scan` setting in `policy.yaml` (gate change)
- [ ] 7. Scanner: inventory, OSV query, cache, sealed refusal, scores
- [ ] 7a. Per-scope switches; nothing sent when sovereign (tested)
- [ ] 8. Accepting a finding, with a reason, audited
- [ ] 8a. Install guard: policy setting, router check, hook and edit
      refusal (gate change)
- [ ] 8b. Weakening the guard needs a confirmation; reported WEAKENED
- [ ] 8c. Over-limit versions found after the fact are flagged
- [ ] 9. API endpoints
- [ ] 10. Dashboard chip, panel, toggle
- [ ] 10a. Guard toggle (blue / red border), severity drop-down, legend
- [ ] 11. Explore solutions dialog
- [ ] 12. Suggest hardening
- [ ] 13. Extension status bar shows the highest score
- [ ] 13a. System-package settings in `policy.yaml` (gate change)
- [ ] 13b. Installed-package reader per distribution family
- [ ] 13c. System scan: batches, daily limit, fixable-only, distro ratings
- [ ] 13d. System install guard using the package manager's simulation
      (gate change)
- [ ] 13e. Dashboard: System group, second toggle and drop-down, two-part
      chip
- [ ] 13f. Hardening suggestion for system packages (admin command, text)
- [ ] 14. Docs, manual, version 0.5.0
- [ ] 15. Live check with a known-vulnerable dependency

## Open questions

1. Decided: scan the package log, the project folder and AI-Paladin's own
   environment by default, each with its own switch.
2. Decided: sending package names and versions to OSV.dev is on by
   default and switchable; in the sovereign posture nothing is sent to
   anyone. The README must say so.
3. Decided: the guard is a toggle, default block. Open: which severity it
   allows by default (recommended: medium, so 7.0 and up is blocked).
4. When the guard cannot get an answer (sealed, offline, timeout): refuse
   the install, or allow and log it as not checked?
5. A finding with no CVSS score: over the limit, or under it?
6. Offline vulnerability database for sovereign nodes: now or later?
7. Decided: system packages get the same treatment, with their own
   controls. Open: count only findings the distribution has fixed
   (recommended: yes)?
8. Top-bar chip: project and system scores side by side (recommended), or
   one number?
9. Is sending the whole system package list to OSV.dev acceptable by
   default?
