# AGENTS.md

Conventions for coding agents working in this repository. Read this before
creating files.

## Who works on this repo

This file lives at the repository root, outside the pip package. It is
not shipped in the wheel or the sdist. The same is true of `CLAUDE.md`,
`HANDOFF.md` and `DEVELOPER_NOTES.md`.

Two kinds of tools work on this code:

- **Claude Code**, run by Rob on his own machine.
- **Grok Bot** agents, including the AI Paladin Lead Engineer bot,
  which acts on GitHub as the App `ai-paladin-lead-engineer-bot`.
  Other Grok Bots may also work in this repository.

They follow the same rules:

- Bots only create branches named `feature/...` or `bugfix/...`, cut
  from `development` (or, for a fix to a release, from
  `release/vX.Y.Z`), and open pull requests into `development` or
  into a release branch. See "Release branches" below.
  Rob always reviews and merges. Bots never merge, never push to
  `sanctuary` or `development` directly, and they never publish to
  PyPI, TestPyPI, a PPA or the VS Code Marketplace. How Rob publishes
  the pip package is in `docs/RELEASING.md`.
- Every pull request gets exactly one release-target label, such as
  `v0.4.0 release target`. A bot that opens a PR applies it itself
  when it can. See "Release-target labels on pull requests" below.
- Do not edit `router/keywords.yaml`, `router/policy.yaml` or
  `security/policies/` to make a test pass. See "The gates are data,
  not prose" below.
- Pitch decks are never changed by agents. See "Documentation home
  and frozen versions" below.
- The project version comes from the root `VERSION` file. pip, the
  VS Code extension and Ubuntu must match it. See "Versioning" below.
- Models, downloads, resource controls and edits have their own rules
  since v0.4.0. See "Models, downloads, resources and edits" below.
- The package log and the vulnerability scan have their own rules since
  v0.5.0. See "Package log and vulnerability scan" below.
- The current work queue, so any tool can pick up where the last one
  stopped, is in **`HANDOFF.md`** at the repository root (committed).
  Update that file when the queue changes. Session scratch still goes
  in `TEMPORARY/TEMP_NOTES.md` (gitignored).
- While the PreToolUse hook is installed, it refuses agent edits to
  the hook's own code (`ai_paladin/hook.py` and the modules it runs,
  `hooks/pre_tool_use.py`, the installed `ai-paladin-hook` command)
  and to the policy files. Rob edits those files himself, or runs
  without the hook.

Claude Code reads `CLAUDE.md`, which points here.

## Branches

The default branch is `sanctuary`. It is the release branch.

`development` (lowercase) is branched off `sanctuary`. Day-to-day
work happens here.

New work is cut from `development` onto a `feature/...` or
`bugfix/...` branch. Bots and Claude Code open pull requests into
`development`. Rob reviews and merges those PRs.

**Release branches (from v0.4.0, decided by Rob 2026-11-29).** When
the work for a version is in `development`, Rob cuts
`release/vX.Y.Z` from it (lowercase, named after the `VERSION` it
carries, for example `release/v0.4.0`). From then on:

- `development` is open for the next version's work. Nothing more
  goes into the release except fixes.
- A fix for the release goes on a `bugfix/...` branch cut from
  `release/vX.Y.Z`, with a PR into `release/vX.Y.Z`. After it is
  merged, the release branch is merged back into `development`, so
  the fix is not lost.
- TestPyPI builds come from the release branch. The release workflow
  refuses a release branch whose name does not match `VERSION`.
- Rob promotes `release/vX.Y.Z` into `sanctuary` (merge commit),
  tags `vX.Y.Z` on sanctuary, and afterwards merges `sanctuary` back
  into `development`.
- **Release branches are kept forever** (Rob, 2026-11-29). They are
  never deleted, and the ruleset makes them undeletable. After its
  release, a release branch takes no more changes; a fix to a released
  version is a new version with its own release branch.

Bots may open PRs into a release branch (fixes only) and the
promotion PR from it into `sanctuary`. Only Rob creates release
branches, merges, runs workflows and publishes.

**What GitHub enforces** (rulesets, read 2026-11-29):

- "protect sanctuary": every branch except `feature/**` and
  `bugfix/**` (so `sanctuary`, `development` and release branches).
  Updates and deletion only by the bypass list (Rob), no force
  pushes, changes by pull request with one approval.
