"""
AI-Paladin demo server. Python standard library only - no venv, no pip, no
build step. Run it, open the browser, demo.

    python3 -m server.app          # from ai-paladin/

Endpoints
    GET  /                      the chat UI
    GET  /api/config            modes, corpora, palette, node status
    POST /api/classify          dry-run the router. NO model is invoked.
    POST /api/run               execute an approved decision
    GET  /api/events?since=N    polled event stream (tokens, phases, timings)
    GET  /api/notifications     the notification screen's data
    POST /api/notifications/read
    GET  /api/health            on-prem node reachability
    GET  /api/org               subagent roster + availability
    GET  /api/posture           sealed-posture state + guard self-test result
    POST /api/posture           change posture (refused when lock_mode is set)
    GET  /api/onprem            model catalog, selected model, internet access
    POST /api/onprem            select a model and/or set internet access
    GET  /setup                 the setup window's page
    GET  /api/setup             what setup would do: hardware, Ollama, a model
                                per bot, what is missing
    POST /api/setup/ollama      install Ollama for this user, after a
                                confirmation; never when sealed; no sudo
    POST /api/setup/ollama/start  start an Ollama this user owns
    GET  /api/hardware          what this machine has (cores, RAM, GPUs, Ollama)
    GET  /api/bots              each bot's model, sliders, fit; the model rules
    POST /api/bots              change a bot, the GPU switch, K/V cache type,
                                or the model-origin rule
    POST /api/models/pull       download one model, after a confirmation;
                                refused while off-grid is armed
    POST /api/workspace         register the editor's project folder as a corpus
    POST /api/edits/result      the editor reports what a person did with a
                                proposed edit (the router never writes files)
    POST /api/models/custom     add a model to custom_models.yaml
    POST /api/models/custom/remove
    GET  /api/packages          the package log: recent lines and the
                                distinct packages that have a version
    GET  /api/vulns             the vulnerability scan: settings, findings,
                                the top-bar chip. Reads; sends nothing.
    POST /api/vulns/scan        Scan now. Asks OSV.dev only when
                                vulns.osv_query_allowed() says the posture
                                allows it.
    POST /api/vulns/settings    the scan switch and the per-scope switches
    POST /api/vulns/accept      mark a finding accepted / not applicable,
                                with a reason; or undo that
    GET  /api/vulns/record      one finding: the database record, word for
                                word. No model is asked.
    POST /api/vulns/explain     ask the ON-PREM model to explain a finding
    POST /api/vulns/harden      a hardening suggestion: for a project
                                package, from the on-prem model (with a
                                reviewed edit when a fix is named); for a
                                system package, the administrator's command
                                as text. Nothing is installed or run.
    POST /api/vulns/check       the hook's log-only question about a
                                version. Its own single-purpose token.
                                Never blocks anything.
"""

import contextlib
import json
import yaml
import os
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from ai_paladin.bigai import simulated as bigai
from ai_paladin.bus import metrics
from ai_paladin.bus import notifications as bus
from ai_paladin.bus import packages
from ai_paladin.nodes import bots
from ai_paladin.nodes import edits
from ai_paladin.nodes import ollama_service
from ai_paladin.nodes import ollama_worker
from ai_paladin.nodes import web_tools
from ai_paladin.router import dispatch
from ai_paladin.router import origin
from ai_paladin.router import postures
from ai_paladin.nodes.subagents import Org
from ai_paladin.security import egress_guard
from ai_paladin.server import advice
from ai_paladin.server import api_guard
from ai_paladin.server import downloads
from ai_paladin.server import hwprobe
from ai_paladin.server import kvstats
from ai_paladin.server import setup_flow
from ai_paladin.server import vulns
from ai_paladin.server import window
from ai_paladin.router.classifier import (CORPORA, Config, list_corpus_files,
                                          register_workspace)

from ai_paladin import __version__, config_layers
from ai_paladin.paths import CONFIG_DIR, LOG_DIR, shipped, user_config
UI_DIR = shipped("ui", "demo")
PORT = int(os.environ.get("PALADIN_PORT", "8722"))

CFG = Config()
ORG = Org()

LOCAL_MODELS_PATH = user_config("local_models.yaml")

# Agent state palette. Chosen so the mapping is intuitive without a legend:
# red stops, green produces, amber deliberates, blue absorbs, purple directs.
PALETTE = {
    "idle":       {"color": "#64748b", "label": "Idle",              "hint": "Dormant, awaiting work"},
    "thinking":   {"color": "#f59e0b", "label": "Thinking",          "hint": "Reasoning about the request"},
    "reading":    {"color": "#3b82f6", "label": "Reading code",      "hint": "Ingesting local files"},
    "retrieving": {"color": "#06b6d4", "label": "Retrieving",        "hint": "Reaching outside for information"},
    "planning":   {"color": "#a855f7", "label": "Planning",          "hint": "Writing plans & checklists, like a manager"},
    "coding":     {"color": "#22c55e", "label": "Writing code",      "hint": "Producing code, like a developer"},
    "error":      {"color": "#ef4444", "label": "Error",             "hint": "Something failed - human needed"},
}

# In-flight decisions awaiting a human decision at the egress gate.
_pending = {}
_pending_lock = threading.Lock()

# Current posture of the NODE, not of a request. Selecting off-grid seals the
# whole process, and sovereign scopes it to the allowlist, the way selecting
# a firewall rule changes the firewall rather than one packet.
_posture_lock = threading.Lock()
_posture = {"mode": None}


def locked_mode():
    """Operator pin from policy.yaml (or policy.local.yaml, which can only
    narrow it). None means the mode bar is live."""
    lm = postures.resolve(CFG.policy.get("defaults", {}).get("lock_mode"),
                          CFG.modes)
    return lm if lm in CFG.modes else None


def sovereign_allowlist():
    """(allow, narrow) for the sovereign scope: policy.yaml's
    internet_access.allow_domains, and policy.local.yaml's narrowing filter
    (None when there is none)."""
    ia = CFG.policy.get("internet_access", {}) or {}
    narrow = ia.get("allow_domains_local")
    return (postures.norm_domains(ia.get("allow_domains")),
            None if narrow is None else postures.norm_domains(narrow))


def _apply_guard(mode_id: str, mode: dict, actor: str, was=None):
    """Arm, re-scope or disarm the egress guard for a posture."""
    if postures.is_off_grid(mode):
        egress_guard.arm("Mode '%s' selected by %s." % (mode_id, actor),
                         actor=actor, scope=egress_guard.SCOPE_LOOPBACK,
                         posture=mode_id)
    elif mode.get("block_bigai"):
        allow, narrow = sovereign_allowlist()
        egress_guard.arm("Mode '%s' selected by %s." % (mode_id, actor),
                         actor=actor, scope=egress_guard.SCOPE_ALLOWLIST,
                         allow=allow, narrow=narrow, posture=mode_id)
    elif egress_guard.status()["armed"]:
        egress_guard.disarm("Mode changed %s -> %s by %s. Egress is available "
                            "again." % (was, mode_id, actor), actor=actor)


def set_posture(mode_id: str, actor: str = "ui") -> dict:
    """
    Apply a mode as the node's posture, arming or disarming the egress guard.
    Both transitions are audited; lifting the perimeter is logged louder than
    raising it, because it is the one an auditor will ask about.
    """
    mode_id = postures.resolve(mode_id, CFG.modes)
    mode = CFG.modes.get(mode_id)
    if not mode:
        raise ValueError("unknown mode %r" % mode_id)
    # Decide under the lock, act outside it. posture_state() takes the same
    # lock, so returning from inside this block would deadlock the node on the
    # most ordinary input there is: clicking the mode that is already selected.
    with _posture_lock:
        was = _posture["mode"]
        changed = was != mode_id
        if changed:
            _posture["mode"] = mode_id
    if not changed:
        return posture_state()

    try:
        _apply_guard(mode_id, mode, actor, was)
    except egress_guard.EgressBlocked:
        # Fail closed: the posture was not entered, so do not report it.
        with _posture_lock:
            _posture["mode"] = was
        raise
    if mode.get("block_bigai") and not postures.is_off_grid(mode):
        # The new sovereign is a deliberate choice: say what it allows.
        allow, narrow = sovereign_allowlist()
        bus.notify("posture.sealed", "Sovereign posture chosen",
                   "Chosen by %s (was %s). BIG-AI is blocked. The on-prem "
                   "model's internet access setting applies, %s."
                   % (actor, was,
                      "to %s only" % ", ".join(allow) if allow else
                      "but internet_access.allow_domains is empty, so no "
                      "host may be reached"),
                   severity="warning", actor=actor, posture=mode_id)
    return posture_state()


