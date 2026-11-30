"""
The setup window's back end: what this machine needs, and installing Ollama
for this user after a person confirms it.

The setup window (ui/demo/setup.html) is the same steps as the terminal's
`ai-paladin setup`, on the same code:

    1. this machine          hwprobe.probe()
    2. Ollama                setup_cmd.install_ollama(), ollama_service.start()
    3. a model for each bot  setup_cmd.recommendations(); downloads go through
                             POST /api/models/pull, the same confirmed path
                             as the dashboard's Download button

WHAT IS ENFORCED HERE, in code, for the Ollama install:

  - it needs the API token (api_guard, like every POST) and a single-use
    confirmation the server issued for this one install, after the page
    showed the URL, the size and the folder;
  - it is refused while the off-grid posture is armed or pinned in
    policy.yaml. Sovereign does not refuse it (decision, Rob, 2026-11-30).
    LIMIT under an armed sovereign: this download is made by the router
    process, so the egress guard still applies its allowlist to it. If the
    archive's host is not on internet_access.allow_domains the download
    fails with the guard's refusal, and the guard is not widened for it;
  - it installs for this user only, under ~/.local/share/ai-paladin/ollama,
    and never runs sudo. A system-wide install is printed, not run;
  - the archive's SHA-256 must match the publisher's sha256sum.txt.
    That proves the download is complete and matches what was published.
    It is not a signature, and it does not prove who published it.

LIMIT. The token shows that a client holding it asked, not that a person
clicked: any program running as this user can read the token from loopback
(see api_guard). The hook's shell tripwire stops a Claude Code agent from
running `ai-paladin setup`; it does not cover a hand-built HTTP request.

Nothing here runs at start-up or on a timer. GET /api/setup reads state and
fetches nothing from the internet.
"""

import json
import os
import threading
import time
import urllib.parse

from ai_paladin import setup_cmd
from ai_paladin.bus import notifications as bus
from ai_paladin.nodes import bots, ollama_service
from ai_paladin.router import fit, origin
from ai_paladin.security import egress_guard
from ai_paladin.server import api_guard, downloads, hwprobe

_lock = threading.Lock()
_job = {"state": "idle", "lines": [], "started": 0.0, "ok": None}
MAX_LINES = 200


class _WindowConsole(setup_cmd.Console):
    """The terminal Console's interface, writing to the job log instead.
    ask() answers yes: the person already confirmed, through the challenge."""

    def __init__(self):
        super().__init__(assume_yes=True)

    def say(self, text=""):
        with _lock:
            _job["lines"] = (_job["lines"] + str(text).splitlines())[-MAX_LINES:]
        bus.emit("setup", line=str(text))

    def ask(self, question: str) -> bool:
        return True


def sealed() -> str:
    """Why nothing may be fetched, or ''."""
    if egress_guard.is_sealed():
        return "the off-grid posture is armed"
    pinned = setup_cmd.sealed_by_policy(bots.policy())
    if pinned:
        return ("this node is pinned to the '%s' posture (defaults.lock_mode "
                "in policy.yaml)" % pinned)
    return ""


def guard_note() -> str:
    """Under an armed sovereign, whether the router's own Ollama download
    would be stopped by the egress guard's allowlist. '' when it would not.
    The guard is not widened for setup; this only says what it will do."""
    scope = egress_guard.allowlist()
    if scope is None:
        return ""
    allow, narrow = scope
    host = urllib.parse.urlsplit(setup_cmd.RELEASE_BASE).hostname
    if egress_guard.host_allowed(host, allow, narrow):
        return ""
    return ("The sovereign posture is armed and %s is not on "
            "internet_access.allow_domains, so the egress guard will refuse "
            "the Ollama download made by the router. Add that host (and the "
            "hosts its downloads redirect to) to allow_domains, or install "
            "Ollama yourself. Model downloads are made by Ollama, outside "
            "the router's guard, and are not affected." % host)


def needs() -> list:
    """What is missing, one line each. Empty when setup has nothing to do."""
    out = []
    oll = bots.hardware()["ollama"]
    if oll["mode"] == "none":
        out.append("Ollama is not installed")
    elif not ollama_service.answering():
        out.append("Ollama is installed and not running")
    for bot in bots.BOTS:
        eff = bots.effective(bot)
        if eff["stopped"]:
            out.append("%s has no model: %s" % (bot, eff["stopped"]))
    return out


def _rec_row(row: dict) -> dict:
    rec = row["rec"]
    out = {"bot": row["bot"], "now": row["now"], "stopped": row["stopped"],
           "installed": row["installed"], "model": None}
    if rec:
        m = rec["model"]
        out["model"] = {"id": m["id"], "name": m.get("name", m["id"]),
                        "weights_gb": m.get("weights_gb"),
                        "vendor": m.get("vendor"), "origin": m.get("origin"),
                        "license": m.get("license"),
                        "tier": rec["tier"], "speed": rec["speed"]}
    return out


