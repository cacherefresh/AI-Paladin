# Configuration manual changes

What changed between versions of the configuration manual. The newest
manual lives in `latest/`. Frozen folders are not edited.

## latest (v0.5.0)

The v0.5.0 manual, 26 pages (the v0.4.0 manual had 23). Built on
2026-11-30 with `build_pdfs.sh --manual`. The v0.4.0 manual is frozen in
`v0.4/`.

New slides:

- 22, "Which packages came in through AI work": the package log, its three
  sources, and what it does not see.
- 23, "What the scan sends, and when it sends nothing": the vulnerability
  scan by posture, its settings and switches.
- 24, "Findings: the score, what to do, and accepting one": the chip, the
  score, Explore, Suggest hardening, Accept, and which distributions are
  scanned.

Changed slides:

- 1 and the footer: version 0.5.0.
- 3: a node pinned to off-grid downloads nothing; sovereign allows setup.
- 4, now "Three menus that fold away": the Vulnerabilities menu and the
  scan's settings card.
- 10: five postures, most restrictive first; `off-grid` is the old
  `sovereign`, and `sovereign` now blocks BIG-AI and limits the web to an
  allowlist. The pin example uses `off-grid`.
- 11 and 12: `off-grid` where the sealed posture is meant.
- 18: `hooks.jsonl`, `packages.jsonl` and `vulns.json` in the list of
  audit files.
- 26 (was 23): the limits are for v0.5.0. The "not measured yet" card,
  which was out of date (the clerk models were measured for v0.4.0), is
  replaced by "the scan reports; it does not block".

## v0.4 (v0.4.0)

The v0.4.0 manual, 23 pages (the v0.3.0 manual had 17). Built on
2026-11-29 with `build_pdfs.sh --manual`.

Slide 3 describes the setup window (`ai-paladin setup` opens it; `--terminal`
keeps the questions in the terminal).

Cover note: the licence line now reads FSL-1.1-ALv2 (it was the modified
Apache 2.0).

New slides:

- 3, "From pip install to running": `ai-paladin setup`, the no-sudo
  Ollama install, what happens when Ollama is not answering.
- 4, "Two menus that fold away": Settings across the top, Metrics in
  the right-hand bar.
- 13, "One model per bot, with its own resources": the bots, what each
  control really does, shared models, stopped bots.
- 14, "Only US models, unless a person says otherwise": the
  `model_origin` rule, where it is enforced, its limit.
- 16, "The GPU switch, and K/V cache compression": fit tiers; measured,
  calculated and estimated savings; TurboQuant is not running.
- 22, "Chat in the side bar; edits only when you accept": the VS Code
  extension.

Changed slides:

- Default settings: rows for bot models, model origin, GPU and K/V
  cache; the on-prem "fallback" model is gone.
- 12, models: "Pick a model; nothing is downloaded unasked" - the
  Download button, custom models. It replaces "AI-Paladin never
  downloads one".
- Several models: the clerk row is `granite4:350m`; Devstral is marked
  not US.
- Commands: `ai-paladin setup`, `doctor`, `models`.
- The Claude Code hook: blocked commands include `ai-paladin setup` and
  `ollama pull`.
- Honest limits: model rules check labels, the RAM figure is a budget,
  what has not been measured. "Editable install only" is removed; the
  package installs from a wheel.

## v0.3

Frozen. Do not edit. The v0.3.0 manual (17 pages).

The HTML that was current after PRs #7, #8 and #9, with cover and
version labels updated from v0.1.0 to v0.3.0.

- Paths say `ai-paladin/` instead of `ai-org-router/` (PR #7).
- Hook write-scope and credential wording covers shell and script
  writes, and the opt-in `hook.yaml` settings
  `shell_writes_enforce_allow` and `scripts_may_read_env_files`
  (PR #8).
- Uninstall is documented as `ai-paladin uninstall` first (it asks
  "Do you want me to remove the hooks I added outside of python?(Y/n)"
  and removes only hook entries it recorded), then
  `pip uninstall ai-paladin`. It does not run pip itself (PR #9).
- The PDF build script lives at
  `ai-paladin/HUMAN_C_SUITE_DOCUMENTATION/build_pdfs.sh`.
- The files in `latest/` are named `USER_CONFIG_MANUAL.html` and
  `USER_CONFIG_MANUAL.pdf` (renamed from `USER_CONFIG_DECK`). Frozen
  `v0.2/` still uses the older `USER_CONFIG_DECK` filenames.

- New slide 11, "One Ollama service, several models": loading and
  unloading, the `OLLAMA_*` service settings, what fits on a 91 GiB
  CPU-only machine. Later slides move up one; the cross-reference to
  the hook slide now reads slide 15.

The v0.3.0 PDF was first built on 2026-11-28 (16 pages, A4 landscape)
and rebuilt with slide 11 (17 pages). It lives at
`latest/USER_CONFIG_MANUAL.pdf`.

## v0.2

Frozen. Do not edit.

The PDF last built on 2026-11-24, and the HTML it was built from
(commit `cbc9355`, "Safe uninstall: hook removed everywhere before the
package"). That HTML still describes the earlier uninstaller, which ran
pip itself, and its cover still reads v0.1.0: that was the label when
the PDF was built.