- "release branches are non deletable": `release/**/*`. Updates and
  deletion restricted, no force pushes.
- "protect release tags": tags `v*` cannot be deleted, moved or
  force-updated. Never try to retag a version; the next release is a
  new `VERSION`.

Agents never delete branches. After a merge, Rob deletes `feature/...`
and `bugfix/...` branches by hand; `development`, `sanctuary` and
release branches are never deleted. GitHub's "Automatically delete
head branches" setting stays off (it deleted `development` once). See
`DEVELOPER_NOTES.md`.

Do not work around a ruleset (for example by asking for a bypass, or
by recreating a branch under another name). If a step needs a
protected branch changed, open the pull request and tell Rob.

The whole pattern, with a diagram and who does each step, is in
**`DEVELOPER_NOTES.md`** at the repository root. Keep it and this
section in step when the branching changes.

Before a release branch is merged into `sanctuary`, Rob publishes it
to TestPyPI and smoke-tests the install on a separate, clean Ubuntu
machine with Python (not the development machine). Only after that
test passes may sanctuary be updated. The `v*` tag on sanctuary is
what publishes to production PyPI; the merge itself does not. The
numbered order and the install commands are in `docs/RELEASING.md`.

### Release-target labels on pull requests

Every pull request carries exactly one label naming the release its work
is for. The labels exist on GitHub (created by Rob, 2026-11-29):

| Label | For |
|---|---|
| `v0.4.0 release target` | the v0.4.0 release: `feature/v0.4.0` and fixes to it |
| `v0.5.0 release target` | the off-grid and sovereign postures, the package log and the vulnerability scan and panel (`docs/ROADMAP.md` section 10): `feature/v0.5.0` and fixes to it |
| `v0.6.0 release target` | the install guard (`docs/ROADMAP.md` section 10) |

This applies to both kinds of merge:

- a `feature/...` or `bugfix/...` branch into `development`: the label of
  the release the work goes towards;
- a `bugfix/...` branch into `release/vX.Y.Z`: that release's label;
- `release/vX.Y.Z` into `sanctuary`: that release's label.

Rules:

- The release target is the version that will be in `VERSION` when the
  work ships, not the version in `VERSION` today.
- One target per PR. If a branch's work spans two releases, split it.
- When a release needs a label that does not exist yet (v0.7.0 and on),
  say so to Rob; do not invent label names. Name it the same way:
  `v<VERSION> release target`.
- Other labels (`enhancement`, `bug`, `documentation`, `Distribution`)
  may be added beside the release target.
- A bot that opens the PR applies the label when it opens it. The Grok
  bot acting as `ai-paladin-lead-engineer-bot` needs the GitHub App's
  pull-request (or issues) write permission for that; labels are set
  through the issues API.
- Whoever opens the PR also names the label in the first line of the
  description (`Release target: v0.4.0`). That keeps the target visible
  if the label could not be applied, and lets Rob check it at merge.
- An agent that cannot apply labels itself (no `gh`, or no permission)
  says so in its message to Rob, so he applies it when he merges.
- The issue for a release's work carries the same label.

## Scratch notes go in `TEMPORARY/TEMP_NOTES.md`

Session-specific working notes - staging plans, window layouts for a demo,
"what I was about to do next", open questions - belong in
**`TEMPORARY/TEMP_NOTES.md`**, which is gitignored.

Do **not** scatter `NOTES.md`, `TODO.md`, `PLAN.md`, `SCRATCH.md` or dated
variants through the tree. Those files are context a future session has
to read and weigh, and most of them are stale within days. Session
scratch has one known location, ignored by git:
`TEMPORARY/TEMP_NOTES.md`. The one committed handoff file is
`HANDOFF.md`.

**The rule in one line:** if it will be false next week, it goes in
`TEMPORARY/TEMP_NOTES.md`. If it will still be true, it goes in `docs/` and is
committed.

Concretely:

| Content | Where |
|---|---|
| A reusable runbook or procedure | `ai-paladin/docs/` - committed |
| How to publish the pip package | `docs/RELEASING.md` (repo root, outside the package) - committed |
| Logos and favicons | `assets/logo/` (repo root, outside the package) - committed. `cacherefresh-logo-*` is the company logo, and the favicons (`favicon*`) are made from it; `ai-paladin-*-teal.gif` is the product logo, used by the README and the VS Code extension icon |
| Design intent, roadmap, honest limits | `ai-paladin/docs/ROADMAP.md` - committed |
| What a module does and why | its own `README.md` - committed |
| This session's staging notes, todo, layout | `TEMPORARY/TEMP_NOTES.md` - ignored |
| Current work queue and handoff between tools | `HANDOFF.md` (repo root) - committed |