def posture_state() -> dict:
    g = egress_guard.status()
    with _posture_lock:
        mode_id = _posture["mode"]
    mode = CFG.modes.get(mode_id, {})
    if g["armed"] and g["scope"] == egress_guard.SCOPE_ALLOWLIST:
        scope = ("loopback plus allow_domains: %s" % ", ".join(g["allow"])
                 if g["allow"] else
                 "loopback only (sovereign with an empty allow_domains)")
    else:
        scope = "loopback only (127.0.0.0/8, ::1, AF_UNIX)"
    return {
        "mode": mode_id,
        "sealed": postures.is_off_grid(mode),
        "bigai_blocked": postures.blocks_bigai(mode),
        "order": [m for m in postures.ORDER if m in CFG.modes],
        "lock_mode": locked_mode(),
        "migrated": list(CFG.report.get("postures", {}).get("migrated", [])),
        "guard": {
            "installed": g["installed"],
            "verified": g["verified"],
            "armed": g["armed"],
            "posture_scope": g["scope"],
            "allow": list(g["allow"]),
            "since": g["since"],
            "reason": g["reason"],
            "blocks": g["blocks"],
            "last_block": g["last_block"],
            "scope": scope,
            "self_test": g["self_test"],
        },
    }


# ---------------------------------------------------------------------------
# The vulnerability scan (ai_paladin/server/vulns.py) reads the router's own
# view of the policy, the posture and the keyword list, so that what it may
# send is decided by what is in force now.
# ---------------------------------------------------------------------------

def _posture_now() -> str:
    with _posture_lock:
        mode = _posture["mode"]
    return mode or locked_mode() or CFG.policy.get("defaults", {}).get(
        "mode", "slow")


vulns.POLICY = lambda: CFG.policy
vulns.POSTURE = _posture_now
vulns.KEYWORD_GROUPS = lambda: CFG.groups
# A proposed edit that adds a dependency is shown with what is known about
# that version. Log only: v0.5.0 does not refuse the edit.
edits.DEPENDENCY_CHECK = lambda pkgs: vulns.check(pkgs, actor="edit",
                                                  notify=False)

_hook_token = {"value": ""}
PACKAGE_LOG_COVERS = (
    "Install commands a Claude Code agent asks to run, when the hook is "
    "installed; dependency changes in edits the on-prem model proposes; and "
    "AI-Paladin's own downloads. Not a person typing an install command, a "
    "package a program fetches for itself, or another machine. A logged "
    "command is a request, not proof of what was installed.")


def packages_state(limit: int = 200) -> dict:
    limit = max(1, min(int(limit or 200), 2000))
    return {"file": packages.info(), "covers": PACKAGE_LOG_COVERS,
            "records": list(reversed(packages.read(limit))),
            "inventory": packages.inventory(),
            "awaiting_version": len(packages.pending())}


def advise(prompt: str, staged=None, corpus_id: str = "",
           edits_root: str = None, run=None) -> str:
    """
    Run a vulnerability-advice prompt on the ON-PREM model and return its
    task id; the answer arrives on the event stream like any task. It never
    goes to BIG-AI, whatever the posture: this calls the on-prem worker
    directly, on a thread sealed to loopback, with internet access off.
    Raises ValueError when the on-prem bot has no model it may run.
    """
    import uuid
    model = selected_model()
    ok, why = (bots.check("engineer", model) if model.get("id")
               else (False, model.get("stopped", "no model")))
    if not ok:
        raise ValueError("the on-prem bot has no model it may run: %s" % why)
    task_id = "advice-" + uuid.uuid4().hex[:10]

    def work():
        try:
            with egress_guard.sealed_thread("Vulnerability advice runs with "
                                            "no external network."):
                (run or ollama_worker.run)(
                    prompt, CFG, task_id, staged_files=list(staged or []),
                    corpus_id=corpus_id or CFG.policy.get("defaults", {}).get(
                        "corpus", "alpha-ip"),
                    model=model, internet="off", toggles=None,
                    options=bots.options("engineer", model),
                    edits_root=edits_root)
        except Exception as exc:
            bus.emit("phase", task_id=task_id, phase="error", detail=str(exc))
            bus.emit("done", task_id=task_id, source="onprem", elapsed_s=0,
                     error=str(exc))
    threading.Thread(target=work, daemon=True).start()
    return task_id


def harden(key: str, actor: str, run=None) -> dict:
    """Suggest hardening for one finding. Advice only; nothing is run."""
    finding, _ = advice.find(key)
    if finding is None:
        raise ValueError("no such finding")
    if finding["group"] == "system":
        return dict(advice.system_command(key), kind="system",
                    finding=finding)
    plan = advice.harden_prompt(key)
    root = vulns.PROJECT_ROOT() if plan["manifest"] else None
    from ai_paladin.router.classifier import WORKSPACE_ID
    task_id = advise(plan["prompt"],
                     staged=[plan["manifest"]] if plan["manifest"] else [],
                     corpus_id=WORKSPACE_ID if plan["manifest"] else "",
                     edits_root=root if plan["edits"] else None, run=run)
    bus.notify("vulns", "Hardening suggestion asked for",
               "%s in %s %s. The on-prem model advises%s; nothing is "
               "installed or changed. Asked by %s."
               % (finding["cve"], finding["name"], finding["version"],
                  ", and proposes an edit to %s for review" % plan["manifest"]
                  if plan["edits"] else "", actor),
               severity="info", actor=actor, task_id=task_id)
    return {"kind": "project", "task_id": task_id, "edits": plan["edits"],
            "manifest": plan["manifest"], "label": advice.MODEL_LABEL,
            "finding": finding}


def vulns_tick(n: int) -> bool:
    """One look for new arrivals. True if something had changed.

    Packages that arrived since the last look (a new package-log line, a
    project lockfile that changed) are asked about straight away
    (vulns.quick_check: only the new ones, and only when the posture
    allows). The full scan keeps its own limit: by itself never more than
    once an hour (vulns.AUTO_INTERVAL_S)."""
    if packages.pending():
        packages.resolve_pending()        # versions of earlier installs
    changed = vulns.package_list_changed()
    if n % 2 == 0:                        # the project's files: less often
        changed = vulns.project_changed() or changed
    if changed or vulns._state["quick_pending"]:
        vulns.quick_check()
        vulns.maybe_scan("changed")
    if n % 12 == 0:
        vulns.maybe_fill()                # records not read yet
    return changed


def vulns_watch(tick_s: float = 5.0):
    """The scan at start, then a look for new arrivals every few seconds."""
    vulns.package_list_changed()
    vulns.project_changed()
    vulns.scan("boot")
    vulns.maybe_fill()          # records an earlier run did not get to
    n = 0
    while True:
        time.sleep(tick_s)
        n += 1
        try:
            vulns_tick(n)
        except Exception:                 # the watcher must not die
            pass


def _installed_models():
    node = CFG.nodes.get("onprem", {})
    url = node.get("endpoint", "http://localhost:11434") + "/api/tags"
    with urllib.request.urlopen(url, timeout=3) as r:
        data = json.loads(r.read().decode("utf-8"))
    return [m["name"] for m in data.get("models", [])]


_same_tag = bots.same_tag


def onprem_health() -> dict:
    want = selected_model()["id"]
    try:
        names = _installed_models()
        return {"online": True, "models": names,
                "model_present": bool(want) and any(_same_tag(want, n)
                                                    for n in names),
                "model": want}
    except (urllib.error.URLError, OSError, ValueError, KeyError) as exc:
        return {"online": False, "error": str(exc), "model": want}


