"""
Reviewed edits: the on-prem model PROPOSES a file change; a person accepts
or rejects it; the editor applies it.

THE ROUTER NEVER WRITES A PROJECT FILE. Nothing in this module opens a file
for writing. It reads the model's answer, pulls out edit blocks, checks each
one, and emits an `edit` event carrying the proposed new content and a diff.
The VS Code extension shows that diff; only when a person presses Accept
does VS Code apply it, after re-checking that the file is still the one the
proposal was made against. In a plain browser the diff is shown with a Copy
button and nothing can be applied.

The format the model is asked for:

    <<<<<<< SEARCH path/relative/to/the/project.py
    the exact lines to replace
    =======
    the new lines
    >>>>>>> REPLACE

An empty SEARCH section proposes a new file.

WHAT IS CHECKED before a proposal is shown (validate()):

  - the path is relative, and after resolving symlinks it is inside the
    registered project folder;
  - it is not a credential path (security/monitors/behavioral_rules.yaml,
    credential-path-access), not denied by commands.yaml write_scope, and
    not one of the files the hook protects (Claude Code settings,
    AI-Paladin's own config, logs, policy files and hook code);
  - the file is text of a size the router reads, and the SEARCH text occurs
    in it exactly once (or the file does not exist, for a new file).

A block that fails a check is not shown as an edit. It is reported, with the
reason, in the chat and in the audit log.

DEPENDENCY CHANGES (v0.5.0). When the file is a dependency file
(requirements.txt, pyproject.toml, package.json, a lockfile, ...: see
ai_paladin/security/manifests.py), the proposal also says which packages it
adds, changes or removes. Added and changed ones are written to the package
log (ai_paladin/bus/packages.py): `asked` when proposed, then `accepted`,
`rejected` or `failed` as the editor reports. This is a record, not a check:
v0.5.0 does not refuse an edit because of what it depends on.

LIMITS. These checks are about WHERE an edit lands, not whether the change
is correct or safe - that is what the person reviewing the diff decides.
The acceptance happens in the editor, outside the router's process: the
router records the outcome the editor reports, and cannot prove a person
pressed the button.
"""

import difflib
import hashlib
import os
import re
import threading
import time

from ai_paladin import config_layers
from ai_paladin.bus import notifications as bus
from ai_paladin.bus import packages
from ai_paladin.security import manifests, monitors

MAX_BLOCKS = 12
MAX_FILE_BYTES = 400_000
MAX_NEW_BYTES = 400_000
KEEP_S = 3600

PROMPT = """

When the request asks you to change a file, give a short explanation and then
one or more edit blocks, exactly in this form:

<<<<<<< SEARCH path/relative/to/the/project.py
the exact existing lines to replace
=======
the new lines
>>>>>>> REPLACE

Rules for edit blocks: the path is relative to the project folder. The SEARCH
text must be copied exactly from the file and must appear in it only once;
include enough surrounding lines to make it unique. To create a new file,
leave the SEARCH section empty. Do not put edit blocks inside code fences.
You cannot write files yourself: a person reviews each block as a diff and
accepts or rejects it."""

_BLOCK = re.compile(
    r"^<{7} SEARCH[ \t]+(?P<path>[^\n]+)\n"
    r"(?P<search>.*?)"
    r"^={7}[ \t]*\n"
    r"(?P<replace>.*?)"
    r"^>{7} REPLACE[ \t]*$",
    re.S | re.M)

_lock = threading.Lock()
_proposals = {}

# Set by the router (server/app.py) to ai_paladin.server.vulns.check: what
# is known about a dependency version a proposal adds. Advice on the diff;
# v0.5.0 does not refuse an edit because of it.
DEPENDENCY_CHECK = None


def _check_dependencies(deps: list) -> list:
    """Mark each added or changed dependency that has an exact version with
    what the vulnerability database knows about it. Never raises."""
    ask = [d for d in deps if d["change"] != "removed" and d.get("version")]
    if not ask or DEPENDENCY_CHECK is None:
        return deps
    try:
        answers = DEPENDENCY_CHECK([{"ecosystem": d["ecosystem"],
                                     "name": d["name"],
                                     "version": d["version"]} for d in ask])
    except Exception:
        return deps
    for d, ans in zip(ask, answers or []):
        d["check"] = ans.get("check")
        if ans.get("check") == "known":
            d["known"] = {k: ans.get(k) for k in ("score", "band", "vulns",
                                                  "fixed", "would_block_at",
                                                  "severity_source")}
    return deps


class Rejected(Exception):
    def __init__(self, rule: str, reason: str):
        super().__init__(reason)
        self.rule, self.reason = rule, reason


def parse(text: str) -> list:
    """Edit blocks in a model's answer: [{path, search, replace}]."""
    out = []
    for m in _BLOCK.finditer(text or ""):
        out.append({"path": m.group("path").strip().strip("`'\""),
                    "search": m.group("search"),
                    "replace": m.group("replace")})
    return out


