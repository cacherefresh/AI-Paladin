# Developer notes

How work moves through the ℂacheℝefresh AI-Paladin repository: the
branches, how a version is released, and what GitHub enforces. For
people working on the code. Agent rules are in [AGENTS.md](AGENTS.md);
the click-by-click release steps are in
[docs/RELEASING.md](docs/RELEASING.md); the current work queue is in
[HANDOFF.md](HANDOFF.md).

Last updated: 2026-11-29.

## The branches

| Branch | What it is | Who changes it |
|---|---|---|
| `sanctuary` | The default branch. What has been released. Every release is a tag on it. | Rob, by merging a release branch |
| `development` | Where the next version comes together. | Rob, by merging pull requests |
| `release/vX.Y.Z` | One version, frozen for testing and release. Cut from `development`. | Rob, by merging fix pull requests |
| `feature/...` | New work, cut from `development`. | Anyone: Rob, Claude Code, Grok bots |
| `bugfix/...` | A fix, cut from `development`, or from a release branch when the fix is for that release. | Anyone |

Names are lowercase. A release branch is named after the `VERSION`
file it carries: `release/v0.4.0` carries `0.4.0`.

## A version's life

```
feature/a ─┐
feature/b ─┼─► development ──► release/v0.4.0 ──► sanctuary ──► tag v0.4.0 ──► PyPI
bugfix/c  ─┘        ▲               │   ▲                │
                    │               │   └── bugfix/d     │
                    └── merged back ┘ (each fix)         │
                    └──────────── merged back ───────────┘ (after release)
```

1. **Work** goes on `feature/...` and `bugfix/...` branches, each a pull
   request into `development`, each labelled with the release it is
   for (`v0.4.0 release target`, ...).
2. **Cut the release.** When a version's work is all in `development`
   and `VERSION` says that version, Rob cuts `release/vX.Y.Z` from
   `development` and pushes it. From then on `development` is open
   for the next version, and the release branch takes only fixes.
3. **Test it.** Rob runs the Release workflow from the release branch
   to TestPyPI, then installs it on a separate, clean Ubuntu machine
   and smoke-tests it (`docs/RELEASING.md`, "Release gate").
4. **Fix it, if needed.** A fix goes on a `bugfix/...` branch cut from
   the release branch, as a pull request into it. After the merge,
   the release branch is merged back into `development` so the fix is
   not lost. The TestPyPI upload is redone with `prerelease=rc1` (a
   version can be uploaded only once; `VERSION` is not changed).
5. **Promote.** A pull request from `release/vX.Y.Z` into `sanctuary`,
   merged with a merge commit (not squash or rebase).
6. **Publish.** Rob tags `vX.Y.Z` on `sanctuary` and pushes the tag.
   That starts the production PyPI upload, which waits for his
   approval on the `pypi` environment. Merging does not publish; only
   the tag does.
7. **Close.** `sanctuary` is merged back into `development`. The
   release branch stays, as does the tag: release branches are kept
   forever and the ruleset makes them undeletable. A released branch
   takes no more changes; a fix to a released version is a new version
   (`0.4.1`) with its own `release/v0.4.1`, cut from `development`.
8. **Elsewhere.** The VS Code extension is published to the Marketplace
   after the PyPI upload, since its Install button installs from PyPI.

## What GitHub enforces

Rulesets on the repository (read from GitHub on 2026-11-29):

| Ruleset | Applies to | Rules |
|---|---|---|
| protect sanctuary | every branch except `feature/**` and `bugfix/**`, so `sanctuary`, `development` and release branches | updates and deletion restricted to the bypass list; no force pushes; changes by pull request with one approval |
| release branches are non deletable | `release/**/*` | updates and deletion restricted; no force pushes |
| protect release tags | tags `v*` | a tag cannot be deleted, moved or force-updated |

So:

- Only someone on the bypass list (Rob) can merge into `sanctuary`,
  `development` or a release branch. A bot opens pull requests and
  stops there. The bypass list is also exempt from the deletion rule;
  see "Deleting branches after a merge" below.