# ---------------------------------------------------------------------------
# On-prem model selection and internet access
# ---------------------------------------------------------------------------
# Which model each bot runs on, and with what resources, is a per-machine
# preference kept in local_models.yaml in the settings folder and decided in
# ai_paladin/nodes/bots.py. Internet access is NOT persisted: every boot
# starts at policy.yaml's internet_access.default, so a read/write setting
# cannot quietly survive a restart.

_onprem_lock = threading.Lock()
_onprem = {"model": None, "internet": None, "toggles": {}}

NO_MODEL = {"id": "", "name": "no model", "capabilities": [], "labels": []}


def load_catalog() -> dict:
    return bots.catalog()


def _catalog_entry(tag: str):
    return bots.entry(tag)


def selected_model() -> dict:
    """
    The on-prem bot's model. When no model passes the licence and origin
    rules the bot is stopped: `id` is '' and `stopped` says why. It never
    falls back to a model a rule refuses.
    """
    eff = bots.effective("engineer")
    if eff["entry"]:
        return eff["entry"]
    return dict(NO_MODEL, stopped=eff["stopped"])


def _ia() -> dict:
    return CFG.policy.get("internet_access", {}) or {}


def internet_modes() -> dict:
    return {m["id"]: m for m in _ia().get("modes", [])}


def internet_lock():
    lk = _ia().get("lock")
    return lk if lk in internet_modes() else None


def method_toggles() -> list:
    return web_tools.method_toggles(CFG.policy)


def method_summary(mode: str, toggles: dict) -> dict:
    """What a setting may send, and everything it may not, by name."""
    allowed = web_tools.methods_for(mode, CFG.policy, toggles)
    known = web_tools.KNOWN_METHODS - {"*"}
    return {"allowed": sorted(allowed), "blocked": sorted(known - allowed),
            "known": len(known)}


def effective_internet(protected: bool = False, sealed: bool = False) -> dict:
    """
    The setting a task actually runs with. Most restrictive wins, and the
    reason is returned so the UI and the audit log can say why.
    """
    with _onprem_lock:
        chosen = _onprem["internet"] or "off"
        toggles = dict(_onprem["toggles"])
    scoped = egress_guard.allowlist()
    if sealed or egress_guard.is_sealed():
        out = {"mode": "off", "chosen": chosen,
               "why": "off-grid posture is armed - no external network"}
    elif scoped is not None and not scoped[0]:
        out = {"mode": "off", "chosen": chosen,
               "why": "sovereign posture with an empty "
                      "internet_access.allow_domains - no host may be reached"}
    elif protected and chosen == "readwrite":
        out = {"mode": "read", "chosen": chosen,
               "why": "protected-IP task - read/write lowered to read-only"}
    else:
        out = {"mode": chosen, "chosen": chosen, "why": ""}
    if scoped is not None and scoped[0] and out["mode"] != "off":
        out["allow_domains"] = list(scoped[0])
        out["why"] = ("; ".join(w for w in (out["why"],
                      "sovereign posture - web limited to "
                      "internet_access.allow_domains (%s)"
                      % ", ".join(scoped[0])) if w))
    # The task's receipt records the toggles and the resulting method list,
    # so the audit trail says exactly what the model could send.
    out["toggles"] = toggles
    out["methods"] = sorted(web_tools.methods_for(out["mode"], CFG.policy,
                                                  toggles))
    return out


def _boot_onprem():
    default = internet_lock() or _ia().get("default", "read")
    with _onprem_lock:
        _onprem["model"] = selected_model()["id"] or None
        _onprem["internet"] = default if default in internet_modes() else "off"
        # Like the internet setting, toggles are not persisted: every boot
        # starts at policy.yaml's defaults.
        _onprem["toggles"] = web_tools.toggle_defaults(CFG.policy)


def onprem_state() -> dict:
    view = bots.state()
    sel = selected_model()
    models = []
    for m in view["models"]:
        why = m["blocked"] or ("" if m["installed"] else
                               "not downloaded" if m["installed"] is False
                               else "Ollama is not answering")
        models.append(dict(
            m, why=why,
            selectable=not why and "engineer" in (m.get("roles") or []),
            pull_hf=("ollama pull %s" % m["huggingface"])
            if m.get("huggingface") else ""))
    eff = effective_internet()
    return {
        "model": sel["id"],
        "model_name": sel.get("name", sel["id"]),
        "model_stopped": sel.get("stopped", ""),
        "ollama_online": view["ollama_online"],
        "models": models,
        "labels": view["labels"],
        "bots": view["bots"],
        "gpu": view["gpu"],
        "kv_cache": view["kv_cache"],
        "origin": view["origin"],
        "best_coding": view["best_coding"],
        "limits": view["limits"],
        "catalog_notes": view["catalog_notes"],
        "internet": eff["chosen"],
        "internet_effective": eff["mode"],
        "internet_why": eff["why"],
        "internet_lock": internet_lock(),
        "internet_modes": _ia().get("modes", []),
        "method_toggles": [dict(t, on=bool(eff["toggles"].get(t["id"])))
                           for t in method_toggles()],
        "methods": method_summary(eff["mode"], eff["toggles"]),
        "accounts": len(web_tools.account_names()),
    }


def _swap_model(old: str, new: str):
    """Free the old model's RAM, then load the new one. 96 GB is not infinite."""
    node = CFG.nodes.get("onprem", {})
    url = node.get("endpoint", "http://localhost:11434") + "/api/generate"
    def post(model, keep):
        # Load it with the on-prem bot's own options, or the first real
        # request would reload it with different ones.
        opts = dict(bots.effective("engineer")["options"], num_predict=1)
        body = json.dumps({"model": model, "prompt": "hi", "stream": False,
                           "keep_alive": keep, "options": opts}).encode()
        try:
            urllib.request.urlopen(urllib.request.Request(
                url, data=body, headers={"Content-Type": "application/json"}),
                timeout=300).read()
        except (urllib.error.URLError, OSError):
            pass
    if old and not _same_tag(old, new):
        post(old, 0)
    bus.emit("phase", phase="thinking", node="onprem-01",
             detail="Loading %s into memory" % new)
    post(new, node.get("keep_alive", "60m"))
    bus.emit("phase", phase="idle", node="onprem-01",
             detail="%s loaded" % new)