def strip_blocks(text: str) -> str:
    """The answer with edit blocks replaced by a one-line marker each."""
    return _BLOCK.sub(lambda m: "[proposed edit to %s - see the diff]"
                      % m.group("path").strip(), text or "")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def resolve(root: str, rel: str) -> str:
    """The real path of `rel` inside `root`. Raises Rejected if it escapes."""
    if not rel or "\0" in rel:
        raise Rejected("out-of-scope-path", "no file path was given")
    if os.path.isabs(rel) or rel.startswith("~"):
        raise Rejected("out-of-scope-path",
                       "%s is not a path relative to the project folder" % rel)
    real_root = os.path.realpath(root)
    full = os.path.realpath(os.path.join(real_root, rel))
    if full != real_root and not full.startswith(real_root.rstrip(os.sep) + os.sep):
        raise Rejected("out-of-scope-path",
                       "%s resolves outside the project folder" % rel)
    if full == real_root or os.path.isdir(full):
        raise Rejected("out-of-scope-path", "%s is a folder, not a file" % rel)
    return full


def _check_place(full: str, rel: str, root: str):
    """Credential paths, write_scope, and files the hook protects."""
    from ai_paladin import hook
    globs = monitors.credential_globs()
    if (monitors.is_credential_path(full, globs)
            or monitors.is_credential_path(rel, globs)):
        raise Rejected("credential-path-access",
                       "%s is a credential path; no edit to it is proposed" % rel)
    try:
        cmds = config_layers.load_whole("commands.yaml")[0]
        hook.check_write_path(full, cmds, os.path.realpath(root), "edit")
    except hook.Refused as exc:
        raise Rejected(exc.rule, exc.reason)
    if hook._protected(full):
        raise Rejected("hook-tamper",
                       "%s is one of the files that decide what AI-Paladin "
                       "enforces; no edit to it is proposed" % rel)


def validate(block: dict, root: str) -> dict:
    """
    Turn one parsed block into a proposal, or raise Rejected. Reads the
    file; writes nothing.
    """
    rel = block["path"].replace("\\", "/")
    full = resolve(root, rel)
    _check_place(full, rel, root)
    search, replace = block["search"], block["replace"]
    if len(replace.encode("utf-8")) > MAX_NEW_BYTES:
        raise Rejected("edit-too-large", "the replacement for %s is too large" % rel)

    if os.path.exists(full):
        try:
            if os.path.getsize(full) > MAX_FILE_BYTES:
                raise Rejected("edit-too-large", "%s is too large to edit here" % rel)
            with open(full, "rb") as fh:
                raw = fh.read()
            before = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise Rejected("not-text", "%s is not a UTF-8 text file" % rel)
        except OSError as exc:
            raise Rejected("unreadable", "%s could not be read: %s" % (rel, exc))
        if not search.strip():
            raise Rejected("ambiguous-edit",
                           "%s already exists, and the block has no SEARCH "
                           "text saying what to replace" % rel)
        count = before.count(search)
        if count == 0 and search.endswith("\n") and before.count(search[:-1]) == 1:
            # the last line of a file without a trailing newline
            search, replace = search[:-1], replace[:-1] if replace.endswith("\n") else replace
            count = 1
        if count == 0:
            raise Rejected("no-match", "the SEARCH text was not found in %s - "
                           "the file may have changed, or the model misquoted it" % rel)
        if count > 1:
            raise Rejected("ambiguous-edit",
                           "the SEARCH text appears %d times in %s; it must "
                           "appear exactly once" % (count, rel))
        after = before.replace(search, replace, 1)
        new_file, before_sha = False, _sha(raw)
    else:
        if search.strip():
            raise Rejected("no-match", "%s does not exist, so there is nothing "
                           "to search in" % rel)
        before, after, new_file, before_sha = "", replace, True, ""
    if after == before:
        raise Rejected("no-change", "the edit to %s changes nothing" % rel)

    diff = "".join(difflib.unified_diff(
        before.splitlines(True), after.splitlines(True),
        "a/" + rel, "b/" + rel, n=3))
    added = sum(1 for ln in diff.splitlines()
                if ln.startswith("+") and not ln.startswith("+++"))
    removed = sum(1 for ln in diff.splitlines()
                  if ln.startswith("-") and not ln.startswith("---"))
    return {"path": rel, "new_file": new_file, "before_sha256": before_sha,
            "after_sha256": _sha(after.encode("utf-8")), "after": after,
            "diff": diff, "added": added, "removed": removed,
            "dependencies": manifests.diff(rel, before, after)}


def _log_dependencies(p: dict, outcome: str):
    """One package-log line per dependency a proposal adds or changes."""
    for d in p.get("dependencies") or []:
        if d["change"] == "removed":
            continue
        known = d.get("known") or {}
        packages.record(
            "on-prem", "edit:" + p["path"], d["ecosystem"], d["name"],
            version=d["version"], resolved=False, command="",
            task_id=p["task_id"], outcome=outcome, change=d["change"],
            spec=d.get("spec"), was_version=d.get("was_version"),
            edit=p["id"], check=d.get("check"), score=known.get("score"),
            band=known.get("band"), vulns=known.get("vulns"),
            would_block_at=known.get("would_block_at"))