- Only Rob creates release branches, and nobody deletes them.
- A release tag, once pushed, stays exactly where it is. That protects
  what was published, and the logo links below.
- `feature/...` and `bugfix/...` branches are unprotected working
  branches.

## Deleting branches after a merge: by hand, feature and bugfix only

The repository setting **"Automatically delete head branches"**
(Settings → General → Pull Requests) must stay **off**. It cannot tell
branches apart: it deletes the source branch of every merged pull
request. On 2026-11-29 it deleted `development` when `development` was
merged into `sanctuary`, and it would delete each `release/vX.Y.Z` the
same way, which must never happen.

After merging a pull request:

| The pull request came from | Then |
|---|---|
| `feature/...` or `bugfix/...` | Click **Delete branch** on the merged pull request |
| `development`, `release/vX.Y.Z`, `sanctuary`, or anything else | Leave it. Do not click Delete branch |

Agents never delete branches; this is Rob's click.

**Why the ruleset did not stop it.** "protect sanctuary" restricts
deletion of `development`, yet the branch was deleted. A ruleset's
bypass list is exempt from all of that ruleset's rules, deletion
included, and the automatic delete runs as the person who merged. So
for someone on the bypass list, a deletion rule is not a guard. To make
`development` and release branches undeletable even by an
administrator, a separate ruleset with only the deletion rule and an
**empty bypass list** is needed (or the bypass set to "for pull
requests only"; check on GitHub that this blocks the delete before
relying on it).

The Release workflow adds two checks of its own:

- TestPyPI publishes only from a `release/vX.Y.Z` branch or
  `sanctuary`, never from `development` or a feature branch.
- The build stops if a release branch's name does not match `VERSION`,
  or if a tag does not equal `v` plus `VERSION`.

## Labels on pull requests

Every pull request carries exactly one release-target label, the
release its work ships in: `v0.4.0 release target`,
`v0.5.0 release target`, `v0.6.0 release target`. That includes fixes
into a release branch and the release branch's pull request into
`sanctuary`. Work that spans two releases is split. A new version's
label is created by Rob before its first pull request, named the same
way. The first line of the pull request's description repeats it:
`Release target: v0.4.0`.

## The version number

The root `VERSION` file is the only place the version is written.
pip, the VS Code extension (`vscode/ai-paladin/package.json`) and,
later, the Ubuntu package must match it; `ai-paladin/tests/test_version.py`
fails if they drift. A TestPyPI redo is a `prerelease` input on the
workflow, never a change to `VERSION`.

## The README logo and release tags

PyPI shows `README.md` as the project page and cannot load an image by
a path inside the repository. So the README's logo is loaded by full
address from the release tag:

```
https://raw.githubusercontent.com/cacherefresh/AI-Paladin/v0.4.0/assets/logo/ai-paladin-256-teal.gif
```

- Pointing at the tag, not a branch, means each version's PyPI page
  keeps its own logo, and a later logo change does not alter old
  pages. A tag is fixed to one commit; a branch, even a kept one, is a
  name that could in principle move.
- The tag ruleset above keeps those tags from being deleted or moved,
  so the address keeps working.
- When `VERSION` changes, change the tag in that address too;
  `test_version.py` fails until it matches.
- Until the new tag is pushed, the image is broken on GitHub and on
  the TestPyPI page. That is expected, and it fixes itself when the
  tag is pushed.
- It also relies on the repository staying public and keeping its
  name.

## Who does what

| Step | Rob | Claude Code, Grok bots |
|---|---|---|
| Feature and bugfix branches, pull requests | yes | yes |
| Review and merge any pull request | yes | no |
| Create a release branch | yes | no |
| Delete a release branch | no one: they are kept forever | no |
| Run the Release workflow | yes | no (the bot's GitHub App cannot start workflows) |
| Test on the clean Ubuntu machine | yes | no |
| Push a release tag, approve the PyPI upload | yes | no |
| Publish the VS Code extension | yes | no |
| `git push` from a session on Rob's machine | yes | no: Claude Code commits locally and Rob pushes |