def set_onprem(data: dict, actor: str) -> dict:
    """Apply a dashboard change. Raises ValueError with a reason to refuse."""
    want_model = data.get("model")
    want_net = data.get("internet")

    # A confirmation is a single-use challenge the server issued for this
    # exact change (api_guard), never a client-sent `confirm: true`.
    change = json.dumps({k: v for k, v in data.items() if k != "confirm"},
                        sort_keys=True)
    confirmed = []

    def require_confirmation(reason):
        if not confirmed:
            confirmed.append(api_guard.CONFIRMATIONS.consume(
                data.get("confirm"), change))
        if not confirmed[0]:
            raise api_guard.ConfirmationRequired(
                reason, api_guard.CONFIRMATIONS.issue(change))
    if want_model:
        entry = _catalog_entry(want_model)
        if not entry:
            raise ValueError("model %r is not in the catalog" % want_model)
        if bots.installed() is None:
            raise ValueError("ollama is not reachable")
        # Licence, origin, role, downloaded, RAM budget - one place.
        ok, why = bots.check("engineer", entry)
        if not ok:
            if not entry.get("origin_ok"):
                bus.notify("models.origin", "Model refused by the origin rule",
                           "%s was not selected: %s." % (entry["id"], why),
                           severity="warning", actor=actor, model=entry["id"])
            raise ValueError("model %r cannot be selected: %s"
                             % (want_model, why))
    if want_net:
        if want_net not in internet_modes():
            raise ValueError("unknown internet access %r" % want_net)
        lk = internet_lock()
        if lk and want_net != lk:
            raise PermissionError("internet access is pinned to '%s' by "
                                  "internet_access.lock in router/policy.yaml" % lk)
        if internet_modes()[want_net].get("require_confirmation"):
            require_confirmation("read/write needs explicit confirmation")
    want_tog = data.get("toggles") or {}
    if not isinstance(want_tog, dict):
        raise ValueError("toggles must be an object of id -> true/false")
    defs = {t["id"]: t for t in method_toggles()}
    for tid, on in want_tog.items():
        if tid not in defs:
            raise ValueError("unknown method toggle %r" % tid)
        if internet_lock() and bool(on) != defs[tid]["default"]:
            raise PermissionError("internet access is pinned by "
                                  "internet_access.lock; method toggles stay "
                                  "at their policy defaults")
        if on and defs[tid].get("require_confirmation"):
            require_confirmation("enabling %s needs explicit confirmation"
                                 % defs[tid].get("label", tid))

    if want_model:
        bots.set_bot("engineer", {"model": entry["id"]})
    with _onprem_lock:
        old_model, old_net = _onprem["model"], _onprem["internet"]
        old_tog = dict(_onprem["toggles"])
        if want_model:
            _onprem["model"] = entry["id"]
        if want_net:
            _onprem["internet"] = want_net
        for tid, on in want_tog.items():
            _onprem["toggles"][tid] = bool(on)

    if want_model and not _same_tag(old_model or "", entry["id"]):
        bus.notify("onprem.changed", "On-prem model changed",
                   "%s -> %s (%s). Changed by %s."
                   % (old_model, entry["id"], entry.get("vendor", ""), actor),
                   severity="info", actor=actor, model=entry["id"])
        threading.Thread(target=_swap_model, args=(old_model, entry["id"]),
                         daemon=True).start()
    if want_net and want_net != old_net:
        m = internet_modes()[want_net]
        sev = {"readwrite": "critical", "read": "warning"}.get(want_net, "info")
        bus.notify("onprem.changed",
                   "On-prem internet access: %s" % m.get("short", want_net),
                   "%s -> %s by %s. %s" % (old_net, want_net, actor,
                                           " ".join(m.get("description", "").split())),
                   severity=sev, actor=actor, internet=want_net)
    for tid, on in want_tog.items():
        if bool(on) == bool(old_tog.get(tid)):
            continue
        t = defs[tid]
        # Widening write access is the event an auditor asks about.
        sev = ("critical" if on and t["writes"] else
               "warning" if on else "info")
        bus.notify("onprem.changed",
                   "Method toggle %s: %s" % (t.get("label", tid),
                                             "ON" if on else "off"),
                   "%s (%s) switched %s by %s."
                   % (t.get("label", tid), ", ".join(t["methods"]),
                      "on" if on else "off", actor),
                   severity=sev, actor=actor, toggle=tid, on=bool(on))
    return onprem_state()


def hardware_state() -> dict:
    hw = dict(bots.hardware())
    hw["ollama"] = dict(hw["ollama"], answering=bots.installed() is not None)
    return hw


def bots_state() -> dict:
    return dict(bots.state(), hardware=hardware_state(),
                kv=kvstats.state(),
                pulls=downloads.state(),
                custom_file=bots.custom_path(),
                settings_file=bots.settings_path())


def set_bots(data: dict, actor: str) -> dict:
    """
    Apply one change from the Settings menu: a bot's model or sliders, the
    GPU switch, the K/V cache type, or the model-origin rule. Raises
    ValueError / PermissionError with a reason to refuse.
    """
    change = json.dumps({k: v for k, v in data.items() if k != "confirm"},
                        sort_keys=True)

    if "origin_restrict" in data:
        want = bool(data["origin_restrict"])
        active = bots.origin_rule()
        if active["lock"]:
            bus.notify("models.origin", "Model-origin change refused",
                       "The rule is locked by model_origin.lock in "
                       "router/policy.yaml. A request to switch it %s was "
                       "refused." % ("on" if want else "off"),
                       severity="critical", actor=actor)
            raise PermissionError("the model-origin rule is locked by "
                                  "model_origin.lock in router/policy.yaml")
        if not want and active["restrict"]:
            # Lowering protection: a single-use, server-issued challenge
            # bound to this exact change, never a client-sent `confirm: true`.
            if not api_guard.CONFIRMATIONS.consume(data.get("confirm"), change):
                raise api_guard.ConfirmationRequired(
                    "switching off the %s-only rule lets every bot run models "
                    "from any vendor" % "/".join(active["allow"]),
                    api_guard.CONFIRMATIONS.issue(change))
        new = bots.set_origin_restrict(want)
        if new["restrict"] != active["restrict"]:
            bus.notify("models.origin",
                       "Model-origin rule switched %s"
                       % ("ON" if new["restrict"] else "OFF"),
                       "%s Changed by %s."
                       % (origin.describe(new).capitalize(), actor),
                       severity="info" if new["restrict"] else "critical",
                       actor=actor, restrict=new["restrict"])

    if "gpu" in data:
        bots.set_gpu(bool(data["gpu"]))
        bus.notify("onprem.changed", "GPU switched %s"
                   % ("on" if data["gpu"] else "off"),
                   "Every bot %s. Changed by %s."
                   % ("may use the GPU" if data["gpu"]
                      else "runs on the CPU only", actor),
                   severity="info", actor=actor)

    if "kv_cache" in data:
        bots.set_kv_cache(data["kv_cache"])
        how = ollama_service.how_to_apply(data["kv_cache"],
                                          bots.hardware()["ollama"])
        bus.notify("onprem.changed", "K/V cache type chosen: %s" % data["kv_cache"],
                   "Saved by %s. %s" % (actor, how["text"]),
                   severity="info", actor=actor)
        if how["automatic"]:
            # Only the Ollama AI-Paladin started itself is ever restarted.
            threading.Thread(target=ollama_service.restart,
                             args=(data["kv_cache"],), daemon=True).start()

    if data.get("bot"):
        bot = data["bot"]
        fields = {k: data[k] for k in ("model", "cores", "gpu_pct", "ram_gb",
                                       "ctx") if k in data}
        try:
            result = bots.set_bot(bot, fields)
        except ValueError as exc:
            m = bots.entry(fields.get("model") or "")
            if m is not None and not m.get("origin_ok"):
                bus.notify("models.origin", "Model refused by the origin rule",
                           "%s was not given to the %s: %s."
                           % (m["id"], bot, m["origin_why"]),
                           severity="warning", actor=actor, model=m["id"])
            raise
        before, after = result["before"], result["after"]
        if before["model"] != after["model"]:
            bus.notify("onprem.changed", "%s model changed" % bot.capitalize(),
                       "%s -> %s. Changed by %s."
                       % (before["model"], after["model"], actor),
                       severity="info", actor=actor, bot=bot,
                       model=after["model"])
            if bot == "engineer" and after["model"]:
                with _onprem_lock:
                    _onprem["model"] = after["model"]
                threading.Thread(target=_swap_model,
                                 args=(before["model"], after["model"]),
                                 daemon=True).start()
        elif fields:
            bus.notify("onprem.changed", "%s settings changed" % bot.capitalize(),
                       "%s. Changed by %s."
                       % (", ".join("%s=%s" % kv for kv in sorted(fields.items())),
                          actor),
                       severity="info", actor=actor, bot=bot)
    return bots_state()


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------

