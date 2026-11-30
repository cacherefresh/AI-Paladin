"""
Explore solutions and Suggest hardening: what to do about a finding.

Three kinds of text, kept apart and labelled wherever they are shown:

  THE RECORD      what the vulnerability database says, word for word
                  (record_view). Nothing is added or reworded.
  THE MODEL'S     an optional plain-language explanation, and a hardening
  READING         suggestion, from the ON-PREM model (explain_prompt,
                  harden_prompt). It is advice and it can be wrong. It runs
                  on this machine with no external network; the dependency
                  list is never sent to BIG-AI.
  A COMMAND       for a system package, the upgrade command for an
                  administrator (system_command), built here from the
                  package names. It is shown as text with a Copy button.

NOTHING HERE INSTALLS, UPGRADES OR REMOVES ANYTHING, and nothing here runs
a command. Where the record names a fixed version and the package is in a
manifest in the project folder, the model is asked for the change as an
edit block, which goes through the reviewed-edit flow
(ai_paladin/nodes/edits.py): a diff a person accepts or rejects in the
editor. The router writes no file.
"""

import os
import re

from ai_paladin.security import manifests
from ai_paladin.server import osv, vulns

_SAFE_PKG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.+:_\-]*$")
MAX_DETAILS = 3000

RECORD_LABEL = ("From the vulnerability database record (OSV.dev), word for "
                "word.")
MODEL_LABEL = ("The on-prem model's reading. It is advice, it can be wrong, "
               "and nothing is changed by it.")


def find(key: str):
    """(finding, record) for a finding key, or (None, None)."""
    store = vulns.load()
    f = next((x for x in vulns.findings(store) if x["key"] == key), None)
    if f is None:
        return None, None
    return f, store["records"].get(f["id"]) or {}


def _ranges(record: dict, ecosystem: str, name: str) -> list:
    """The affected ranges for this package, as the record states them."""
    out = []
    for a in record.get("affected") or []:
        if not isinstance(a, dict) or not osv._same_package(a, ecosystem, name):
            continue
        for r in a.get("ranges") or []:
            if (r or {}).get("type") == "GIT":
                continue
            parts = []
            for e in (r or {}).get("events") or []:
                for kind in ("introduced", "fixed", "last_affected", "limit"):
                    if isinstance(e, dict) and e.get(kind) is not None:
                        parts.append("%s %s" % (kind.replace("_", " "), e[kind]))
            if parts:
                out.append(", ".join(parts))
    return out


def record_view(key: str) -> dict:
    """What the Explore solutions dialog shows before any model is asked."""
    f, rec = find(key)
    if f is None:
        raise ValueError("no such finding")
    return {
        "finding": f,
        "label": RECORD_LABEL,
        "record": {
            "id": rec.get("id"), "aliases": rec.get("aliases") or [],
            "summary": rec.get("summary") or "",
            "details": rec.get("details") or "",
            "published": rec.get("published"), "modified": rec.get("modified"),
            "affected": _ranges(rec, f["ecosystem"], f["name"]),
            "fixed_versions": f["fixed_versions"],
            "missing": bool(rec.get("_missing")),
        },
        "severity": {"text": vulns.severity_text(f),
                     "source": f["severity_source"], "vector": f["vector"]},
        "links": f["links"],
        "model_label": MODEL_LABEL,
        "can_edit": bool(manifest_for(f)) and bool(f["fixed"]),
    }


def _facts(f: dict, rec: dict) -> str:
    lines = [
        "Record id: %s (%s)" % (rec.get("id"), ", ".join(rec.get("aliases")
                                                         or []) or "no aliases"),
        "Package: %s (%s), version found: %s" % (f["name"], f["ecosystem"],
                                                 f["version"]),
        "Severity: %s (%s)" % (vulns.severity_text(f), f["severity_source"]),
        "Affected ranges in the record: %s"
        % ("; ".join(_ranges(rec, f["ecosystem"], f["name"])) or "none stated"),
        "Fixed versions named in the record: %s"
        % (", ".join(f["fixed_versions"]) or "none"),
        "Seen in: %s" % ("; ".join(f["where"]) or "the package log"),
        "Summary in the record: %s" % (rec.get("summary") or "(none)"),
        "Details in the record:\n%s" % ((rec.get("details") or "(none)")
                                        [:MAX_DETAILS]),
    ]
    return "\n".join(lines)


def explain_prompt(key: str) -> str:
    f, rec = find(key)
    if f is None:
        raise ValueError("no such finding")
    return (
        "Explain this known vulnerability in plain language for a developer "
        "who has it in a project. Use ONLY the facts below, which come from "
        "the vulnerability database record. Say what the flaw is, who is "
        "affected, and what fixes it. If the record does not say something, "
        "say that it does not say; do not guess, and do not invent version "
        "numbers or CVE numbers. Keep it under 200 words. Do not propose "
        "file edits.\n\n" + _facts(f, rec))


