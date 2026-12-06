# Changelog

Software changes in ℂacheℝefresh's AI-Paladin. The version in the
repo-root `VERSION` file is shared by the pip package, the VS Code
extension and, when it exists, the Ubuntu package.

Document-set changes (pitch deck, configuration manual) are in
`CHANGES.md` under each set in
`ai-paladin/HUMAN_C_SUITE_DOCUMENTATION/`.

## 0.5.0 - 2026-11-30

Five postures, a package log, and a vulnerability scan that reports and
does not block. Built on `feature/v0.5.0` (the postures first, on
`feature/v0.5.0-off-grid-posture`); not yet released. `VERSION` is 0.5.0.
The configuration manual is incremented to v0.5.0 (26 pages).

**Changes a v0.4 user will notice**

- **Five postures, most restrictive first: `off-grid` > `sovereign` >
  `slow` > `fast` > `superfast`.**
- **`off-grid` is the old `sovereign`.** The egress guard is armed
  process-wide, loopback only, DNS included; BIG-AI is unreachable and the
  on-prem model's internet access is forced off.
- **`sovereign` now means what the docs described:** BIG-AI is blocked (at
  routing, at approval and at the gateway), and the on-prem model's internet
  access setting is honoured (off, read-only, or read/write including POST,
  PUT and PATCH) through the keyword gate, the method classes and the audit
  log, but only to hosts on `internet_access.allow_domains`. The egress
  guard gets an allowlist scope for it. An empty list under sovereign allows
  no host.
- **Upgrades never loosen a posture.** A `policy.yaml` without
  `posture_schema: 2` is read the old way: its `sovereign` mode,
  `lock_mode: sovereign` and `mode: sovereign` become `off-grid`, logged at
  every boot (topic `posture.migrated`). The file is not rewritten. Choosing
  the new sovereign is explicit and audited.
- **`policy.local.yaml`** in the settings folder may narrow `policy.yaml`
  (stricter pin or start, lower internet access, a further `allow_domains`
  filter, lower limits), never widen it. A widening or unknown key stops the
  router from starting. Gitignored and never packaged; a placeholder-only
  example ships as `router/policy.local.example.yaml`.
- **Sovereign no longer refuses `ai-paladin setup` or a model download.**
  Each still needs its own confirmation and is audited; only off-grid
  (armed or pinned) refuses. With sovereign armed, the Ollama archive is
  fetched by the router, so the egress guard still applies
  `internet_access.allow_domains` to it; the guard is not widened, and
  setup says when it will refuse. The hook still refuses an AI agent
  running `ai-paladin setup` or `ollama pull`.
- The dashboard, the VS Code status bar and `ai-paladin --where` show the
  five postures in order. The offline-install heading in the docs is now
  "Offline machines".

**Package log (new)**

- **`packages.jsonl`**, in the log folder beside `events.jsonl`: one line
  per package that came onto the machine through AI work. Three sources:
  install commands a Claude Code agent asks to run (the hook reads `pip`,
  `pipx`, `uv`, `poetry`, `npm`, `pnpm`, `yarn`, `cargo`, `go get`, `gem`,
  `apt`, `dnf`, `yum`, `zypper`, `apk`, `pacman`, `brew`, `snap` and
  `flatpak`, including inside `bash -c`); dependency changes in an edit the
  on-prem model proposes; and AI-Paladin's own confirmed downloads (Ollama,
  models).
- **The hook's decisions do not change.** The log is written after the
  hook has decided, with its verdict (`allowed` or `blocked`), and a failure
  in the log cannot alter the decision.
- A command usually does not say which version it installs. After an
  allowed install the version is read back from disk (no package manager is
  run) and written as a `resolved` line.
- Limits: it records what AI-Paladin can see. A person typing `pip install`
  in a terminal, a package a program fetches for itself, and other machines
  are not in it. A logged command is a request, not proof of what was
  installed. No rotation, like the other logs.

**Vulnerability scan (new). v0.5.0 does not stop a vulnerable install; it
records it and tells you.**

- **Looks up known vulnerabilities** for package versions in OSV.dev, a
  public database: packages in the package log, manifests and lockfiles in
  the project folder, and AI-Paladin's own Python environment and Ollama.
  Each scope has a switch, all on by default (`vulnerability_scan` in
  `policy.yaml`; a dashboard change is saved in `vulnerability_scan.yaml`
  in the settings folder and audited; `lock: true` removes the controls).