def execute(decision: dict, prompt: str, corpus_id: str):
    """Run an approved decision on whichever node it was routed to."""
    task_id = decision["task_id"]
    # A task DECIDED under a sealed posture EXECUTES under one, even if the
    # node's posture is changed while the task is in flight.
    seal = (egress_guard.sealed_thread() if decision.get("sealed")
            else contextlib.nullcontext())
    try:
        with seal:
            if decision["target"] == "onprem":
                staged = [f["path"] for f in decision.get("staged", {}).get("files", [])]
                if not staged:
                    from ai_paladin.router.classifier import rank_relevant_files
                    staged = [c["path"] for c in rank_relevant_files(prompt, corpus_id)[:3]]
                bus.notify("routing.local", "Handled on-prem",
                           decision["reason"], severity="info", task_id=task_id)
                model = (_catalog_entry(decision.get("onprem_model") or "")
                         or selected_model())
                # The rules that are in force NOW decide, not the ones that
                # held when the task was staged.
                ok, why = (bots.check("engineer", model) if model.get("id")
                           else (False, model.get("stopped", "no model")))
                if not ok:
                    bus.notify("models.origin" if "origin" in why
                               else "agent.error",
                               "On-prem bot has no model it may run",
                               "%s. Nothing was run. Choose a model under "
                               "Settings." % why, severity="critical",
                               task_id=task_id)
                    raise RuntimeError("the on-prem bot has no model it may "
                                       "run: %s" % why)
                net = (decision.get("internet") or {}).get("mode", "off")
                toggles = (decision.get("internet") or {}).get("toggles")
                # no-external-network-io is enforced at the socket for this
                # worker thread, not only by withholding the web tools.
                no_net = (egress_guard.sealed_thread(
                              "Internet access is no-external-network-io.")
                          if net == "off" else contextlib.nullcontext())
                with no_net:
                    ollama_worker.run(prompt, CFG, task_id, staged_files=staged,
                                      corpus_id=corpus_id, model=model,
                                      internet=net, toggles=toggles,
                                      options=bots.options("engineer", model),
                                      edits_root=(CORPORA.get(corpus_id) or {}).get("root")
                                      if decision.get("edits") else None)
            else:
                staged = decision.get("staged", {})
                # Order matters: ask the guard before writing the receipt. An
                # "N bytes transmitted" record for bytes that never moved is a
                # false entry in the audit log, and a false entry is worse
                # than a missing one.
                egress_guard.assert_egress_allowed("BIG-AI gateway")
                bus.notify("egress.approved",
                           "Data left on-prem for BIG-AI",
                           "%d bytes transmitted (%d file%s). Approved by human "
                           "at the egress gate. Mode: %s."
                           % (staged.get("total_bytes", 0),
                              len(staged.get("files", [])),
                              "" if len(staged.get("files", [])) == 1 else "s",
                              decision["mode"]),
                           severity="warning", task_id=task_id,
                           payload_bytes=staged.get("total_bytes", 0),
                           files=[f["path"] for f in staged.get("files", [])])
                bigai.run(prompt, CFG, task_id, staged)
    except Exception as exc:                      # demo must never hard-crash
        bus.emit("phase", task_id=task_id, phase="error", detail=str(exc))
        bus.notify("agent.error", "Task failed", str(exc),
                   severity="critical", task_id=task_id)
        bus.emit("done", task_id=task_id, source=decision["target"],
                 elapsed_s=0, error=str(exc))


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "AI-Paladin/" + __version__

    def log_message(self, fmt, *args):
        pass  # keep the demo console clean

    # -- helpers ----------------------------------------------------------
    def _send(self, code, body, ctype="application/json"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}

    def _query(self) -> dict:
        from urllib.parse import parse_qs, urlparse
        return {k: v[0] for k, v in
                parse_qs(urlparse(self.path).query).items()}

    def _path(self) -> str:
        return self.path.split("?")[0]

    def _actor(self) -> str:
        """
        Who moved the perimeter. The demo binds to loopback and has no auth, so
        this is the client address, not an identity - an audit record that
        names a real user needs an identity provider this node does not have.
        """
        return "client:%s" % (self.client_address[0]
                              if self.client_address else "unknown")

    # -- routes -----------------------------------------------------------
    def _refused(self, method: str) -> bool:
        """Host, Origin, Content-Type and token checks (api_guard). True if
        the request was refused and answered."""
        try:
            api_guard.check(method, self.headers, PORT)
        except api_guard.Refusal as r:
            if method != "GET":
                bus.notify("agent.error", "API request refused",
                           "%s %s: %s" % (method, self._path(), r.reason),
                           severity="warning")
            n = int(self.headers.get("Content-Length") or 0)
            if n:
                self.rfile.read(n)
            self._send(r.status, {"error": r.reason})
            return True
        return False

    def do_GET(self):
        if self._refused("GET"):
            return
        p = self._path()

        pages = {"/": "index.html", "/index.html": "index.html",
                 "/setup": "setup.html", "/setup.html": "setup.html"}
        if p in pages:
            try:
                with open(os.path.join(UI_DIR, pages[p]), "rb") as fh:
                    html = fh.read().decode("utf-8")
                # The page's copy of this start's API token. Another
                # origin cannot read this page, so it cannot learn the token.
                meta = ('<meta name="ai-paladin-token" content="%s">'
                        % api_guard.TOKEN)
                html = html.replace("<head>", "<head>\n" + meta, 1)
                return self._send(200, html, "text/html; charset=utf-8")
            except OSError:
                return self._send(404, {"error": "ui/demo/%s missing" % pages[p]})

        if p == "/api/config":
            health = onprem_health()
            return self._send(200, {
                "modes": CFG.policy.get("modes", []),
                "invariant": CFG.policy.get("invariant", {}),
                "nodes": CFG.nodes,
                "palette": PALETTE,
                "topics": CFG.policy.get("notifications", {}).get("topics", []),
                "corpora": [
                    {"id": c["id"], "label": c["label"], "safe": c["safe"],
                     "file_count": len(list_corpus_files(c["id"]))}
                    for c in CORPORA.values()
                ],
                "keyword_groups": [
                    {"group": g["group"], "label": g["label"],
                     "severity": g["severity"], "count": len(g.get("terms", [])),
                     "terms": g.get("terms", [])}
                    for g in CFG.groups
                ],
                "keyword_count": CFG.term_count(),
                "protected_paths": CFG.protected_paths,
                "roadmap": CFG.keywords.get("rules_engine_roadmap", {}),
                "defaults": CFG.policy.get("defaults", {}),
                "posture": posture_state(),
                "config": config_state(),
                "onprem_health": health,
                "onprem": onprem_state(),
                "seq": bus.current_seq(),
            })

        if p == "/api/events":
            q = self._query()
            return self._send(200, {"events": bus.since(int(q.get("since", 0))),
                                    "seq": bus.current_seq()})

        if p == "/api/notifications":
            return self._send(200, {"notifications": bus.notifications(),
                                    "unread": len(bus.notifications(True))})

        if p == "/api/org":
            # The roster names defaults; ai_paladin/nodes/bots.py decides
            # what each bot really runs on, and the chart shows that.
            return self._send(200, ORG.status())

        if p == "/api/setup":
            return self._send(200, setup_flow.state())
        if p == "/api/hardware":
            return self._send(200, hardware_state())

        if p == "/api/bots":
            return self._send(200, bots_state())

        if p == "/api/metrics":
            snap = metrics.snapshot(CFG.policy.get("pricing", {}))
            snap["files"] = metrics.files()
            snap["log_dir"] = LOG_DIR
            snap["kv"] = kvstats.state()
            return self._send(200, snap)

        if p == "/api/posture":
            return self._send(200, posture_state())

        if p == "/api/vulns":
            return self._send(200, vulns.state())

        if p == "/api/vulns/record":
            try:
                return self._send(200, advice.record_view(
                    self._query().get("key", "")))
            except ValueError as exc:
                return self._send(404, {"error": str(exc)})

        if p == "/api/packages":
            try:
                limit = int(self._query().get("limit", 200))
            except ValueError:
                limit = 200
            return self._send(200, packages_state(limit))

        if p == "/api/onprem":
            return self._send(200, onprem_state())

        if p == "/api/health":
            return self._send(200, onprem_health())

        if p == "/api/corpus":
            q = self._query()
            cid = q.get("corpus", "alpha-ip")
            return self._send(200, {"files": list_corpus_files(cid)})

        return self._send(404, {"error": "not found"})

    def _vulns_check(self):
        """The hook's question: what is known about these versions? Checked
        like any POST, but against the single-purpose token the router
        wrote for the hook (vulns.write_hook_endpoint), or the dashboard's.
        Answers only; it changes nothing and blocks nothing."""
        refusal = None
        for token in (_hook_token["value"], api_guard.TOKEN):
            if not token:
                continue
            try:
                api_guard.check("POST", self.headers, PORT, token=token)
                refusal = None
                break
            except api_guard.Refusal as r:
                refusal = r
        data = self._body()
        if refusal is not None:
            return self._send(refusal.status, {"error": refusal.reason})
        pkgs = data.get("packages")
        if not isinstance(pkgs, list) or not all(isinstance(x, dict)
                                                 for x in pkgs):
            return self._send(400, {"error": "packages must be a list"})
        return self._send(200, {"answers": vulns.check(
            pkgs, actor=str(data.get("actor") or "hook")[:60],
            outcome=str(data.get("outcome") or "")),
            "blocks_installs": False})

    def do_POST(self):
        if self._path() == "/api/vulns/check":
            return self._vulns_check()
        if self._refused("POST"):
            return
        p = self._path()
        data = self._body()

        # --- the vulnerability scan --------------------------------------
        if p == "/api/vulns/scan":
            threading.Thread(target=vulns.scan, args=("manual", self._actor()),
                             daemon=True).start()
            return self._send(200, dict(vulns.state(), scanning=True))
        if p == "/api/vulns/settings":
            try:
                vulns.set_settings(data, self._actor())
                return self._send(200, vulns.state())
            except api_guard.ConfirmationRequired as exc:
                return self._send(409, {"error": str(exc),
                                        "confirm_challenge": exc.challenge,
                                        "confirm_ttl_s": api_guard.CONFIRM_TTL_S})
            except PermissionError as exc:
                return self._send(409, {"error": str(exc),
                                        "vulns": vulns.state()})
            except ValueError as exc:
                return self._send(400, {"error": str(exc)})
        if p in ("/api/vulns/explain", "/api/vulns/harden"):
            key = str(data.get("key") or "")
            try:
                if p.endswith("/harden"):
                    return self._send(200, harden(key, self._actor()))
                return self._send(200, {
                    "task_id": advise(advice.explain_prompt(key)),
                    "label": advice.MODEL_LABEL})
            except ValueError as exc:
                return self._send(400, {"error": str(exc)})
        if p == "/api/vulns/accept":
            try:
                key = str(data.get("key") or "")
                if data.get("undo"):
                    return self._send(200, vulns.unaccept(key, self._actor()))
                return self._send(200, vulns.accept(
                    key, str(data.get("status") or "accepted"),
                    str(data.get("reason") or ""), self._actor()))
            except ValueError as exc:
                return self._send(400, {"error": str(exc)})

        # --- posture change. Arms or disarms the egress guard. -----------
        if p == "/api/posture":
            want = data.get("mode")
            want = postures.resolve(want, CFG.modes)
            pinned = locked_mode()
            if pinned and want != pinned:
                bus.notify("posture.released" if want else "agent.error",
                           "Posture change refused",
                           "This node is pinned to '%s' by defaults.lock_mode "
                           "in router/policy.yaml. A request to switch to %r "
                           "was refused at the API." % (pinned, want),
                           severity="critical")
                return self._send(409, {"error": "posture is pinned",
                                        "lock_mode": pinned,
                                        "posture": posture_state()})
            try:
                return self._send(200, set_posture(want, actor=self._actor()))
            except ValueError as exc:
                return self._send(400, {"error": str(exc)})
            except egress_guard.EgressBlocked as exc:
                # Fail closed: an unverified guard means no sealed posture.
                return self._send(503, {"error": str(exc),
                                        "posture": posture_state()})

        # --- on-prem model + internet access ----------------------------
        if p == "/api/onprem":
            try:
                return self._send(200, set_onprem(data, self._actor()))
            except api_guard.ConfirmationRequired as exc:
                # The client shows its own confirmation to the person, then
                # repeats the same request with this challenge as `confirm`.
                return self._send(409, {"error": str(exc),
                                        "confirm_challenge": exc.challenge,
                                        "confirm_ttl_s": api_guard.CONFIRM_TTL_S,
                                        "onprem": onprem_state()})
            except PermissionError as exc:
                return self._send(409, {"error": str(exc),
                                        "onprem": onprem_state()})
            except ValueError as exc:
                return self._send(400, {"error": str(exc),
                                        "onprem": onprem_state()})

        # --- bots: models, sliders, GPU, K/V cache, origin rule ----------
        if p == "/api/bots":
            try:
                return self._send(200, set_bots(data, self._actor()))
            except api_guard.ConfirmationRequired as exc:
                return self._send(409, {"error": str(exc),
                                        "confirm_challenge": exc.challenge,
                                        "confirm_ttl_s": api_guard.CONFIRM_TTL_S,
                                        "bots": bots_state()})
            except PermissionError as exc:
                return self._send(409, {"error": str(exc),
                                        "bots": bots_state()})
            except ValueError as exc:
                return self._send(400, {"error": str(exc),
                                        "bots": bots_state()})

        # --- model download: one model, confirmed, never when sealed -----
        if p == "/api/models/pull":
            try:
                pull = downloads.request(data, self._actor())
                return self._send(200, {"pull": pull, "bots": bots_state()})
            except api_guard.ConfirmationRequired as exc:
                return self._send(409, {"error": str(exc),
                                        "confirm_challenge": exc.challenge,
                                        "confirm_ttl_s": api_guard.CONFIRM_TTL_S})
            except PermissionError as exc:
                return self._send(409, {"error": str(exc),
                                        "posture": posture_state()})
            except ValueError as exc:
                return self._send(400, {"error": str(exc)})

        # --- the setup window: Ollama for this user, confirmed, no sudo --
        if p == "/api/setup/ollama":
            try:
                job = setup_flow.install(data, self._actor())
                return self._send(200, {"job": job})
            except api_guard.ConfirmationRequired as exc:
                return self._send(409, {"error": str(exc),
                                        "confirm_challenge": exc.challenge,
                                        "confirm_ttl_s": api_guard.CONFIRM_TTL_S})
            except PermissionError as exc:
                return self._send(409, {"error": str(exc)})
            except ValueError as exc:
                return self._send(400, {"error": str(exc)})
        if p == "/api/setup/ollama/start":
            try:
                return self._send(200, setup_flow.start_ollama(self._actor()))
            except ValueError as exc:
                return self._send(400, {"error": str(exc)})

        # --- the editor's project folder, read through the usual gates ---
        if p == "/api/workspace":
            try:
                spec = register_workspace(data.get("root"))
            except ValueError as exc:
                bus.notify("workspace.changed", "Project folder refused",
                           "%s. Asked by %s." % (exc, self._actor()),
                           severity="warning")
                return self._send(400, {"error": str(exc)})
            count = len(list_corpus_files(spec["id"]))
            bus.notify("workspace.changed", "Project folder registered",
                       "%s (%d readable files%s). Its files are read through "
                       "the keyword gate, the protected paths and credential "
                       "withholding, like any corpus. Registered by %s."
                       % (spec["root"], count,
                          ", capped" if count >= spec["max_files"] else "",
                          self._actor()),
                       severity="info", root=spec["root"])
            return self._send(200, {"corpus": {
                "id": spec["id"], "label": spec["label"], "root": spec["root"],
                "safe": spec["safe"], "file_count": count}})

        if p == "/api/edits/result":
            try:
                return self._send(200, edits.record_result(
                    str(data.get("id") or ""), str(data.get("outcome") or ""),
                    str(data.get("detail") or "")[:300], self._actor()))
            except ValueError as exc:
                return self._send(400, {"error": str(exc)})

        if p in ("/api/models/custom", "/api/models/custom/remove"):
            try:
                if p.endswith("/remove"):
                    tag = str(data.get("model") or "")
                    if not bots.remove_custom(tag):
                        raise ValueError("%r is not one of your added models"
                                         % tag)
                    what = "removed"
                else:
                    tag = bots.add_custom(data)["id"]
                    what = "added"
            except ValueError as exc:
                return self._send(400, {"error": str(exc)})
            bus.notify("onprem.changed", "Custom model %s" % what,
                       "%s %s in %s by %s. Its origin and licence are as "
                       "declared there; the licence and origin rules apply."
                       % (tag, what, bots.custom_path(), self._actor()),
                       severity="info", model=tag)
            return self._send(200, bots_state())

        # --- dry run. No model touched, no socket opened. ----------------
        if p == "/api/classify":
            prompt = (data.get("prompt") or "").strip()
            if not prompt:
                return self._send(400, {"error": "empty prompt"})

            # The mode bar is a UI affordance; the pin is enforced here, where
            # a hand-rolled curl lands too.
            pinned = locked_mode()
            requested = postures.resolve(data.get("mode", "slow"), CFG.modes)
            if pinned and requested != pinned:
                return self._send(409, {"error": "posture is pinned to '%s'"
                                                 % pinned, "lock_mode": pinned})
            if requested != posture_state()["mode"]:
                set_posture(requested, actor=self._actor())

            decision = dispatch.decide(
                prompt, requested, CFG,
                corpus_id=data.get("corpus", "alpha-ip"),
                user_requested_escalation=bool(data.get("escalate")))
            d = decision.to_dict()

            # Snapshot the on-prem model and internet access the task will run
            # with, after precedence, so the receipt says what actually applied.
            if d["target"] == "onprem":
                # Edit proposals only ever come from the on-prem model, and
                # only when the client asked for them on this task.
                d["edits"] = bool(data.get("edits"))
                d["onprem_model"] = selected_model()["id"]
                d["internet"] = effective_internet(
                    protected=bool(d["classification"]["matched"]),
                    sealed=bool(d.get("sealed")))

            # Tier-1 triage: a 0.6B model labels the task so per-type policy
            # can apply without waking the 24B. ~370ms, against a 60s task.
            clerk = ORG.get("clerk")
            if clerk:
                d["triage"] = clerk.classify(prompt, d["task_id"])

            with _pending_lock:
                _pending[d["task_id"]] = {"decision": d, "prompt": prompt,
                                          "corpus": data.get("corpus", "alpha-ip")}

            metrics.record_decision(d)

            if d.get("sealed") and not d["classification"]["matched"]:
                bus.notify("posture.sealed", "Handled on-prem - posture sealed",
                           d["reason"], severity="info", task_id=d["task_id"])
            elif d["locked"]:
                bus.notify("routing.local", "Protected IP - pinned on-prem",
                           d["reason"], severity="info", task_id=d["task_id"],
                           terms=sorted({m["term"] for m in
                                         d["classification"]["matches"]}))
            elif d["requires_confirmation"]:
                bus.notify("egress.pending",
                           "Awaiting your decision: this will leave on-prem",
                           "%d bytes staged for BIG-AI in mode '%s'. Nothing "
                           "has been sent."
                           % (d.get("staged", {}).get("total_bytes", 0), d["mode"]),
                           severity="warning", task_id=d["task_id"])
            return self._send(200, d)

        # --- commit -------------------------------------------------------
        if p == "/api/run":
            task_id = data.get("task_id")
            with _pending_lock:
                entry = _pending.get(task_id)
            if not entry:
                return self._send(404, {"error": "unknown or expired task_id"})
            if entry["decision"]["target"] == "bigai":
                # The posture can change between staging a payload and
                # approving it. The perimeter that is up NOW decides.
                if egress_guard.is_armed():
                    with _pending_lock:
                        _pending.pop(task_id, None)
                    bus.notify("egress.blocked",
                               "Approved egress refused - perimeter is sealed",
                               "This task was staged for BIG-AI under a "
                               "permissive posture and approved by a human, "
                               "but the node has been sealed since. %d bytes "
                               "were NOT transmitted."
                               % entry["decision"].get("staged", {})
                                    .get("total_bytes", 0),
                               severity="critical", task_id=task_id)
                    metrics.record_block()
                    return self._send(409, {
                        "error": "%s posture is armed; BIG-AI refused"
                                 % (posture_state()["mode"] or "off-grid"),
                        "task_id": task_id, "posture": posture_state()})
                metrics.record_egress(entry["decision"].get("staged", {}),
                                      approved=True, task_id=task_id)
            threading.Thread(
                target=execute,
                args=(entry["decision"], entry["prompt"], entry["corpus"]),
                daemon=True).start()
            return self._send(200, {"started": True, "task_id": task_id})

        if p == "/api/deny":
            task_id = data.get("task_id")
            with _pending_lock:
                entry = _pending.pop(task_id, None)
            if entry:
                metrics.record_egress(entry["decision"].get("staged", {}),
                                      approved=False, task_id=task_id)
                bus.notify("egress.denied", "Egress denied by human",
                           "Nothing was transmitted. The task was cancelled at "
                           "the gate.", severity="info", task_id=task_id)
            return self._send(200, {"denied": True})

        if p == "/api/notifications/read":
            bus.mark_all_read()
            return self._send(200, {"ok": True})

        if p == "/api/reload":
            try:
                CFG.reload()
            except (config_layers.OverlayError, yaml.YAMLError, OSError) as exc:
                bus.notify("agent.error", "Rules NOT reloaded",
                           "%s. The previous rules are still in force." % exc,
                           severity="critical")
                return self._send(400, {"ok": False, "error": str(exc)})
            # A changed allowlist reaches the guard now, not at next boot.
            cur = posture_state()["mode"]
            if cur in CFG.modes:
                try:
                    _apply_guard(cur, CFG.modes[cur], self._actor(), cur)
                except egress_guard.EgressBlocked as exc:
                    bus.notify("agent.error", "Posture not re-applied",
                               str(exc), severity="critical")
            report_postures(CFG.report.get("postures", {}))
            bus.notify("routing.local", "Rules reloaded",
                       "keywords.yaml and policy.yaml re-read from disk. "
                       "%d protected terms active." % CFG.term_count(),
                       severity="info")
            return self._send(200, {"ok": True, "terms": CFG.term_count()})

        return self._send(404, {"error": "not found"})