If a scratch note turns out to be durable, move it into `docs/` and delete it
from the scratch file rather than leaving both.

## The gates are data, not prose

`router/keywords.yaml`, `router/policy.yaml`, the demo overlay
`config/keywords.yaml`, `security/policies/` and `security/monitors/` are
enforcement, not documentation. Do not edit them to make a test pass or a
demo read better, and never add a rule that a model is asked to honour rather
than a router is made to enforce. A gate a model can talk its way past is not
a gate.

The shipped `router/keywords.yaml` is deliberately small and generic;
demo-only terms belong in the demo overlay, never in the defaults.

`security/policies/` and most of `security/monitors/` are enforced by the
Claude Code hook (`ai_paladin/hook.py`), and only when it is installed. Every
rule in `behavioral_rules.yaml` states on its `enforced:` line where it is
enforced, or that it is not. Keep those lines true when you change either
side.

## Do not overstate enforcement

This repository sells containment, so its own claims are held to the standard
it sells. `ai_paladin/security/egress_guard.py` is a **process-level** guard, not a host
firewall and not physical network isolation. Any wording that implies otherwise - in code
comments, docs, the demo runbook or the pitch deck - is a defect. When
describing what is enforced, state the scope and the limit in the same
sentence.

## Models, downloads, resources and edits

Rules that came in with v0.4.0. They follow from the two sections above:
gates are enforced in code, and nothing is claimed that is not enforced.

**The model-origin rule is a gate.** `model_origin` in
`router/policy.yaml` (default: US only) is enforced by
`ai_paladin/router/origin.py` at four points: selection, boot, the worker
just before a request, and downloads. Keep all four when you change model
code, and never add a path that reaches a model without it. A bot with no
model that passes the rules is stopped; do not add a fallback to a refused
model. Do not change the default, the allowed list or a catalog entry's
`origin` to make a test or a demo work. When describing the rule, say in
the same sentence that it checks the catalog's recorded origin, not where
weights came from.

**Nothing is downloaded unasked.** `pip install` fetches only the package.
Ollama and models are fetched only by `ai-paladin setup` (one yes/no each,
in the setup window or the terminal) or the dashboard's Download button,
each behind a server-issued confirmation for that one download, and never
while the off-grid posture is armed or pinned (sovereign allows them, with
the same confirmation and audit; Rob, 2026-11-30). The setup window
(`ui/demo/setup.html`, `server/setup_flow.py`, `server/window.py`) is a
browser in app mode, not a GUI toolkit: do not add Tk, Qt or GTK, which
need system packages and sudo. The VS Code extension may install and start
the router, but only by running a command in a visible terminal after a
click (the install after a modal showing the exact command), never sudo,
and only from machine-scoped settings a workspace cannot set. It does not
install Ollama or models itself; that stays behind the router's checks. Do not add a
download at start-up, on a timer, in a test, or "because the model is
missing". Agents do not run `ai-paladin setup` or `ollama pull`; the hook
refuses both. Tests stand in for the network and for Ollama.

**No sudo.** Everything a user needs must work from `pip install` as an
ordinary user. AI-Paladin never runs sudo and never starts, stops or
reconfigures a system service. Where something can only be done with sudo,
print the command for an administrator and say that it needs one. A feature
that would require sudo goes in `docs/ROADMAP.md` as a note, not in the
code.

**Say what a control really does.** Cores and GPU share are exact settings.
The RAM figure is a budget the router enforces, not an operating-system
limit: call it a budget everywhere. A chosen K/V cache type is not "in
force" until the running Ollama was started with it; show what is in force.

**Three kinds of number, never mixed.** *Measured* (read from this machine),
*calculated* (arithmetic from known dimensions) and *estimate* (an
assumption is involved) are labelled as such wherever a number is shown or
written. TurboQuant is not in Ollama or mainline llama.cpp: any TurboQuant
figure is an estimate of something that is not running, and says so. Speeds
from the bandwidth rule are estimates. A hardware value that was not read
from the machine is marked "assumed".