def state() -> dict:
    bots.forget("installed")
    hw = bots.hardware()
    oll = hw["ollama"]
    answering = ollama_service.answering()
    rows, best = setup_cmd.recommendations(bots, fit, hw)
    names = bots.installed() if answering else None
    with _lock:
        job = {"state": _job["state"], "lines": list(_job["lines"]),
               "ok": _job["ok"]}
    name = setup_cmd.archive_name()
    return {
        "needs": needs(),
        "sealed": sealed(),
        "guard_note": guard_note(),
        "hardware": hw,
        "summary": hwprobe.summary_lines(hw),
        "ollama": {
            "mode": oll["mode"], "answering": answering,
            "startable": bool(ollama_service.startable(oll)),
            "archive": name,
            "source": (setup_cmd.RELEASE_BASE + name) if name else "",
            "approx_gb": setup_cmd.ARCHIVE_GB,
            "target": hwprobe.managed_ollama_dir(hwprobe.System()),
            "can_unpack": setup_cmd.can_unpack(),
            "system_install": setup_cmd.SYSTEM_INSTALL,
            "service_start": "sudo systemctl start ollama",
        },
        "job": job,
        "pulls": downloads.state(),
        "rule": origin.describe(bots.origin_rule()),
        "bots": [_rec_row(r) for r in rows],
        "best": _rec_row({"bot": "engineer", "rec": best, "now": "",
                          "stopped": "", "installed": None})["model"]
                if best else None,
        "best_installed": (None if not best or names is None else
                           bots.is_installed(best["model"]["id"], names)),
    }


def _refuse(why: str, actor: str):
    bus.notify("models.download", "Ollama install refused",
               "Ollama was not installed: %s. Asked by %s." % (why, actor),
               severity="warning", actor=actor)
    raise PermissionError(why)


def install(data: dict, actor: str, start=True) -> dict:
    """
    Install Ollama for this user, after a confirmation. Raises ValueError,
    PermissionError or api_guard.ConfirmationRequired.
    """
    why = sealed()
    if why:
        _refuse(why + " - nothing may be fetched from outside this machine",
                actor)
    oll = bots.hardware()["ollama"]
    if oll["mode"] != "none":
        raise ValueError("Ollama is already installed (%s)" % oll["mode"])
    name = setup_cmd.archive_name()
    if not name:
        raise ValueError("there is no official Ollama archive for this "
                         "processor type")
    if not setup_cmd.can_unpack():
        raise ValueError("unpacking Ollama needs the `zstd` program, which "
                         "was not found. On Ubuntu an administrator runs: "
                         "sudo apt install zstd")
    with _lock:
        if _job["state"] == "running":
            raise ValueError("the Ollama install is already running")

    url = setup_cmd.RELEASE_BASE + name
    target = hwprobe.managed_ollama_dir(hwprobe.System())
    change = json.dumps({"install": "ollama", "url": url, "into": target},
                        sort_keys=True)
    if not api_guard.CONFIRMATIONS.consume(data.get("confirm"), change):
        size = setup_cmd.remote_size(url)
        raise api_guard.ConfirmationRequired(
            "This downloads Ollama (%s) from %s and installs it for this "
            "user in %s. No sudo. The download is checked against the "
            "publisher's SHA-256 list."
            % ("%.2f GB" % (size / 1e9) if size
               else "about %.1f GB" % setup_cmd.ARCHIVE_GB, url, target),
            api_guard.CONFIRMATIONS.issue(change))

    with _lock:
        _job.update(state="running", lines=[], started=time.time(), ok=None)
    bus.notify("models.download", "Ollama install started",
               "Downloading %s into %s. Confirmed by %s." % (url, target, actor),
               severity="warning", actor=actor, url=url)
    if start:
        threading.Thread(target=_run, args=(target,), daemon=True).start()
    return {"state": "running"}


def _run(target: str, installer=None, starter=None):
    console = _WindowConsole()
    ok = False
    try:
        ok = (installer or setup_cmd.install_ollama)(target, console)
        if ok:
            bots.forget("hw", "installed")
            ok = _start(console, starter)
    except Exception as exc:              # the job must always finish
        console.say("Install failed: %s" % exc)
        ok = False
    with _lock:
        _job.update(state="done", ok=ok)
    bus.emit("setup", done=True, ok=ok)
    bus.notify("models.download",
               "Ollama installed" if ok else "Ollama install failed",
               "\n".join(_job["lines"][-3:]),
               severity="info" if ok else "warning")


def _start(console, starter=None) -> bool:
    binary = ollama_service.startable(bots.hardware()["ollama"])
    if not binary:
        console.say("Installed, but no Ollama program was found to start.")
        return False
    console.say("Starting %s serve ..." % binary)
    ok = (starter or ollama_service.start)(binary, bots.settings()["kv_cache"])
    bots.forget("hw", "installed")
    console.say("Ollama is answering." if ok else
                "It did not start; see ollama.log in the log folder.")
    return ok


def start_ollama(actor: str) -> dict:
    """Start an Ollama this user owns. A system service is never started."""
    if ollama_service.answering():
        return {"ok": True, "detail": "Ollama is already answering"}
    oll = bots.hardware()["ollama"]
    if oll["mode"] == "system-service":
        raise ValueError("Ollama runs as a system service here. An "
                         "administrator starts it: sudo systemctl start ollama")
    binary = ollama_service.startable(oll)
    if not binary:
        raise ValueError("no Ollama is installed for this user")
    ok = ollama_service.start(binary, bots.settings()["kv_cache"])
    bots.forget("hw", "installed")
    bus.notify("routing.local" if ok else "agent.error",
               "Ollama started" if ok else "Ollama did not start",
               "%s serve, asked by %s from the setup window." % (binary, actor),
               severity="info" if ok else "warning")
    return {"ok": ok, "detail": "Ollama is answering" if ok else
            "it did not start; see ollama.log in the log folder"}