def prewarm():
    """Keep the selected model resident. A cold load is 30s+ of dead air."""
    node = CFG.nodes.get("onprem", {})
    while True:
        eff = bots.effective("engineer")
        if not eff["model"]:
            time.sleep(30)              # stopped: nothing to keep warm
            continue
        body = json.dumps({"model": eff["model"], "prompt": "hi",
                           "stream": False,
                           "keep_alive": node.get("keep_alive", "60m"),
                           "options": dict(eff["options"], num_predict=1)}).encode()
        try:
            req = urllib.request.Request(
                node.get("endpoint", "http://localhost:11434") + "/api/generate",
                data=body, headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=180).read()
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(600)


def boot_guard() -> dict:
    """
    Install the egress guard and prove it works before anything relies on it.

    The self-test deliberately attempts a real outbound connection to
    192.0.2.1 (RFC 5737 TEST-NET-1 - unroutable, so no packet reaches anyone
    even in the failure case) and requires that it be refused. It also
    requires that loopback still be permitted, because a guard that blocks
    everything would pass the first check while taking the on-prem model
    offline with it.

    If the test fails the guard is left unverified and arm() refuses, so the
    off-grid and sovereign become unavailable rather than unenforced. Claiming a
    perimeter you have not demonstrated is the failure mode this whole
    product exists to argue against.
    """
    egress_guard.install()
    return egress_guard.self_test()