**The router never writes a project file.** `ai_paladin/nodes/edits.py`
proposes; the VS Code extension applies an edit only when a person accepts
its diff, after re-checking the path and the file's hash. Keep
`edits.py` free of any file write (a test enforces it). Do not add an
auto-accept, a "trust this session" switch, or a way for the model to run
commands. The extension has no command that changes the posture; keep it
that way.

## Package log and vulnerability scan

Rules that came in with v0.5.0. The plan and the reasons are in
`ai-paladin/docs/ROADMAP.md` section 10.

**v0.5.0 logs and reports. It blocks nothing.** Wherever the scan or the
log is described, say so: v0.5.0 does not stop a vulnerable install; it
records it and tells you. The install guard is v0.6.0; do not add blocking,
a block / log-only toggle or a severity drop-down before then, and do not
describe the v0.5.0 check as protection.

**The package log is a record, and it never changes a decision.** The hook
writes `packages.jsonl` after it has decided, and a failure in the log
cannot alter the decision (tests compare decisions with and without it).
Keep it that way. When describing the log, say what it does not cover in
the same place: a person's own terminal, a package a program fetches for
itself, other machines; and that a logged command is a request, not proof
of what was installed.

**A scan query is egress, and one function decides it.**
`vulns.osv_query_allowed(mode, allow_domains)` in
`ai_paladin/server/vulns.py` is the only place that decides whether
OSV.dev may be asked: never under off-grid, never under sovereign unless
`api.osv.dev` is on `internet_access.allow_domains`. Every caller asks it
first (the scan, Scan now, the hook's lookup, the system scan). Do not add
a second check elsewhere, and do not add a call to OSV.dev that skips it.
When it says no, no request is built. A package whose name matches a
protected keyword is never sent. A scope that is off is not read. If Rob
changes the rule, that function and its tests change.

**Two paces of lookup.** The full scan by itself runs at most once an hour
(system packages less often). A package that has just arrived is asked
about within seconds by `vulns.quick_check()`, which may send only
versions it has no stored answer for. Do not use it to refresh what is
already known, and do not route the full inventory through it: that is
what the hourly limit is for.

**What is sent is names, versions and the ecosystem or release.** Nothing
else may be added to a query: no paths, no file contents, no project name.
The README carries the note on what the scan sends and when it sends
nothing; keep it true.

**Nothing is guessed.** A score is the CVSS base score calculated from the
record's v3 vector. A record with only a stated rating shows the band and
whose rating it is, with no number. Anything else is "unscored". A
distribution the scan does not cover is "not scanned on this distribution",
never clean; add a distribution to `server/syspkgs.py` only after checking
its release name against the OSV schema. No match is "no known
vulnerability on record", never "safe".

**Advice is advice.** Explore solutions shows the database record word for
word, labelled as such; what the on-prem model adds is labelled as the
model's reading. Suggest hardening proposes: a reviewed edit through
`nodes/edits.py`, or text. Nothing in `server/advice.py` installs,
upgrades, removes or runs anything (a test enforces it), the advice task
runs on-prem with no external network, and the dependency list is never
sent to BIG-AI. For a system package the suggestion is a command for an
administrator, shown as text; AI-Paladin never runs sudo and never changes
a system package.

**Every colour comes with a word.** Bands are red (critical), orange
(high), amber (medium) and yellow (low), and each is also printed. Green
means a scan ran; it is never used to mean "safe".

**Tests never reach the real network, with one named exception.** OSV.dev,
package managers and Ollama are stood in for. The exception is
`ai-paladin/tests/test_live_alert.py` (Rob, 2026-11-30): it runs only when
`AI_PALADIN_LIVE_TEST=1`, which only the "live vulnerability alert" job in
`.github/workflows/ci.yml` sets, and it proves the whole path against the
real database: a package arrives, the alert is raised. It sends the names
of two public packages and nothing about the machine. Do not add a second
live test, do not make an ordinary test depend on the network, and do not
loosen its assertions to get past a failure: a failure there means the
path or the database changed, and someone should look. No real host names, addresses or machine names in
code, tests, docs or commit messages: placeholders only (RFC 5737
addresses, `.example.lan`, `example.com`).

## Brand name: ℂacheℝefresh, with an ASCII fallback

Write the publisher's name as **ℂacheℝefresh** (U+2102 DOUBLE-STRUCK CAPITAL C,
U+211D DOUBLE-STRUCK CAPITAL R) everywhere a person reads it: docs, READMEs,
display names, UI text, the pitch deck, marketplace listings. The VS Code
extension's display name is **ℂacheℝefresh's AI-Paladin**.

