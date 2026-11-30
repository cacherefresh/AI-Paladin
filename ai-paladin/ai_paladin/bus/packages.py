"""
The package log: which packages came onto this machine through AI work.

An append-only file, packages.jsonl, in the log folder beside events.jsonl.
One line per package event:

    {"ts": "...",
     "source":  "big-ai" | "on-prem" | "setup",
     "via":     "hook:Bash" | "hook:resolved" | "edit:requirements.txt"
                | "setup:ollama" | "setup:model",
     "ecosystem": "PyPI" | "npm" | "crates.io" | "Go" | "RubyGems"
                | "apt" | "dnf" | ... | "ollama" | "ollama-model",
     "name": "requests", "version": "2.32.3" | null,
     "resolved": true | false,
     "command": "pip install requests", "task_id": "...",
     "outcome": "asked" | "allowed" | "blocked" | "accepted" | "rejected"
                | "installed" | "failed"}

plus, when known: `spec` (a version range the command gave), `manager`,
`rule` and `reason` (a hook refusal), `where` (the file a resolved version
was read from), `path` (a manifest), `change` (added / changed / removed, for
an edit) and, once the vulnerability check has run, `score`, `band`,
`vulns` and `would_block_at`.

WHO WRITES IT

    big-ai    the Claude Code hook, for install commands an agent asks to
              run: `allowed` or `blocked` is the hook's verdict, which this
              log does not influence. Later, a `hook:resolved` line gives
              the version read back from disk.
    on-prem   ai_paladin/nodes/edits.py, for a proposed edit that changes a
              dependency file: `asked` when proposed, `accepted` or
              `rejected` when a person decides.
    setup     AI-Paladin's own confirmed downloads (Ollama, models).

WHAT IT DOES NOT COVER, stated wherever this log is described:

  - A person typing `pip install` in a terminal, a package a program
    fetches for itself, and anything on another machine are not seen.
  - A logged command is a REQUEST. `resolved: false` means the version was
    not in the command; the version that was installed is known only from a
    later `resolved: true` line, read from disk, when one could be read.
  - The hook is a guardrail, not a security boundary (docs/ROADMAP.md,
    section 9). An agent that gets past the hook is not in this log.

NO ROTATION, like the other audit logs in this folder (events.jsonl,
hooks.jsonl, metrics.jsonl): the file grows until a person moves it. The
reader here looks at the last TAIL_BYTES only.

This module is run by the hook, so it imports nothing but the standard
library and ai_paladin.paths.

THE HOOK'S QUESTION TO THE ROUTER (ask_router). For an install command that
names an exact version, the hook asks the running router what the
vulnerability database knows about it, over loopback, and writes the answer
on the log line. It is a question, not a gate: v0.5.0 never refuses an
install because of the answer, and with no router running the line says
"not checked".
"""

import json
import os
import time
from datetime import datetime, timezone

from ai_paladin.paths import log_file

SINK = log_file("packages.jsonl")
PENDING = log_file("packages-pending.json")
# Written by the router at start (ai_paladin/server/vulns.py): its port and
# a token good only for POST /api/vulns/check.
HOOK_ENDPOINT = log_file("hook-endpoint.json")
ASK_TIMEOUT_S = 6.0

TAIL_BYTES = 8 << 20
PENDING_MAX_AGE = 24 * 3600        # stop looking for a version after a day
PENDING_MAX = 500