def report_postures(report: dict) -> list:
    """
    Audit what ai_paladin/router/postures.py did to policy.yaml: a pre-v0.5.0
    'sovereign' read as 'off-grid', and what policy.local.yaml narrowed.
    Returns the lines for the boot banner.
    """
    lines = []
    migrated = report.get("migrated") or []
    if migrated:
        src = CFG.report.get("policy", {}).get("path", "policy.yaml")
        body = ("%s predates v0.5.0 (no posture_schema: 2), when 'sovereign' "
                "meant what 'off-grid' means now. It is read the old way so "
                "the upgrade does not loosen it: %s. The file was not "
                "changed. To choose the new sovereign (BIG-AI blocked, web "
                "by allowlist), update the file and add posture_schema: 2."
                % (src, "; ".join(migrated)))
        bus.notify("posture.migrated", "Pre-v0.5.0 sovereign read as off-grid",
                   body, severity="warning", file=src, changes=migrated)
        lines += ["MIGRATED  %s" % m for m in migrated]
    if report.get("local"):
        changes = report.get("local_changes") or []
        bus.notify("routing.local", "Local policy override applied",
                   "%s narrows policy.yaml: %s." %
                   (report["local"], "; ".join(changes) or "no changes"),
                   severity="info", file=report["local"], changes=changes)
        lines.append("local     %s (narrow only): %s"
                     % (report["local"], "; ".join(changes) or "no changes"))
    pinned = locked_mode()
    if pinned == "sovereign":
        allow, _ = sovereign_allowlist()
        bus.notify("posture.sealed", "Node pinned to sovereign",
                   "defaults.lock_mode is 'sovereign' in a posture_schema 2 "
                   "policy: an explicit choice. BIG-AI is blocked; the on-prem "
                   "model's internet access applies %s."
                   % ("to %s only" % ", ".join(allow) if allow else
                      "to no host (allow_domains is empty)"),
                   severity="warning", posture="sovereign")
    return lines