- **What it sends, and when it sends nothing.** A query sends package
  names, versions and the ecosystem, and nothing else. **Off-grid sends
  nothing. Sovereign sends nothing unless `api.osv.dev` is on
  `internet_access.allow_domains`.** One function decides it
  (`vulns.osv_query_allowed`); when it says no, no request is built and the
  last results are shown, marked not refreshed. A package whose name
  matches a protected keyword is never sent. What is sent is counted as
  egress in the metrics.
- **Severity** is the CVSS base score calculated from the record's v3
  vector, with its band; a record with only a stated rating gets the band
  and no number; anything else is "unscored". Nothing is guessed.
- **The hook asks, and does not block.** For an install command that pins
  a version, the hook asks the running router what is known and writes the
  score and `would_block_at` on the package-log line. The hook's decision
  is unchanged; a high or critical answer raises a warning notification.
  A version only known after the install (unpinned, or pulled in by
  another package) raises a critical one when it is read back.
- **A finding can be accepted** or marked not applicable, with a written
  reason. That is audited, shown, and reported at every start.
- A reviewed edit that adds a dependency with a known vulnerability is
  shown with the warning, not refused.
- Limits: no match means "no known vulnerability on record", not "safe".
  It reports a package version, not whether the flaw is reachable. It runs
  at start, when the package list changes and on Scan now; by itself never
  more than once an hour. An offline vulnerability database is not in this
  release.

**System packages (new)**

- **Installed system packages are scanned too**, as a separate group with
  its own score, once a day and on Scan now: Debian, Ubuntu, Alpine, Rocky
  Linux and AlmaLinux. Any other distribution is reported as "not scanned
  on this distribution", never as clean.
- Read-only and no sudo: the dpkg and apk databases are read as files, and
  RPM through `rpm -qa`. AI-Paladin never installs, upgrades or removes a
  system package.
- Settings under `vulnerability_scan.system_packages`: `log` (write system
  installs an AI agent asks for to the package log), `scan`,
  `fixable_only` (on: a finding counts only when the distribution has
  published a fix; the others are listed, not counted) and `lock`.
  Switching `scan` off from the dashboard takes a confirmation, is audited
  and is reported WEAKENED at every start.
- The same rules as the project scan: nothing sent under off-grid, nor
  under sovereign unless `api.osv.dev` is allowed; protected names never
  sent. A distribution's own rating is used when a record has no score,
  labelled "distro rating".
- The top bar shows both: `CVE 9.1 critical · system 7.8 high`.

**Found on the first real scan, and fixed before release**

- **Unread records are never a clean result.** A machine can match
  thousands of records (about 12,000 on the Ubuntu desktop this was tried
  on), and the scan reads them one at a time. The scan now reads a few
  hundred, then carries on in the background until none are left, showing
  progress. While any are unread the chip says so (`system 4000 not read
  yet`) and never "none known".
- **Python packages installed by the system's package manager are left to
  the system scan.** A distribution fixes a flaw without changing the
  upstream version number, so judging Ubuntu's `pillow 10.2.0` as PyPI's
  reported flaws that were already fixed. The panel says how many were
  left out, and says so if the system scan is off or not available.
- Stored records keep only the entries for this machine's release, and the
  panel reads the results file once per change, not on every refresh.

**New arrivals are looked up at once, and you are told when it gets worse**

- Within seconds of a package arriving through AI work (a new package-log
  line, or a project lockfile changing), the router asks about the new
  versions only. Not held to the once-an-hour limit, since only the new
  names are sent; the posture rule still decides whether anything is.
- **"Vulnerabilities just got worse: 9.8 critical, was 6.1 medium"** when
  the project's worst known score rises, naming the package and its fix;
  and a message for any other new high or critical. As a card in the
  chat, a pulse on the chip, a notification, and a warning in VS Code.
- A live end-to-end test of that path runs on GitHub on every push
  (`tests/test_live_alert.py`, the "live vulnerability alert" job): the
  one test that reaches the real database.
- The top bar shows the project summary only; the system summary is in
  the Vulnerabilities panel. The chip leads with the highest score and
  names unscored findings beside it (`CVE 10.0 critical (+2 unscored
  known)`); the system summary leads with the worst known finding even
  when it has no fix (`system 10.0 critical, no fix yet · 1 fixable`).

**Dashboard: the Vulnerabilities panel (new)**

- **A chip in the top bar** beside the posture: the highest score among
  open findings, project and system side by side, each a colour with its
  word (`CVE 9.8 critical · system 7.5 high`). It says "not refreshed" when
  the posture allows no query, and "not scanned" when the scan is off.
