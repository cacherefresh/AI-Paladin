# Distribution checklist

Tick a box (`[x]`) when a step is done and add the date. **(Rob)** marks steps
only you can do: account signups, uploads, pushes. Everything else can be
prepared in the repository and committed for you to review.

Nothing here is ever published or pushed by an agent. Every upload and every
`git push` is yours.

## 0. Identity and licence

- [x] Package name chosen: `ai-paladin` (2026-11-22)
- [x] Publisher / organisation ID chosen: `cacherefresh` (2026-11-22)
- [x] Brand display form ℂacheℝefresh, with ASCII fallback rule in `AGENTS.md` (2026-11-22)
- [x] Licence: modified Apache 2.0 in `LICENSE`, plus `NOTICE` (2026-11-16)
- [x] Licence changed to `FSL-1.1-ALv2` from v0.4.0, preamble and dedication kept; earlier versions stay Apache-2.0 (2026-11-29)
- [ ] **(Rob)** Have a lawyer read `LICENSE` before taking money, and decide whether outside contributors sign a contributor licence agreement
- [x] Checked PyPI: `ai-paladin` and `cacherefresh` free, `paladin` taken by someone else (2026-11-16)

## 1. Code changes needed before any package

- [x] Move `router`, `server`, `security`, `bus`, `nodes`, `bigai` under one `ai_paladin/` package; gate YAML stays in place (2026-11-22)
- [x] Move the VS Code extension to `vscode/ai-paladin/` (2026-11-22)
- [x] Move logs and writable settings out of the code folder: `~/.local/state/ai-paladin/logs/` and `~/.config/ai-paladin/`; the demo keeps them in the repo (2026-11-24)
- [x] User overrides: `keywords.yaml` overlay (add, or remove by name, reported as WEAKENED); `policy.yaml` / `roster.yaml` / `catalog.yaml` replaced whole (2026-11-24)
- [x] Shipped keyword defaults cut to a small generic set; demo terms moved to the demo overlay `config/keywords.yaml` (2026-11-24)
- [x] `ai-paladin` command (`--demo`, `--where`, `--port`), also `python3 -m ai_paladin`; works from an editable install (2026-11-24)
- [x] Tests: 36 pass, including 13 for the overlay rules (2026-11-24)
- [x] `security/policies/` and `security/monitors/` enforced: router (allowlist, credential files, fence-probing) and Claude Code hook `ai-paladin-hook` with `--install` / `--uninstall` (2026-11-24)
- [x] Uninstall order is told everywhere a user can meet it (2026-11-24):
      root README "Uninstalling" (also the PyPI page), the VS Code extension's README, `ai-paladin-hook --install` output, hooks/README.md, and the user manual (page 15)
- [x] A leftover hook entry explains itself: if AI-Paladin was removed first, Claude Code's refusal names the settings file to fix and the `--uninstall` command (2026-11-24)
- [x] `ai-paladin uninstall` (2026-11-28, supersedes the 2026-11-24 version that ran pip itself): run BEFORE `pip uninstall ai-paladin`. `--install` records what it added (file, entry, SHA-256 fingerprint) and any equivalent entry already present in `install_manifest.json` (config folder). Uninstall lists each entry, asks "Do you want me to remove the hooks I added outside of python?(Y/n)" (default Yes), removes only recorded unchanged entries (not a snapshot revert), keeps pre-existing and later-added hooks, flags edited entries (MODIFIED, kept), then tells the person to run pip (or pipx) uninstall. Options `--yes`, `--dry-run`, `--remove-modified`. Documented in root README, hooks/README.md, the VS Code README and the user manual (page 15; rebuild the PDF with `ai-paladin/HUMAN_C_SUITE_DOCUMENTATION/build_pdfs.sh`)
- [x] Tests pass after the move (23/23), and the router boots, passes its egress self-test and pins protected prompts on-prem (2026-11-22)
- [ ] **(Rob)** Full `./run_demo.sh` with Ollama, to confirm the demo end to end

## 2. VS Code Marketplace

