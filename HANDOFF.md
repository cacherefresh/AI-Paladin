# Handoff

The current work queue for ℂacheℝefresh's AI-Paladin, so any tool
(Claude Code, a Grok Bot, or a person) can pick up the next step.
Shared conventions are in [AGENTS.md](AGENTS.md). Update this file
when the queue changes.

Last updated: 2026-11-30, America/New_York.

Agents do not merge pull requests and do not publish packages. Rob
reviews and merges, and only Rob uploads to TestPyPI, PyPI, a PPA or
the VS Code Marketplace.

## Current state

- Repository: `https://github.com/cacherefresh/AI-Paladin`
- Default / release branch: `sanctuary` (head `d53c3c3`, "Merge pull
  request #4 from cacherefresh/feature/distribution-init").
  [PR #13](https://github.com/cacherefresh/AI-Paladin/pull/13) put
  `release.yml` on sanctuary so the workflow can be started;
  [PR #4](https://github.com/cacherefresh/AI-Paladin/pull/4) then
  merged the distribution work, after the TestPyPI dry run.
- Integration branch: `development` (lowercase), created by Rob on
  2026-11-28 from sanctuary. New work is cut from `development`.
  Bots and Claude Code open PRs into `development` only. Rob
  reviews and merges those PRs, and only Rob promotes `development`
  into `sanctuary`. As of 2026-11-28, `development` is ahead of
  sanctuary (docs, logo, CI allowlist).
  [PR #18](https://github.com/cacherefresh/AI-Paladin/pull/18) is
  the open promotion into sanctuary.
- Release gate (standing rule, 2026-11-28): before any merge of
  `development` into `sanctuary`, the current development build
  must be published to TestPyPI and smoke-tested on a separate,
  clean Ubuntu machine with Python (not the development machine).
  Only then may Rob promote with a merge commit, then tag
  `v<VERSION>` on sanctuary to publish to PyPI. The merge itself
  does not publish. If the clean-box test fails, fix on a
  `bugfix/` branch into `development` and redo TestPyPI with
  `prerelease=rc1`. Details are in `docs/RELEASING.md`.
- Snapshot branch: `feature/distribution-init-snapshot`, frozen at
  `cbc9355` ("Safe uninstall: hook removed everywhere before the
  package"), taken so a later PR that breaks working code can be
  compared against it. Do not treat it as the tip of current work.
- Historical: distribution work lived on `feature/distribution-init`
  and was merged into sanctuary via PR #4 on 2026-11-28. That
  integration branch is gone on origin. PRs merged into it earlier
  the same day were
  [PR #8](https://github.com/cacherefresh/AI-Paladin/pull/8)
  (hook hardening),
  [PR #9](https://github.com/cacherefresh/AI-Paladin/pull/9)
  (uninstaller), and
  [PR #10](https://github.com/cacherefresh/AI-Paladin/pull/10)
  (versioning v0.3.0, docs consolidation, v0.3.0 manual PDF named
  `USER_CONFIG_MANUAL`).
- Branch names for new work: `feature/...` or `bugfix/...` only,
  cut from `development`. Rob always merges, using the ruleset
  bypass checkbox when required.
- Version: `0.5.0` (root `VERSION` file) on `feature/v0.5.0`;
  `development` and `sanctuary` are at `0.4.0`, which is released, until
  that branch is merged. See (j).
- v0.4.0 work: branch `feature/v0.4.0`, cut from `development`,
  committed locally by Claude Code on 2026-11-29 (nine steps: hardware
  probe and fit; per-bot models and sliders; the US-only model rule;
  confirmed downloads and custom models; `ai-paladin setup` and Ollama
  without sudo; K/V cache compression; the dashboard layout; the VS
  Code side bar and reviewed edits; docs, manual and version). Rob
  pushes it and opens the PR into `development`. What is in it is in
  `CHANGELOG.md`. What is still open is under "(e2)" below.
- TestPyPI: `ai-paladin` 0.3.0 is at
  https://test.pypi.org/project/ai-paladin/ . Production PyPI has
  not been published yet.

## Work queue (in order)

### (a) Build the v0.3.0 configuration manual PDF

**Done 2026-11-28.** The PDF was built on `feature/versioning-v0.3`
(16 pages, A4 landscape) and merged in PR #10. Slide 15 ran off the
page, so its layout was changed (CSS and card order only, no
wording). `PITCH_DECK/` was not touched. The files in `latest/` are
named `USER_CONFIG_MANUAL.html` and `USER_CONFIG_MANUAL.pdf`. Frozen
`v0.2/` still uses `USER_CONFIG_DECK`.

The steps below stay as the procedure for the next rebuild.

**Prerequisites**

- Google Chrome or Chromium. The script looks on `PATH` for
  `google-chrome`, `google-chrome-stable`, `chromium` and
  `chromium-browser`, and also for the usual macOS app paths
  (`/Applications/Google Chrome.app/Contents/MacOS/Google Chrome` and
  the Chromium equivalent).
- Optional: `pdfinfo` (poppler-utils) so the script can print a page
  count. The PDF is still written without it.
- Optional: `timeout` (GNU coreutils). On macOS the script still
  runs Chrome if `timeout` is not installed.
- No extra fonts to install. The HTML uses the system font stack and
  does not fetch webfonts. Printing is a local `file://` load; no
  network is required.

**Safe command (manual only; does not touch a pitch deck)**

From the repository root, on a `feature/` branch off `development`:

```bash
ai-paladin/HUMAN_C_SUITE_DOCUMENTATION/build_pdfs.sh --manual
```

`--manual` rebuilds only
`USER_CONFIG/latest/USER_CONFIG_MANUAL.html`. It will not write a
pitch-deck PDF. Do not pass a `PITCH_DECK/` path, and do not use a
plain `./build_pdfs.sh` if you want to be certain the deck is left
alone. (A plain run also keeps an existing `PITCH_DECK/latest` PDF,
but `--manual` is the invocation to use.)

**Expected output**

`ai-paladin/HUMAN_C_SUITE_DOCUMENTATION/USER_CONFIG/latest/USER_CONFIG_MANUAL.pdf`

**How to verify**

```bash
# The new PDF exists and has pages
pdfinfo ai-paladin/HUMAN_C_SUITE_DOCUMENTATION/USER_CONFIG/latest/USER_CONFIG_MANUAL.pdf
# Only the manual PDF should be new. Pitch decks must be unchanged:
git status -- ai-paladin/HUMAN_C_SUITE_DOCUMENTATION/
git diff --stat -- ai-paladin/HUMAN_C_SUITE_DOCUMENTATION/PITCH_DECK/
```

`PITCH_DECK/` must show no changes. If it does, discard those
changes; do not commit them. Pitch decks are never edited by agents.

**Commit and PR**

Open a new `feature/` branch from `development` and a PR into
`development`. Rob reviews and merges.

### (b) TestPyPI dry run

**Done 2026-11-28.** GitHub Actions
[run 46163165656](https://github.com/cacherefresh/AI-Paladin/actions/runs/46163165656)
published `ai-paladin` 0.3.0 (wheel and sdist) to TestPyPI. A clean
virtual environment install was verified: `ai-paladin --version`
printed `ai-paladin 0.3.0`, `--help` exited 0, and
`ai-paladin-hook --status` exited 0. The production PyPI job was
skipped, as intended.

The first `workflow_dispatch` attempt could not start until
`release.yml` existed on the default branch. PR #13 put that file
on sanctuary so the workflow could be registered. The Lead Engineer
GitHub App has no permission to start workflow runs, on purpose, so
only Rob starts a release from the Actions tab.

The click-by-click steps for a later TestPyPI upload (or a redo)
are in **`docs/RELEASING.md`**. TestPyPI will not accept a second
upload of version 0.3.0. If a redo is needed, do not change the
committed `VERSION` file (it must stay `X.Y.Z`). Re-dispatch with
`prerelease=rc1` to upload `0.3.0rc1` instead.

A later production PyPI release uses the same workflow on a `v0.3.0`
tag, after the `pypi` Trusted Publisher is registered, and waits for
Rob's approval on the `pypi` environment. That is not this step.

### (c) Merge `feature/distribution-init` into `sanctuary`

**Done 2026-11-28.** Rob retitled and merged
[PR #4](https://github.com/cacherefresh/AI-Paladin/pull/4) into
sanctuary after the TestPyPI dry run. sanctuary and `development`
are at `d53c3c3`.

### (d) Rob creates the `development` branch

**Done 2026-11-28.** The branch is `development` (lowercase), cut
from sanctuary at `d53c3c3`. Later feature work PRs into
`development`, which then flows into `sanctuary` when Rob promotes
it. The earlier working name `DEVELOPMENT` (all caps) is not used.

### (e) VS Code extension

**Built on `feature/v0.4.0` (2026-11-29), not yet tried in a real VS
Code window.** The extension has the side-bar chat, workspace folder
registration and reviewed edits, plus the icon, licence copy and
repository links. Remaining Marketplace work is in
`DISTRIBUTION/CHECKLIST.md` section 2 (a local `.vsix` build and
install, Rob's publisher registration and publish). The extension
version in `vscode/ai-paladin/package.json` must keep matching the
root `VERSION` file (0.4.0 on the branch).

### (e2) Open items on `feature/v0.4.0`, before it is released

These need a running Ollama, a network download or a VS Code window,
which the session that wrote the code did not use. Each is a check,
not new code, unless it fails.

1. **US clerk models: measured 2026-11-29** with
   `bench/clerk_triage.py` (50 labelled requests, the clerk's own
   prompt; results in `bench/clerk_results.jsonl`): `granite4:micro`
   40/50 at 170 ms median, `phi4-mini` 35/50 at 251 ms,
   `qwen3:0.6b` (the old clerk) 19/50 at 166 ms, `granite4:350m`
   14/50 at 136 ms. The catalog's clerk entries are reordered to
   match, so `granite4:micro` is recommended. Limits: a 50-request
   bench set, not real traffic, on one machine. Still open:
   `granite-embedding:30m` and a `sentry_threshold`, if a US-vendor
   sentry is wanted beyond `all-minilm`. Also worth a look: every
   model sent several `qa.answer` requests to the wrong label, which
   points at the clerk's prompt, not the model.
2. **Check two Ollama behaviours the code assumes**, against the
   installed version: (a) two bots on one model with the same
   load-time options do not make it reload; (c) `OLLAMA_KV_CACHE_TYPE=q8_0`
   with `OLLAMA_FLASH_ATTENTION=1` lowers the memory `/api/ps` reports
   (needs the service's environment changed, which takes an
   administrator here). Confirmed 2026-11-29 on Ollama 0.30.10:
   (b) `/api/ps` reports `context_length`.
3. **Run `ai-paladin setup` for real** on a machine without Ollama
   (the release gate machine is the place): the archive URL, the
   `sha256sum.txt` format and unpacking with `tar --zstd` are from
   Ollama's documentation and release page, and were tested only with
   stand-ins. Do it once in the setup window (it should open by itself
   on a desktop; check it opens as a small app window, Install Ollama
   asks to confirm, the log fills, a model downloads) and once with
   `--terminal`. The window was checked only as a headless screenshot. The
   default-browser tab and the WSL path (Windows browser through
   `wslview` / `explorer.exe`, address `localhost`) are tested with
   stand-ins only; nobody has run them on a Firefox-only desktop or
   under WSL.
4. **Try the extension in VS Code**: `npx @vscode/vsce package` in
   `vscode/ai-paladin/`, install the `.vsix`, open a scratch folder,
   start `ai-paladin`, ask for a change, accept one edit and reject
   another. Confirm the side bar loads the console (VS Code's webview
   content policy is the risk) and that the workspace is registered.
   Then the starting-point flow, with no router installed (the clean
   box): the walkthrough opens once; Install shows the command in a
   modal and runs it in a terminal; Start runs `ai-paladin --no-window`;
   the side bar turns into the setup page by itself and then the chat.
   Only the command building, the confirm-before-run and the pages'
   content are tested (node, stand-in `vscode`); the terminal, the
   walkthrough and the page switching have never run in VS Code. Two
   things to look for: whether `python3 -m venv` works on the clean box
   (Ubuntu ships it as the separate `python3-venv` package, which needs
   an administrator), and that the package name resolves (it is on
   TestPyPI only until you publish; set `aiPaladin.installCommand` to
   the TestPyPI pip line to try it before then).
5. **Rob reviews two gate changes**: the new `model_origin` section
   and notification topics in `router/policy.yaml`, and the two block
   patterns added to `security/policies/commands.yaml`
   (`ai-paladin setup`, `ollama pull`).

### (e3) Package log and vulnerability panel (v0.5.0), install guard (v0.6.0)

**The v0.5.0 part is built (2026-11-30); see (j).** The install guard
(v0.6.0) is planned, not built. The plan and its todo lists are
`ai-paladin/docs/ROADMAP.md` section 10. The matching GitHub issue text is
`DISTRIBUTION/ISSUE_package_log_and_cves.md`.

Decided by Rob on 2026-11-29: v0.5.0 logs and scans and does not block
an install; the install guard (a toggle defaulting to block, a
severity drop-down, the same for system packages) is v0.6.0. All four
scan scopes are on by default and each has a switch. System findings
count only when a fix exists, and the top bar shows project and system
scores side by side.

Decided by Rob on 2026-11-30:

- What the scan sends, by posture: off-grid sends nothing to OSV.dev;
  sovereign queries only when `api.osv.dev` is on
  `internet_access.allow_domains`; slow, fast and superfast query
  normally. One function decides it (`osv_query_allowed()`), and the
  README must say what is sent and when nothing is.
- Sovereign does not block `ai-paladin setup` or model downloads (still
  confirmed, audited and logged). Off-grid stays loopback only. Built:
  task S1.
- The offline vulnerability database was raised again: deferred to a
  later release, not yet confirmed by Rob.

Still tabled: three install-guard questions (ask when v0.6.0 work
begins). The working answers in the plan are recommendations only.

### (f) Ubuntu PPA

After the VS Code work, add Debian packaging on its own `feature/`
branch off `development`. `debian/changelog` (or the same file under
`packaging/`, `DISTRIBUTION/` or `ubuntu/`) must match the root
`VERSION` file. `ai-paladin/tests/test_version.py` fails if they
drift. Other steps are in `DISTRIBUTION/CHECKLIST.md` section 5.
Only Rob creates the Launchpad account, signs the Code of Conduct,
and uploads with `dput`.

### (g) Required CI checks on the rulesets

After the merges above, Rob adds the four CI checks as required
status checks on the rulesets that protect `sanctuary` and
`development`:

- `tests (Python 3.12)`
- `tests (Python 3.13)`
- `wheel installs into a clean venv (Python 3.12)`
- `wheel installs into a clean venv (Python 3.13)`

Do not add these on web-os. Rob merges with the bypass checkbox
until the checks are in place, and can still bypass afterwards as
repository admin.

### (h) Re-run `ai-paladin-hook --install` where the hook is installed

This can be done now; it does not have to wait for (e)-(g). PRs #8
and #9 already changed install recording and hook behaviour, and
asked for a re-install so fingerprints are stored. On each machine
where the hook was installed:

```bash
ai-paladin-hook --install            # this project
ai-paladin-hook --install --user     # if it was installed for every project
ai-paladin-hook --status
```

### (i) Release v0.4.0: release branch, TestPyPI, sanctuary, PyPI

0.3.0 is on TestPyPI and on production PyPI (tag `v0.3.0`). The
publishers and the `testpypi` / `pypi` environments work. From v0.4.0
releases go through a release branch (Rob, 2026-11-29); the full steps
are in `docs/RELEASING.md` and the rules in `AGENTS.md`, "Branches".

| # | Step | Who |
|---|---|---|
| 1 | Push `feature/v0.4.0` (all commits) | Rob |
| 2 | Open the PR `feature/v0.4.0` into `development`. Label `v0.4.0 release target`; first line `Release target: v0.4.0`. Summarise from `CHANGELOG.md` 0.4.0; list the gate changes for review (`router/policy.yaml` `model_origin` and topics; `security/policies/commands.yaml` blocks on `ai-paladin setup` and `ollama pull`; `.github/workflows/release.yml` and `ci.yml` now allow `release/v*`); and the open checks in (e2). | Grok bot (or Rob) |
| 3 | CI green; review; merge into `development` | Rob |
| 4 | Cut `release/v0.4.0` from `development` and push it | Rob |
| 5 | If the `testpypi` GitHub environment limits branches, add `release/v*` | Rob |
| 6 | Actions > Release > Run workflow, from `release/v0.4.0`, target `testpypi`, prerelease blank | Rob (the bot cannot start workflows) |
| 7 | On the clean Ubuntu box: `pip install -i https://test.pypi.org/simple/ --extra-index-url https://pypi.org/simple/ ai-paladin==0.4.0`, the smoke tests in `docs/RELEASING.md` step 3, plus (e2) items 3 and 4 | Rob |
| 8 | If step 7 fails: fix on a `bugfix/` branch cut from `release/v0.4.0`, PR into `release/v0.4.0` (label `v0.4.0 release target`); merge the release branch back into `development`; redo step 6 with `prerelease=rc1` | Grok bot fixes; Rob merges and runs |
| 9 | Open the promotion PR `release/v0.4.0` into `sanctuary`, label `v0.4.0 release target` | Grok bot (or Rob) |
| 10 | Merge it with a merge commit | Rob |
| 11 | On sanctuary: `git tag v0.4.0 && git push origin v0.4.0`; approve the `pypi` environment | Rob |
| 12 | Merge `sanctuary` back into `development`. Keep `release/v0.4.0`: release branches stay forever | Rob |
| 13 | Check `pip install ai-paladin==0.4.0` from PyPI; the README logo appears (it loads from the `v0.4.0` tag, so it is broken until step 11) | Rob |
| 14 | VS Code Marketplace: `npx @vscode/vsce publish` with a short-lived Marketplace PAT, after step 11 (the extension's Install button installs from PyPI) | Rob |

Meanwhile `development` is open for v0.5.0 from step 4 on.

Two things to watch:

- **The licence identifier.** 0.4.0 is the first upload with
  `License-Expression: FSL-1.1-ALv2`. It is on the SPDX list and the
  local build accepts it, but TestPyPI is the first place PyPI's own
  check runs. If step 6 is rejected for the licence, stop and tell
  Rob; do not change the licence to get past it.
- **No second upload of a version.** A TestPyPI redo uses
  `prerelease=rc1`, never a `VERSION` change. Do not pass
  `prerelease` on a tag.

### (j) v0.5.0: postures, package log, vulnerability scan (built; PR to open)

**Built 2026-11-30 by Claude Code on `feature/v0.5.0`** (cut from
`development` after PR #26, the postures, was merged). `VERSION` is 0.5.0.
What is in it: `CHANGELOG.md` 0.5.0. The plan it was built from, with a
note on each step that was built differently: `ai-paladin/docs/ROADMAP.md`
section 10. The work is six feature branches merged into `feature/v0.5.0`
(local merges, each a merge commit):

| Branch | Roadmap steps |
|---|---|
| `feature/v0.5.0-sovereign-allows-setup` | S1 |
| `feature/v0.5.0-package-log` | 1 to 5 |
| `feature/v0.5.0-cve-scan` | 6 to 9 |
| `feature/v0.5.0-system-packages` | 13a to 13c |
| `feature/v0.5.0-vulnerabilities-panel` | 10 to 13, 13e, 13f |
| `feature/v0.5.0-docs-version` | 14, 15, version 0.5.0, manual v0.5.0 |

**Next steps**

| # | Step | Who |
|---|---|---|
| 1 | Push `feature/v0.5.0` (the six branches need not be pushed; their commits are in it) | Rob |
| 2 | Open one PR, `feature/v0.5.0` into `development`. Label `v0.5.0 release target`; first line `Release target: v0.5.0`. Summarise from `CHANGELOG.md` 0.5.0 and list the gate changes below | Grok bot (or Rob) |
| 3 | Review, CI green, merge | Rob |
| 4 | Release as for v0.4.0, item (i): cut `release/v0.5.0`, TestPyPI, the clean Ubuntu machine, `sanctuary`, tag `v0.5.0` | Rob |

**Gate changes for Rob's review** (agents do not approve their own gate
changes):

1. `router/policy.yaml`: the new `vulnerability_scan` section (with
   `system_packages`) and the `vulns` notification topic. Nothing existing
   was changed.
2. `ai_paladin/hook.py`: after it has decided, the hook writes the package
   log; for a pinned version it asks the running router what is known
   (loopback, its own single-purpose token) and writes the answer on the
   log line; `system_packages.log: false` stops system install lines. The
   decision does not change, and tests compare decisions with and without
   all of it. The new modules it runs were added to the hook's guarded
   code (`HOOK_CODE`).
3. `ai_paladin/server/downloads.py`, `setup_flow.py`, `setup_cmd.py`
   (task S1): sovereign no longer refuses setup or a model download; only
   off-grid does.

**Built differently from the plan** (each is on its todo line in the
ROADMAP):

- Resolved versions are read back at the hook's next call, or by the
  router, not through a PostToolUse entry. The installer and the uninstall
  manifest are untouched, and an existing install needs no `--install`.
- The scan's per-machine settings are in their own file,
  `vulnerability_scan.yaml`, not `local_models.yaml`.
- `would_block_at` is a list of the `max_allowed` levels at which the
  v0.6.0 guard would refuse the install, so each candidate default can be
  counted from the log.
- System packages are scanned on Debian, Ubuntu, Alpine, Rocky Linux and
  AlmaLinux only. Red Hat, SUSE, openSUSE, Fedora and Arch are reported as
  "not scanned on this distribution". dpkg and apk are read from their
  database files; only RPM runs a query.
- Two database records for the same flaw in the same package (sharing a
  CVE number) are shown as one finding.

**Checked, and how**

- 552 tests pass (2 skipped, as before), with OSV.dev, package managers
  and Ollama stood in for; the extension's 17 node tests pass; the wheel
  installs into a clean venv.
- The dashboard was looked at as headless screenshots with sample data,
  in a network namespace with no outside network.
- One live lookup against OSV.dev, from a script, with two public package
  names in a throwaway project and the own-environment and system scopes
  off: the chip showed `CVE 9.8 critical`, and after the worst package was
  moved to its fixed version it dropped to `CVE 7.5 high`.

**Tried on Rob's machine, 2026-11-30** (Ubuntu 24.04, everything on).
The first real scan found two defects, both fixed on `feature/v0.5.0`:
the system group said "none known" with about 11,200 matched records
unread, and 80 Ubuntu-packaged Python libraries were judged by their PyPI
version numbers. After the fix: 80 left to the system scan, the project
group down from 129 findings to 9 (all for the running Ollama), and the
system records read in the background with the count shown.

**Planned for v0.5.0, not built: scan depth.** After that scan Rob decided
(2026-11-30) that the default should not send the whole system package
list: a preference with `mod-scan` (the default: project, package log,
AI-Paladin's own packages; no system packages) and `full-sys-scan` (weekly);
four scan buttons; and a green "Suggest fixable" button that prepares every
fix and applies nothing. The plan, its todo list (steps 16 to 24) and five
open questions are in `ai-paladin/docs/ROADMAP.md` section 10, "Scan
depth". **v0.5.0 should not be released until this is built, or Rob says
otherwise**: as built today the system scan is still on by default.

**Not checked: for Rob, on a running router**

1. Open Vulnerabilities in a browser against real data: Scan now, Explore,
   Accept and undo.
2. **The first real scan sends this machine's package names and versions
   to OSV.dev** (own environment and system packages are on by default).
   That has not been run from a development session. Switch those scopes
   off first if that is not wanted here.
3. Suggest hardening with the on-prem model answering: the quality of the
   advice, and the reviewed edit for a fixed version, in VS Code.
4. The system scan on a real machine: the size of the result (a typical
   desktop has two to three thousand packages; records are read one at a
   time, up to 1500 per scan, so the first scan can take minutes), and the
   Debian, Alpine, Rocky Linux and AlmaLinux readers, which were tested
   with stand-ins only.
5. The hook's lookup with a real Claude Code session and a running router.
6. The VS Code status bar showing the two scores.

**Tabled, to ask Rob again**

- The offline vulnerability database (question 4): deferred, not yet
  confirmed by him. An off-grid node shows only results it already has.
- The three install-guard questions (8, 9, 10), when v0.6.0 begins. The
  v0.5.0 package log now records `would_block_at` for each pinned install,
  which is the evidence for the default level.

### (k) v0.7.0: the on-prem model edits files in a workspace (planned)

**Plan only (Rob, 2026-11-30); no code.** On branch `feature/v0.7.0-plan`,
cut from `feature/v0.5.0`. The plan, its todo list and the open questions
are `ai-paladin/docs/ROADMAP.md` section 11. Decided by Rob: three modes
(Ask, Accept edits, Plan); the model reads, searches, edits and loops, and
running commands is v0.8.0; the allowed directories are in
`ai-paladin.code-workspace` and must work with pip install alone; the
router writes accepted edits itself, inside the listed directories and the
scratch folder; no workspace file means scratch only; writable directories
are inside the project (outside ones are a multi-repository feature after
v0.8.0); the scratch folder is in the project and gitignored, looked after
by the extension or, with the toggle off, by the router.

It replaces two rules in `AGENTS.md` ("the router never writes a project
file", "do not add an auto-accept") with narrower ones. They are rewritten
when the code is written, with Rob's review, not before.

Before any code: ask Rob the seven open questions at the end of section 11
again. Labels `v0.7.0 release target` and `v0.8.0 release target` do not
exist yet; Rob creates them.

## How to run the tests

From the repository root, in a virtual environment (Python 3.12 or
3.13):

```bash
python3 -m venv /tmp/ai-paladin-tests
/tmp/ai-paladin-tests/bin/pip install -e .
cd ai-paladin
/tmp/ai-paladin-tests/bin/python -m unittest discover -s tests -v
```

As of 2026-11-30, on `feature/v0.5.0`, that suite is **550 passed,
2 skipped** (552 tests run). One of them,
`tests/test_vscode_extension.py`, also runs the extension's
JavaScript edit tests when `node` is installed, and skips that part
when it is not. The skips are:

- `test_debian_changelog_matches_when_present`, because there is no
  Ubuntu changelog in the tree yet.
- `test_wheel_installs_and_boots_in_a_clean_venv`, unless you set
  `AI_PALADIN_WHEEL_TEST=1`.

The two skips should remain until Debian packaging exists and until
you opt into the wheel job. Confirm the count after you run the suite,
and correct this paragraph if it has drifted.

To also run the clean-venv wheel install (CI does this on Python
3.12 and 3.13):

```bash
cd ai-paladin
AI_PALADIN_WHEEL_TEST=1 /tmp/ai-paladin-tests/bin/python   -m unittest tests.test_wheel_install -v
```

CI workflows are in `.github/workflows/ci.yml`, triggered on
`sanctuary`, `development`, `feature/**`, `bugfix/**`,
and on pull requests.