- **Vulnerabilities**, a third fold-away menu beside Settings and Metrics:
  two groups (Project and AI-installed, System), worst first, each finding
  with its package, version, fixed version if the record names one, where
  it was seen, and links to the record (OSV, NVD, GitHub). Scan now, the
  last scan time, what is sent, the recent package log and the file paths.
- **Settings** has the scan switch, a switch per scope, and the system
  package switches.
- **Explore solutions** shows the database record word for word, and only
  then, if asked, a plain-language explanation from the on-prem model,
  labelled as the model's reading.
- **Suggest hardening** asks the on-prem model. Where the record names a
  fixed version and the package is pinned in a project manifest, the
  suggestion includes the change as a reviewed edit (a diff to accept or
  reject); otherwise it is text. For a system package it is the
  administrator's upgrade command as text with a Copy button, with a note
  when a restart or an Ubuntu Pro subscription is involved. Nothing is
  installed, upgraded or run, and the dependency list is never sent to
  BIG-AI.
- The VS Code status bar shows the same two scores beside the posture; the
  side bar shows the chip only.

**Not changed**

- The invariant: a protected-term match runs on-prem in every posture.
- The guard is process-level in both scopes, not a host firewall.
- Model downloads and `ai-paladin setup` stay refused under off-grid.

## 0.4.0 - 2026-11-29

From `pip install` to a working router, a VS Code side bar, and control
over which model each bot runs and on what resources. Built on
`feature/v0.4.0`; not yet released.

**Changes a v0.3 user will notice**

- **New licence from 0.4.0: `FSL-1.1-ALv2`** (Functional Source License
  1.1, Apache 2.0 future licence), replacing the modified Apache 2.0.
  Free to use, change and run in your own organisation; not to be offered
  as a competing commercial product or service; each version becomes
  Apache-2.0 two years after release. The dedication and statement of
  principles are kept, non-binding. 0.3.0 and earlier stay Apache-2.0.
- **Only US models, by default.** `model_origin` in `router/policy.yaml`
  restricts every bot to models whose catalog origin is US. The router
  enforces it when a model is selected, at boot, in the worker just
  before a request, and for downloads. It checks the recorded origin,
  not where weights came from. On an upgraded machine the old clerk
  model (`qwen3:0.6b`, Alibaba) is stopped until a US clerk model is
  installed; the keyword gate runs without it. The recommended clerk is
  `granite4:micro`: on `bench/clerk_triage.py` (50 labelled requests,
  one machine) it labelled 40 right at 170 ms median, against 19 at
  166 ms for `qwen3:0.6b`. Switching the rule off
  takes a confirmation, is audited, and is reported at boot as WEAKENED.
- **"The server never downloads a model" is now "never unasked".** A
  greyed-out model has a Download button; the download starts only
  after a confirmation the router issues for that one model, and never
  while the sovereign posture is armed.
- The catalog's `fallback` model is gone. A bot with no model that
  passes the rules is stopped; it never falls back to a refused model.
- Dashboard layout: Settings drops down from the top, Metrics is the
  right-hand bar; both fold away.

**New**

- `ai-paladin setup`: hardware report, a recommended model per bot, and
  - each after its own yes/no - a no-sudo install of Ollama for the
  user (checksum verified) and the model downloads. `ai-paladin
  doctor`, `ai-paladin models`, `ai-paladin models add`.
- **The setup window.** `ai-paladin setup` opens a small AI-Paladin Setup
  window (a browser in app mode with its own profile, served by the
  router at `/setup`), and `ai-paladin` opens it by itself when Ollama or
  a bot's model is missing. Same steps and code as the terminal version;
  the Ollama install sits behind a server-issued confirmation and is
  refused when sealed. No GUI toolkit and no particular browser is
  needed: without a Chromium-family browser it is a tab in the default
  browser, and under WSL a tab in the Windows default browser.
  `--terminal` keeps the questions in the terminal; `--no-window` or
  `AI_PALADIN_NO_WINDOW=1` turns the window off.
- **The VS Code extension as a starting point.** With no router running,
  the side bar offers Install (a virtual environment under
  `~/.local/share/ai-paladin/venv`, in a terminal, after a modal showing
  the exact command; no sudo) and Start, then shows the router's setup
  page, then the chat. Also as a walkthrough, *AI-Paladin: Get Started*.
  New machine-scoped settings `aiPaladin.command` and
  `aiPaladin.installCommand`; `aiPaladin.endpoint` is now machine-scoped
  too, so a workspace can no longer redirect the side bar.