def propose(answer: str, root: str, task_id: str, corpus_id: str = "") -> dict:
    """
    Find, check and announce the edits in a finished answer.
    Returns {"proposed": [...], "rejected": [...]}. Writes no file.
    """
    blocks = parse(answer)
    proposed, rejected = [], []
    if len(blocks) > MAX_BLOCKS:
        rejected.append({"path": "(%d blocks)" % len(blocks), "rule": "too-many-edits",
                         "reason": "only the first %d edit blocks are considered"
                                   % MAX_BLOCKS})
        blocks = blocks[:MAX_BLOCKS]
    seen = set()
    for n, block in enumerate(blocks):
        try:
            if block["path"] in seen:
                raise Rejected("ambiguous-edit",
                               "more than one block edits %s in this answer; "
                               "ask for them as one block" % block["path"])
            p = validate(block, root)
            seen.add(block["path"])
        except Rejected as exc:
            rejected.append({"path": block["path"], "rule": exc.rule,
                             "reason": exc.reason})
            bus.emit("edit_rejected", task_id=task_id, path=block["path"],
                     rule=exc.rule, reason=exc.reason)
            bus.emit("policy", task_id=task_id, gate="edits#" + exc.rule,
                     outcome="blocked", detail=exc.reason)
            continue
        p["dependencies"] = _check_dependencies(p["dependencies"])
        p.update(id="%s-e%d" % (task_id, n + 1), task_id=task_id,
                 root=os.path.realpath(root), corpus=corpus_id,
                 created=time.time(), outcome=None)
        with _lock:
            _proposals[p["id"]] = p
        proposed.append(p)
        _log_dependencies(p, "asked")
        bus.emit("edit", task_id=task_id, id=p["id"], path=p["path"],
                 root=p["root"], new_file=p["new_file"],
                 before_sha256=p["before_sha256"],
                 after_sha256=p["after_sha256"], after=p["after"],
                 diff=p["diff"], added=p["added"], removed=p["removed"],
                 dependencies=p["dependencies"])
    risky = [(p["path"], d) for p in proposed for d in p["dependencies"]
             if d.get("known")]
    if risky:
        bus.notify("vulns", "A proposed edit adds a dependency with a known "
                   "vulnerability",
                   "%s. The diff carries the warning; v0.5.0 shows it and "
                   "does not refuse the edit." % "; ".join(
                       "%s: %s %s (%s, %s)" % (
                           path, d["name"], d["version"],
                           ", ".join((d["known"].get("vulns") or [])[:3]),
                           d["known"].get("band")) for path, d in risky[:6]),
                   severity="warning", task_id=task_id)
    if proposed:
        bus.notify("edits", "Edit proposed for review",
                   "%d proposed change%s (%s). Nothing is written until a "
                   "person accepts it in the editor."
                   % (len(proposed), "" if len(proposed) == 1 else "s",
                      ", ".join(p["path"] for p in proposed)),
                   severity="info", task_id=task_id,
                   files=[p["path"] for p in proposed])
    if rejected:
        bus.notify("edits", "Proposed edit not shown",
                   "; ".join("%s: %s" % (r["path"], r["reason"]) for r in rejected),
                   severity="warning", task_id=task_id)
    _prune()
    return {"proposed": proposed, "rejected": rejected}


def _prune():
    cutoff = time.time() - KEEP_S
    with _lock:
        for key in [k for k, p in _proposals.items() if p["created"] < cutoff]:
            del _proposals[key]


def get(edit_id: str):
    with _lock:
        p = _proposals.get(edit_id)
        return dict(p) if p else None


def record_result(edit_id: str, outcome: str, detail: str = "",
                  actor: str = "") -> dict:
    """
    What the editor reports happened to a proposal: accepted, rejected or
    failed. Recorded as reported - the router did not perform it and cannot
    verify it.
    """
    if outcome not in ("accepted", "rejected", "failed"):
        raise ValueError("outcome must be accepted, rejected or failed")
    with _lock:
        p = _proposals.get(edit_id)
        if p is None:
            raise ValueError("unknown or expired edit %r" % edit_id)
        if p["outcome"]:
            raise ValueError("edit %s was already reported as %s"
                             % (edit_id, p["outcome"]))
        p["outcome"] = outcome
        path, task_id = p["path"], p["task_id"]
        snapshot = dict(p)
    _log_dependencies(snapshot, outcome)
    title = {"accepted": "Edit accepted and applied by the editor",
             "rejected": "Edit rejected",
             "failed": "Edit could not be applied"}[outcome]
    bus.notify("edits", title,
               "%s%s. Reported by the editor (%s); the router wrote nothing."
               % (path, " - " + detail if detail else "", actor or "client"),
               severity="warning" if outcome == "failed" else "info",
               task_id=task_id, edit=edit_id, path=path, outcome=outcome)
    bus.emit("edit_result", task_id=task_id, id=edit_id, path=path,
             outcome=outcome, detail=detail)
    return {"id": edit_id, "outcome": outcome}