def manifest_for(f: dict, root: str = None):
    """The project manifest (relative path) that pins this finding's
    package, when the finding was seen in the project folder; else None."""
    if "project" not in (f.get("scopes") or []):
        return None
    root = root or vulns.PROJECT_ROOT()
    if not root:
        return None
    want = manifests.norm(f["ecosystem"], f["name"])
    best = None
    for rel in f.get("where") or []:
        path = os.path.join(root, rel)
        if not manifests.kind_of(rel) or not os.path.isfile(path):
            continue
        for d in manifests.parse_file(path):
            if (manifests.norm(d["ecosystem"], d["name"]) == want
                    and d["version"] == f["version"]):
                # a manifest a person edits, before a generated lockfile
                is_lock = os.path.basename(rel) in manifests.LOCKFILES
                if best is None or (best[1] and not is_lock):
                    best = (rel, is_lock)
    return best[0] if best else None


def harden_prompt(key: str) -> dict:
    """
    {"prompt", "manifest", "edits"}: what to ask the on-prem model, the
    project manifest to stage (or None), and whether an edit block is asked
    for. An edit is asked for only when the record names a fixed version AND
    the package is pinned in a manifest in the project folder.
    """
    f, rec = find(key)
    if f is None:
        raise ValueError("no such finding")
    if f["group"] == "system":
        raise ValueError("a system package is fixed by an administrator; "
                         "see the command")
    manifest = manifest_for(f)
    edits = bool(manifest and f["fixed"])
    if edits:
        ask = (
            "The package is pinned in the project file `%s`, shown in the "
            "context. Propose the smallest change to that file that moves "
            "%s from %s to %s, the fixed version named in the record, as "
            "one edit block. Before the block, say in two or three "
            "sentences what the change does and what a person should check "
            "before accepting it (for example, whether the new version "
            "changes behaviour they rely on). Use only version numbers "
            "named in the facts below."
            % (manifest, f["name"], f["version"], f["fixed"]))
    elif f["fixed"]:
        ask = (
            "Suggest how to close it. The record names a fixed version "
            "(%s). The package is not pinned in a project manifest you can "
            "edit, so describe the change as text: which file or command a "
            "person would use to move to the fixed version. Do not write an "
            "edit block. Use only version numbers named in the facts below."
            % f["fixed"])
    else:
        ask = (
            "The record names no fixed version. Suggest other ways to "
            "reduce the risk, as text: a configuration change, avoiding the "
            "vulnerable feature, removing or replacing the dependency, or a "
            "compensating control. Say plainly that there is no fixed "
            "version in the record. Do not write an edit block and do not "
            "invent version numbers.")
    prompt = ("Suggest hardening for this known vulnerability. You only "
              "advise: you cannot install, upgrade or run anything, and a "
              "person reviews whatever you propose.\n\n%s\n\nFacts from the "
              "vulnerability database record:\n%s" % (ask, _facts(f, rec)))
    return {"prompt": prompt, "manifest": manifest, "edits": edits}


# ---------------------------------------------------------------------------
# System packages: a command for an administrator. Text only.
# ---------------------------------------------------------------------------

_RESTART = re.compile(r"^(linux|linux-.*|kernel.*)$")
_LIBS = ("glibc", "libc6", "musl", "systemd", "openssl", "dbus")


def system_command(key: str) -> dict:
    """
    {"command", "notes": [...], "label"} for a system finding. The command
    is the distribution's own upgrade command for the installed packages
    built from the affected source package. AI-Paladin does not run it:
    it needs an administrator, and this router never runs sudo.
    """
    f, rec = find(key)
    if f is None:
        raise ValueError("no such finding")
    if f["group"] != "system":
        raise ValueError("that finding is not a system package")
    base = f["ecosystem"].split(":", 1)[0]
    names = [n for n in (f.get("where") or [f["name"]]) if _SAFE_PKG.match(n)]
    notes = ["Needs an administrator. AI-Paladin does not run this command "
             "and never runs sudo."]
    if not f["fixed"]:
        return {"command": "", "label": "No command",
                "notes": ["The distribution has not published a fixed version "
                          "for %s in this release, so there is nothing to "
                          "upgrade to yet." % f["name"]] + notes}
    if not names:
        return {"command": "", "label": "No command",
                "notes": ["The installed package names could not be read "
                          "safely; upgrade %s with your package manager."
                          % f["name"]] + notes}
    pkgs = " ".join(names)
    if base in ("Debian", "Ubuntu"):
        command = ("sudo apt-get update && sudo apt-get install "
                   "--only-upgrade %s" % pkgs)
    elif base == "Alpine":
        command = "sudo apk update && sudo apk upgrade %s" % pkgs
    else:                                         # Rocky Linux, AlmaLinux
        command = "sudo dnf upgrade %s" % pkgs
    notes.insert(0, "Fixed in %s for %s (you have %s)."
                 % (f["fixed"], f["ecosystem"], f["version"]))
    if _RESTART.match(f["name"]):
        notes.append("A new kernel is not in use until the machine restarts.")
    elif any(f["name"] == lib or f["name"].startswith(lib) for lib in _LIBS):
        notes.append("Programs that are already running keep the old "
                     "version until they restart; restarting the machine is "
                     "the simple way to be sure.")
    if base == "Ubuntu" and "esm" in str(f["fixed"]).lower():
        notes.append("This fix is published through Ubuntu Pro (ESM): it "
                     "installs only on a machine attached to a subscription.")
    return {"command": command, "notes": notes,
            "label": "A command for an administrator"}