def config_state() -> dict:
    """Which files are in force, from where, and what the user weakened."""
    kw = CFG.report["keywords"]
    files = list(kw["sources"]) + [CFG.report["policy"]]
    for name in config_layers.REPLACED_WHOLE:
        if name == "policy.yaml":
            continue                # already listed, from CFG.report
        path, source = config_layers.resolve(name)
        try:
            files.append({"file": name, "path": path, "source": source,
                          "sha256": config_layers.sha256_short(path)})
        except OSError:
            files.append({"file": name, "path": path, "source": "missing",
                          "sha256": ""})
    accounts = user_config("web_accounts.yaml")
    exposed = (os.path.isfile(accounts)
               and os.stat(accounts).st_mode & 0o077 != 0)
    return {"config_dir": CONFIG_DIR, "log_dir": LOG_DIR, "files": files,
            "weakened": kw["weakened"], "strengthened": kw["strengthened"],
            "notes": kw["notes"], "web_accounts_exposed": bool(exposed)}


def ensure_ollama() -> str:
    """
    Make sure something is answering as Ollama, without sudo. Returns a line
    for the boot banner. Never installs anything: that is `ai-paladin setup`,
    which asks first.
    """
    if ollama_service.answering():
        return ""
    oll = bots.hardware()["ollama"]
    binary = ollama_service.startable(oll)
    if binary:
        ok = ollama_service.start(binary, bots.settings()["kv_cache"])
        bots.forget("installed", "hw")
        return ("started %s serve for this session (stopped again on exit)"
                % binary if ok else
                "could not start %s serve - see %s"
                % (binary, os.path.join(LOG_DIR, "ollama.log")))
    if oll["mode"] == "system-service":
        return ("installed as a system service, not running. An administrator "
                "starts it:  sudo systemctl start ollama")
    return "NOT INSTALLED. Run:  ai-paladin setup"


def open_setup_window(mode: str = None, opener=None) -> str:
    """
    Open the setup window, once the server is bound. AI_PALADIN_WINDOW is
    set by the command line: 'setup' (ai-paladin setup) always opens it,
    'auto' (plain ai-paladin, the default) opens it only when something is
    missing, 'off' (--no-window) never does. Returns a line for the console.
    """
    mode = mode or os.environ.get("AI_PALADIN_WINDOW", "auto")
    if mode == "off":
        return ""
    missing = setup_flow.needs() if mode == "auto" else []
    if mode == "auto" and not missing:
        return ""
    url = window.setup_url(PORT)
    how = (opener or window.open_window)(url)
    if missing:
        print("  setup     %s" % "; ".join(missing))
    if how:
        line = "opened the setup window (%s): %s" % (
            "app window" if how == "app" else "a tab in your default browser",
            url)
    else:
        line = "no window could be opened here - open %s yourself" % url
    print("  setup     %s\n" % line)
    return line


def main():
    ollama_note = ensure_ollama()
    _boot_onprem()
    health = onprem_health()
    guard = boot_guard()
    pinned = locked_mode()

    print("\n  AI-Paladin router demo")
    print("  " + "-" * 52)
    sel = selected_model()
    net = effective_internet()
    if sel["id"]:
        print("  on-prem   %s (%s)" % (sel.get("name", sel["id"]), sel["id"]))
    else:
        print("  on-prem   STOPPED - %s" % sel.get("stopped", "no model"))
    print("            %s" % ("ONLINE" if health["online"] else "OFFLINE"))
    if ollama_note:
        print("  ollama    %s" % ollama_note)
    for bot in ("sentry", "clerk"):
        eff = bots.effective(bot)
        print("  %-9s %s%s" % (bot, eff["model"] if eff["model"]
                               else "STOPPED - %s" % eff["stopped"],
                               "" if health["online"] or not eff["model"]
                               else "  (not checked - Ollama is not answering)"))
    rule = bots.origin_rule()
    print("  models    %s" % origin.describe(rule))
    if rule["weakened"]:
        print("            WEAKENED  the model-origin rule is switched off "
              "(dashboard setting in local_models.yaml)")
    print("  internet  %s%s" % (net["mode"],
                                "  (%s)" % net["why"] if net["why"] else ""))
    print("  BIG-AI    SIMULATED (no ANTHROPIC_API_KEY on this node)")
    print("  rules     %d protected terms, %d protected paths"
          % (CFG.term_count(), len(CFG.protected_paths)))
    conf = config_state()
    for f in conf["files"]:
        print("            %-21s %-12s %s  %s"
              % (f["file"], f["source"], f["sha256"], f["path"]))
    for w in conf["weakened"]:
        print("            WEAKENED  %s (user overlay)" % w)
    if conf["strengthened"]:
        print("            %d additions from the user overlay"
              % len(conf["strengthened"]))
    for n in conf["notes"]:
        print("            note      %s" % n)
    if conf["web_accounts_exposed"]:
        print("            WARNING   web_accounts.yaml is readable by other "
              "users - chmod 600 it")
    print("  config    %s" % conf["config_dir"])
    print("  logs      %s" % conf["log_dir"])
    print("  guard     egress self-test %s  (probe %s)"
          % ("PASSED" if guard["passed"] else "FAILED", guard["probe"]))
    for c in guard["checks"]:
        print("            [%s] %-18s %s"
              % ("ok" if c["passed"] else "XX", c["check"], c["detail"]))
    if not guard["passed"]:
        print("            off-grid and sovereign UNAVAILABLE - guard "
              "unverified")
    print("  posture   %s" % ("PINNED to '%s' by defaults.lock_mode" % pinned
                              if pinned else "selectable, every change audited"))
    print("            order: %s" % " > ".join(
        m for m in postures.ORDER if m in CFG.modes))
    for line in report_postures(CFG.report.get("postures", {})):
        print("            %s" % line)
    for n, line in enumerate(vulns.report_lines()):
        print("  %-9s %s" % ("CVE scan" if n == 0 else "", line))
    print("  " + "-" * 52)
    print("  http://localhost:%d\n" % PORT)

    if conf["weakened"]:
        bus.notify("rules.weakened", "Protection removed by user config",
                   "The keywords overlay removes shipped protection: %s."
                   % "; ".join(conf["weakened"]), severity="warning",
                   files=conf["files"])

    if rule["weakened"]:
        bus.notify("rules.weakened", "Model-origin rule is switched off",
                   "policy.yaml restricts models to %s, and this machine's "
                   "local_models.yaml switches that off. Any vendor's model "
                   "can be selected." % ", ".join(rule["allow"]),
                   severity="warning")
    for bot in bots.BOTS:
        eff = bots.effective(bot)
        if eff["stopped"]:
            bus.notify("models.origin" if "origin" in eff["stopped"]
                       else "agent.error",
                       "%s is stopped" % bot.capitalize(),
                       "%s. %s" % (eff["stopped"],
                                   "The keyword gate runs without it."
                                   if bot != "engineer"
                                   else "Choose a model under Settings."),
                       severity="warning", bot=bot)

    threading.Thread(target=prewarm, daemon=True).start()
    bus.notify("routing.local", "AI-Paladin router online",
               "Invariant active: protected-IP keyword match pins execution to "
               "on-prem in every mode.", severity="info")

    # Bind before sealing: server_bind() resolves its own listen address, and
    # the guard has no way to tell that lookup apart from an outbound one.
    httpd = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    open_setup_window()

    # Apply the starting posture. An operator pin wins over the default, and
    # sealing at boot means the perimeter is up before the first prompt.
    start_mode = pinned or CFG.policy.get("defaults", {}).get("mode", "slow")
    try:
        set_posture(start_mode, actor="boot")
    except (ValueError, egress_guard.EgressBlocked) as exc:
        print("  could not enter posture %r: %s" % (start_mode, exc))

    # The vulnerability scan starts after the posture is in force, so that
    # what it may send is decided by the perimeter that is actually up.
    import atexit
    _hook_token["value"] = vulns.write_hook_endpoint(PORT)
    atexit.register(vulns.remove_hook_endpoint)
    vulns.report_boot()
    threading.Thread(target=vulns_watch, daemon=True).start()

    httpd.serve_forever()


if __name__ == "__main__":
    main()
