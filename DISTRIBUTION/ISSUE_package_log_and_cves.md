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
- [ ] 8. Accepting a finding, with a reason, audited
- [ ] 9. API endpoints
- [ ] 10. Dashboard chip, panel, toggle
- [ ] 11. Explore solutions dialog
- [ ] 12. Suggest hardening
- [ ] 13. Extension status bar shows the highest score
- [ ] 14. Docs, manual, version 0.5.0
- [ ] 15. Live check with a known-vulnerable dependency

## Open questions

1. Scan the package log, the project folder and AI-Paladin's own
   environment by default?
2. Is sending package names and versions to OSV.dev acceptable by default?
3. Should the hook ever block a known-critical install, or only log it?
4. Scan system packages (apt, dnf), or only log them for now?
5. Offline vulnerability database for sovereign nodes: now or later?