Fall back to plain ASCII only where the context cannot take it:

| Context | Write |
|---|---|
| Prose, display names, UI, deck, marketplace listing text | `ℂacheℝefresh` |
| Package names, publisher IDs, GitHub org, URLs, file names | `cacherefresh` |
| Code identifiers, YAML keys, env vars | `cacherefresh` / `CACHEREFRESH` - never the symbols; Python's NFKC folds `ℝ` to `R` |
| Copyright and legal notices | `ℂacheℝefresh (CacheRefresh)` - branded, plus the ASCII form so the notice stays searchable |
| Git commit authorship, plain-ASCII logs, headers | `CacheRefresh` |

Registries reject non-ASCII names on purpose - look-alike characters are a
package-spoofing attack - so the symbols never go in an identifier. Where a
display name uses them, also list `cacherefresh` as a search keyword so
people who type it in ASCII still find us.

## Versioning

The file `VERSION` at the repository root is the single source for the
project version (currently 0.5.0). pip, the
VS Code extension and the Ubuntu package must all use that same number.

- `pyproject.toml` reads `VERSION` (`[tool.setuptools.dynamic] version = {file = "VERSION"}`).
- `ai_paladin.__version__` reads the same file in a checkout, or the
  installed package metadata in a wheel.
- `vscode/ai-paladin/package.json` `"version"` must be edited to match
  when `VERSION` changes.
- Ubuntu/Debian packaging is not in the tree yet. When it is added, the
  first entry in `debian/changelog` (or `packaging/debian/changelog`,
  `DISTRIBUTION/debian/changelog`, `ubuntu/debian/changelog`) must match
  `VERSION`.
- `ai-paladin/tests/test_version.py` fails if any of the above drift.

- The README's logo is loaded by absolute address from the release
  tag (`.../AI-Paladin/v0.5.0/assets/logo/...`), because PyPI shows the
  README and cannot resolve a path inside the repository. The tag
  ruleset keeps that tag in place, so the address keeps working. Change the
  tag in that address when `VERSION` changes; `test_version.py` fails
  until you do. Until the tag is pushed, the image is broken on GitHub
  and TestPyPI; that is expected.

Do not hard-code a second project version in `pyproject.toml` or
`ai_paladin/__init__.py`.

Software changes go in the root `CHANGELOG.md`.

## Documentation home and frozen versions

All human-facing decks and manuals live in **one** place:

`ai-paladin/HUMAN_C_SUITE_DOCUMENTATION/`

with two subfolders, `PITCH_DECK/` and `USER_CONFIG/`. Each has:

- `latest/` — the newest version itself, not a copy. A `latest/VERSION`
  marker states which version it is (the pitch deck's latest is v0.2
  until a newer deck is written; the configuration manual's latest is
  v0.5.0).
- Frozen prior-version folders (`v0.1/`, `v0.2/`, …) — never edited.
- `CHANGES.md` — what changed as versions increment.

There is exactly one copy of each version. Do not keep a second tree
under `USER_CONFIG/` at the repo root, or a `v0.2/` folder alongside
`latest/` while latest is still v0.2.

When incrementing a document set:

1. `git mv latest vX.Y` (the version that *was* current).
2. Create a new `latest/` with the new files and a `latest/VERSION` marker.
3. Add an entry to that set's `CHANGES.md` and, for a software version
   bump, to the root `CHANGELOG.md` and the root `VERSION` file. Update
   `vscode/ai-paladin/package.json` to match. Run the version test.

From v0.3.0 on, the configuration manual files in `USER_CONFIG/latest/`
are named `USER_CONFIG_MANUAL.html` and `USER_CONFIG_MANUAL.pdf`.
Frozen earlier versions keep the older `USER_CONFIG_DECK` filenames
and must not be renamed.

Rebuild the configuration manual PDF with
`ai-paladin/HUMAN_C_SUITE_DOCUMENTATION/build_pdfs.sh --manual`.
That invocation does not touch a pitch deck. Frozen PDFs are never
overwritten.

**Pitch decks are never edited by agents.** Do not change the HTML, PDF
or screenshots of any pitch deck version, including the one in `latest/`.
A new pitch deck is a new version folder, created only when Rob asks for
one.