- [x] `package.json`: name `ai-paladin`, publisher `cacherefresh`, display name "ℂacheℝefresh's AI-Paladin", licence `Apache-2.0` (2026-11-22); `FSL-1.1-ALv2` from v0.4.0
- [x] Add `repository`, `homepage` and `bugs` links to `package.json` (2026-11-29)
- [x] Add an icon (128×128 PNG, from `assets/logo/`) and point `package.json` at it (2026-11-29)
- [x] Icon changed to the AI-Paladin logo, teal: the first frame (wings up) of `assets/logo/ai-paladin-512-teal.gif`, as a 256×256 PNG, since the Marketplace takes a still PNG. The GIFs are made by `assets/logo/make_ai_paladin_gifs.py` (2026-11-29)
- [x] Put a copy of `LICENSE` (and `NOTICE`) inside `vscode/ai-paladin/` - the packaging tool looks for it there. `tests/test_vscode_extension.py` fails if the copy drifts from the root `LICENSE` (2026-11-29)
- [x] v0.4.0: side-bar chat, workspace folder registration, reviewed edits applied only on Accept; edit handling tested under node (`vscode/ai-paladin/test/extension.test.js`) (2026-11-29)
- [ ] **(Rob)** Build locally with `npx @vscode/vsce package` (it fetches the packaging tool from npm) and install the `.vsix` by hand. The side bar, the diff and Accept / Reject have only been tested against a stand-in editor, not in a real VS Code window: open a scratch folder, ask for a change, accept one edit and reject another
- [x] **(Rob)** Create a Microsoft account / Azure DevOps organisation if you do not have one (2026-11-29)
- [x] **(Rob)** Register publisher ID `cacherefresh` at https://marketplace.visualstudio.com/manage - put **ℂacheℝefresh** in the display-name field (2026-11-29; matches `publisher` in `package.json`)
- [ ] **(Rob)** Create a Personal Access Token scoped to Marketplace → Manage only, with a short expiry
- [ ] **(Rob)** First publish: `npx @vscode/vsce publish`
- [ ] **(Rob)** Optional: verify `cacherefresh.com` as the publisher's domain, which puts a verified badge on the listing

## 3. PyPI