SOURCES = ("big-ai", "on-prem", "setup")
# Outcomes that mean the package went, or was let, onto the machine.
HAPPENED = ("allowed", "accepted", "installed")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def record(source: str, via: str, ecosystem: str, name: str,
           version: str = None, resolved: bool = False, command: str = "",
           task_id: str = "", outcome: str = "asked", **extra) -> dict:
    """Append one line. Never raises: a full disk must not break the hook
    or a download. Returns the record (with "written": False if it could
    not be appended)."""
    rec = {"ts": _now(), "source": source, "via": via,
           "ecosystem": ecosystem, "name": name,
           "version": version or None, "resolved": bool(resolved),
           "command": str(command or "")[:300], "task_id": str(task_id or ""),
           "outcome": outcome}
    rec.update({k: v for k, v in extra.items() if v not in (None, "")})
    try:
        os.makedirs(os.path.dirname(SINK), exist_ok=True)
        with open(SINK, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")
    except OSError:
        return dict(rec, written=False)
    return rec


def read(limit: int = 2000, path: str = None) -> list:
    """The newest `limit` records, oldest first. Reads at most the last
    TAIL_BYTES of the file; a line cut in half at the start is dropped."""
    path = path or SINK
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            if size > TAIL_BYTES:
                fh.seek(size - TAIL_BYTES)
                fh.readline()
            raw = fh.read()
    except OSError:
        return []
    out = []
    for line in raw.decode("utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out[-limit:] if limit else out


def info() -> dict:
    try:
        st = os.stat(SINK)
        return {"path": SINK, "exists": True, "bytes": st.st_size,
                "modified": datetime.fromtimestamp(st.st_mtime,
                                                   timezone.utc).isoformat()}
    except OSError:
        return {"path": SINK, "exists": False, "bytes": 0, "modified": None}


def inventory(records: list = None) -> list:
    """
    The distinct packages in the log that have a version: one entry per
    (ecosystem, name, version), with how often it was seen, when last, and
    through what. Only requests that went ahead count (HAPPENED): a blocked
    or rejected one did not happen, and a proposal nobody has accepted yet
    has not happened. Entries without a version cannot be looked up and are left out
    too; they stay in the log.
    """
    out = {}
    for r in (read(limit=0) if records is None else records):
        if not r.get("version") or not r.get("name"):
            continue
        if r.get("outcome") not in HAPPENED:
            continue
        if r.get("change") == "removed":
            continue
        key = (r.get("ecosystem"), r.get("name"), r.get("version"))
        e = out.setdefault(key, {"ecosystem": key[0], "name": key[1],
                                 "version": key[2], "count": 0,
                                 "sources": [], "via": [], "last": "",
                                 "resolved": False})
        e["count"] += 1
        e["last"] = max(e["last"], str(r.get("ts") or ""))
        e["resolved"] = e["resolved"] or bool(r.get("resolved"))
        for field, value in (("sources", r.get("source")),
                             ("via", r.get("via"))):
            if value and value not in e[field]:
                e[field].append(value)
    return sorted(out.values(), key=lambda e: (e["ecosystem"] or "",
                                               e["name"], e["version"]))


def ask_router(pkgs: list, outcome: str = "", timeout: float = None,
               opener=None):
    """
    Ask the running router what is known about each {"ecosystem", "name",
    "version"}. Returns its answers, in order, or None when there is no
    router to ask or it did not answer in time. Loopback only; the router
    decides whether the database may be asked at all (the posture rule).
    """
    if not pkgs:
        return []
    try:
        with open(HOOK_ENDPOINT, "r", encoding="utf-8") as fh:
            where = json.load(fh)
        port, token = int(where["port"]), str(where["token"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    import urllib.request
    body = json.dumps({"packages": [{"ecosystem": p.get("ecosystem"),
                                     "name": p.get("name"),
                                     "version": p.get("version")}
                                    for p in pkgs],
                       "outcome": outcome, "actor": "hook"}).encode("utf-8")
    req = urllib.request.Request(
        "http://127.0.0.1:%d/api/vulns/check" % port, data=body,
        headers={"Content-Type": "application/json",
                 "X-AI-Paladin-Token": token})
    try:
        # No proxy: this is a loopback call and must stay one.
        op = opener or urllib.request.build_opener(
            urllib.request.ProxyHandler({}))
        with op.open(req, timeout=timeout or ASK_TIMEOUT_S) as r:
            answers = json.loads(r.read().decode("utf-8")).get("answers")
    except Exception:
        return None
    if not isinstance(answers, list) or len(answers) != len(pkgs):
        return None
    return answers


# ---------------------------------------------------------------------------
# Versions to read back later
# ---------------------------------------------------------------------------
# An allowed install with no version in the command is noted here. The next
# time anything looks (the hook's next call, or the router), the version is
# read from disk (ai_paladin/security/installed.py) and written to the log
# as a `resolved: true` line.

def _lock(fh):
    try:
        import fcntl
        fcntl.flock(fh, fcntl.LOCK_EX)
    except (ImportError, OSError):
        pass


def _load_pending() -> list:
    try:
        with open(PENDING, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _save_pending(items: list):
    if not items:
        try:
            os.remove(PENDING)
        except OSError:
            pass
        return
    tmp = "%s.%d.tmp" % (PENDING, os.getpid())
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(items[-PENDING_MAX:], fh)
    os.replace(tmp, PENDING)


def _with_pending(change):
    """Run change(items) -> (items, result) under a file lock."""
    try:
        os.makedirs(os.path.dirname(PENDING), exist_ok=True)
        with open(PENDING + ".lock", "a") as lock:
            _lock(lock)
            items, result = change(_load_pending())
            _save_pending(items)
            return result
    except OSError:
        return None


def add_pending(entries: list):
    """Note installs whose version is to be read back. Each entry:
    {"ecosystem", "name", "manager", "cwd", "venv", "command", "task_id"}."""
    if not entries:
        return
    now = time.time()
    fresh = [dict(e, asked=now) for e in entries]
    _with_pending(lambda items: (items + fresh, None))


def pending() -> list:
    return _load_pending()


def resolve_pending(lookup=None, now: float = None) -> list:
    """
    Try to read back the version of every noted install. Writes a
    `hook:resolved` line for each one found and returns those records.
    Entries not found stay noted until PENDING_MAX_AGE, then are dropped;
    their log line keeps `resolved: false`.
    """
    if not os.path.exists(PENDING):
        return []
    if lookup is None:
        from ai_paladin.security import installed
        lookup = installed.version_of
    now = time.time() if now is None else now
    written = []

    def change(items):
        keep = []
        for e in items:
            try:
                env = {"VIRTUAL_ENV": e["venv"]} if e.get("venv") else {}
                ver, where = lookup(e.get("ecosystem"), e.get("name"),
                                    e.get("cwd") or "/", env,
                                    e.get("manager") or "")
            except Exception:
                ver, where = None, None
            if ver:
                written.append(record(
                    "big-ai", "hook:resolved", e.get("ecosystem"),
                    e.get("name"), version=ver, resolved=True,
                    command=e.get("command", ""), task_id=e.get("task_id", ""),
                    outcome="installed", manager=e.get("manager"),
                    where=where))
            elif now - float(e.get("asked") or 0) < PENDING_MAX_AGE:
                keep.append(e)
        return keep, None

    _with_pending(change)
    return written