- When nothing answers as Ollama and there is no system service,
  `ai-paladin` starts Ollama itself as the user and stops it on exit. A
  system service is never started or reconfigured.
- Hardware probe and model fit: tiers, estimated speed (labelled),
  "best for coding here".
- Per-bot settings for sentry, clerk and the on-prem bot: model, cores,
  GPU share, context, and a RAM budget the router enforces. Bots can
  share one model. A GPU on/off switch.
- Custom models in `custom_models.yaml`.
- K/V cache compression (`q8_0` / `q4_0`) with its saving shown as
  measured, calculated, or - for TurboQuant, which is not running - an
  estimate.
- VS Code extension: side-bar chat, the open folder registered as a
  corpus, and reviewed edits applied only on Accept. The router never
  writes a project file.
- Metrics lists the audit files with full paths.
- `GET /api/hardware`, `GET`/`POST /api/bots`, `POST /api/models/pull`,
  `/api/models/custom`, `/api/workspace`, `/api/edits/result`.

**Security**

- Corpus file reads resolve symlinks before the path check.
- The Claude Code hook refuses an agent's `ai-paladin setup` and
  `ollama pull`.
- The console's messages to and from the editor are bound to an
  editor-webview origin.

**Not done, stated**

- The US clerk and sentry replacement models have not been measured on
  this hardware.
- The extension's side bar and diff have been tested against a stand-in
  editor, not in a real VS Code window.
- `ai-paladin setup` has been tested with stand-ins for the network and
  Ollama, not against the real release archive.
- No service-wide hard memory cap, and no real TurboQuant backend; both
  are noted in `ai-paladin/docs/ROADMAP.md` section 8.

## 0.3.0 - 2026-11-28

The distribution release. First version intended to ship as a pip
package. Numbered 0.3.0 so it lines up with the pitch-deck and manual
series (v0.1, v0.2, and the v0.3 manual).

- Settings layers, the `ai-paladin` command, a user configuration
  folder and the first configuration manual (2026-11-24).
- Wheel packaging: shipped defaults travel as `ai_paladin/_shipped/`
  package data; clean-venv wheel install in CI on Python 3.12 and 3.13
  (PR #6, 2026-11-27 and 2026-11-28).
- Router API: Host allowlist, Origin check, JSON only, per-start token
  (PR #6).
- Known PreToolUse hook bypasses pinned as expected failures (PR #6).
- Project folder renamed from `ai-org-router/` to `ai-paladin/` (PR #7,
  2026-11-28).
- PreToolUse hook hardened (PR #8, 2026-11-28): unwraps nested shells;
  resolves quoting, variables and symlinks; checks files that shell
  commands and agent-written scripts write; covers WebFetch, WebSearch,
  Task/Agent and MCP tools; refuses edits to AI-Paladin policy files
  and to the hook's own code; opt-in `hook.yaml` settings
  `shell_writes_enforce_allow` and `scripts_may_read_env_files`.
  Documented as a hardened guardrail, not a security boundary.
- Uninstaller (PR #9, 2026-11-28): `ai-paladin-hook --install` records
  each hook entry it adds; `ai-paladin uninstall` lists them, asks
  "Do you want me to remove the hooks I added outside of python?(Y/n)",
  and removes only unchanged entries it recorded. It does not run pip.
- One `VERSION` file at the repository root. Documentation lives only
  under `ai-paladin/HUMAN_C_SUITE_DOCUMENTATION/`, with `latest/` and
  frozen prior versions. The v0.3.0 configuration manual files are
  `USER_CONFIG_MANUAL.html` and `USER_CONFIG_MANUAL.pdf`; frozen
  earlier versions keep the `USER_CONFIG_DECK` names.
- Agent conventions and the work queue live at the repo root in
  `AGENTS.md`, `CLAUDE.md` and `HANDOFF.md`, outside the pip package.
- Pip release workflow (`.github/workflows/release.yml`) uses PyPI
  Trusted Publishing. The TestPyPI dry-run and production steps are
  in `docs/RELEASING.md`.

## 0.2.0 - 2026-11-22

- Multiple on-prem models, with weights kept per machine and gitignored
  (PR #3).
- On-prem internet-access modes: isolated, read-only (RAG) and
  read/write (bot), including HTTP method enforcement (PR #3).

## 0.1.0 - 2026-08-14

- Initial repository, licence and scaffolding (PR #1, 2026-07-15).
- First working MVP: on-prem router, gates, demo UI and pitch deck
  v0.1 (PR #2; MVP commit 2026-08-14, merged 2026-11-18).