- [x] Minimal `pyproject.toml` at the repo root: name, licence, PyYAML, the `ai-paladin` command; editable install tested (2026-11-24)
- [x] Ship the defaults inside the package (router/*.yaml, agents/, models/, ui/, demo/) so a wheel works, not just an editable install - as `ai_paladin/_shipped/` package data (2026-11-27)
- [x] Build the wheel and install it into a clean virtual environment to test it - `ai-paladin/tests/wheel_smoke.py`, run by CI on Python 3.12 and 3.13 (2026-11-27)
- [x] Add a GitHub Actions release workflow using Trusted Publishing - no stored upload key. The workflow is `.github/workflows/release.yml`; the steps Rob runs are in `docs/RELEASING.md`. Merged into sanctuary with PR #13 (workflow registration) and PR #4 (distribution), 2026-11-28.
- [x] **(Rob)** Create a TestPyPI account with two-factor authentication (separate from PyPI). See `docs/RELEASING.md`. (2026-11-28)
- [x] **(Rob)** Create GitHub environments `testpypi` and `pypi`. On `pypi`, add yourself as a required reviewer. (2026-11-28)
- [x] **(Rob)** Register the pending Trusted Publisher on TestPyPI: project `ai-paladin`, owner `cacherefresh`, repository `AI-Paladin`, workflow `release.yml`, environment `testpypi` (2026-11-28)
- [x] **(Rob)** Dry run: dispatch the Release workflow from the Actions tab (Release > Run workflow) with target `testpypi` from a branch the workflow allows (`development` or `sanctuary`), then install as in `docs/RELEASING.md`. First dry run: 2026-11-28, [run 46163165656](https://github.com/cacherefresh/AI-Paladin/actions/runs/46163165656), `ai-paladin` 0.3.0 on TestPyPI, clean install verified. TestPyPI rejects a second upload of the same version; redo with `prerelease=rc1`.
- [ ] **(Rob)** Release gate: before merging `development` into `sanctuary`, publish the current development build to TestPyPI and smoke-test the install on a separate, clean Ubuntu machine with Python (not the development machine). Create a venv, then `pip install -i https://test.pypi.org/simple/ --extra-index-url https://pypi.org/simple/ ai-paladin==<VERSION>`, then `ai-paladin --version`, `ai-paladin --help`, `ai-paladin-hook --status` (plus any further checks). Only after it passes, promote with a merge commit, then tag. Merging to sanctuary does not publish; only the `v*` tag does. If the test fails, fix on a `bugfix/` branch into `development` and redo TestPyPI with `prerelease=rc1`. See `docs/RELEASING.md`.
- [ ] **(Rob)** v0.4.0, same gate, plus the checks that are new in it. On the clean Ubuntu machine, **with no Ollama installed**: `ai-paladin doctor` (hardware report; Ollama "NOT INSTALLED"), `ai-paladin setup --dry-run` (downloads nothing), then `ai-paladin setup` and say yes - it must install Ollama under `~/.local/share/ai-paladin/ollama` **without asking for sudo**, verify the checksum, and offer the models. Then `ai-paladin`: it should start that Ollama itself, and the dashboard's Settings should show the bots, the US-only switch on, and the Download buttons. This path has only been tested with stand-ins for the network and for Ollama, never against the real release archive
- [ ] **(Rob)** Create a PyPI account with two-factor authentication
- [ ] **(Rob)** Create the PyPI organisation `cacherefresh`
- [ ] **(Rob)** Register the pending Trusted Publisher on PyPI with the same fields, except environment `pypi`
- [ ] **(Rob)** After the release gate passes and `development` has been merged into `sanctuary`, tag and push the first release (`v0.3.0`), approve the `pypi` environment, which publishes `ai-paladin` 0.3.0 and claims the name

PyPI only lets you claim a name with a real, working release. An empty
placeholder can be taken back under its name-squatting policy.

## 4. GitHub Releases (signed files for offline installs)

- [ ] Release workflow attaches the wheel, the `.vsix` and a `SHA256SUMS` file to each release
- [ ] Sign each release (Sigstore, through the same workflow - no key to manage)
- [ ] Document how to verify a download, in `DISTRIBUTION/README.md`
- [ ] **(Rob)** Push the first release tag

## 5. Ubuntu (Launchpad PPA)

Users will install with:

```bash
sudo add-apt-repository ppa:cacherefresh/ai-paladin
sudo apt install ai-paladin
systemctl --user enable --now ai-paladin    # start now and at every login
```

### Decisions

- [x] Channel: a PPA on Launchpad, `ppa:cacherefresh/ai-paladin` (2026-11-22)
- [x] Runs as: a per-user systemd service, installed but **not** switched on until the user enables it (2026-11-22)
- [x] Ubuntu 24.04 LTS (noble) only, Python 3.12 (2026-11-22)
- [x] Ollama: documented, never installed or downloaded by the package (2026-11-22). Still true of installing the package itself. Since v0.4.0 the separate `ai-paladin setup` command installs Ollama for the user, without sudo, after a yes/no (2026-11-29); a Debian package must not call it from a maintainer script

### Launchpad setup (Rob)

- [ ] **(Rob)** Create a Launchpad account
- [ ] **(Rob)** Sign the Ubuntu Code of Conduct on Launchpad (required before uploading to a PPA)
- [ ] **(Rob)** Create an OpenPGP signing key and upload its public part to Launchpad - Launchpad only accepts uploads signed by it
- [ ] **(Rob)** Create a Launchpad team named `cacherefresh`, display name ℂacheℝefresh, so the PPA address is `ppa:cacherefresh/ai-paladin`
- [ ] **(Rob)** Create the PPA `ai-paladin` under that team

### Packaging (prepared in the repo for review)

Needs section 1 (code changes) and section 3's `pyproject.toml` done first.

- [ ] `debian/` folder: `control`, `rules`, `changelog`, `copyright`, `source/format`
- [ ] `control`: depends on `python3-yaml` from Ubuntu's own archive, so nothing is fetched from PyPI. Ollama is not listed, because it is not in Ubuntu's archive
- [ ] `copyright` in Debian's machine-readable format: FSL-1.1-ALv2 (Apache-2.0 after two years), with the preamble noted as non-binding
- [ ] `ai-paladin.service` user unit, installed to `/usr/lib/systemd/user/` and not enabled by default. Two users on one machine would otherwise both start a router on port 8722
- [ ] Shipped default config under `/usr/share/ai-paladin/`; each user's overrides in `~/.config/ai-paladin/`; logs in `~/.local/state/ai-paladin/`
- [ ] After install, print the Ollama install link and the `systemctl --user enable --now ai-paladin` line
- [ ] `prerm` prints: "run `ai-paladin uninstall` as each user who installed the hook first (before removing the package)". It runs as root, so it must only warn - never edit users' Claude Code settings
- [ ] Build the source package (`debuild -S`) and test-build it for noble in a clean environment (`sbuild`)
- [ ] `lintian` reports no errors
- [ ] Install the built package in a fresh Ubuntu 24.04 container or VM, enable the service, and open the console

### First upload (Rob)

- [ ] **(Rob)** `dput ppa:cacherefresh/ai-paladin ai-paladin_<version>_source.changes`
- [ ] **(Rob)** Wait for Launchpad's build to succeed, then install from the PPA on a clean machine
- [ ] Mark Ubuntu as **Live** in `DISTRIBUTION/README.md`

Launchpad builds the package from source on its own servers, with no internet
access during the build. That gives buyers a public record that the package
matches the source.

**Later, not planned yet:** Ubuntu 26.04 LTS once it is widely used; the
official Ubuntu archive, which needs a Debian sponsor.
