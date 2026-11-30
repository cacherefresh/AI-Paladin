"""
The vulnerability scan: what a public database knows about the package
versions on this machine.

WHAT IT IS, AND IS NOT

  - It reports what OSV.dev has on record for the package versions it is
    given. No match means "no known vulnerability on record", not "safe".
    It does not find flaws in your own code, and it reports a package's
    version, not whether the vulnerable part is used.
  - v0.5.0 BLOCKS NOTHING. An install of a known-vulnerable version is
    logged with its score and raises a warning; it still happens. The
    install guard is planned for v0.6.0 (docs/ROADMAP.md, section 10).
  - It is not a live feed: it runs when the router starts, when the package
    list has changed, and when a person presses Scan now; by itself never
    more than once an hour.

WHAT IT SENDS, AND WHEN IT SENDS NOTHING

A query sends package names, versions and the ecosystem to OSV.dev
(ai_paladin/server/osv.py). That is egress. One function decides whether
any query may be made, osv_query_allowed(), and every caller asks it first:

    off-grid                                   never
    sovereign, api.osv.dev not on allow_domains  never
    sovereign, api.osv.dev on allow_domains      yes
    slow, fast, superfast                        yes

When it says no, no request is built; the last stored results are served,
marked as not refreshed, with the reason. A package whose name matches a
protected keyword is never sent, in any posture. A scope that is switched
off is not read and nothing about it is sent.

LIMIT of that promise: it covers what this router sends. An AI agent's own
`pip install` reaches the internet from outside this process; under
off-grid and sovereign that is the host firewall's job (ROADMAP section 5).

SETTINGS. `vulnerability_scan` in router/policy.yaml gives the defaults
(enabled, a switch per scope, lock). A dashboard change is saved for this
machine in vulnerability_scan.yaml in the settings folder and audited.
Switching the scan or a scope off loses information; it does not let data
out, so it needs no confirmation. `lock: true` removes the dashboard
controls.

FILES, in the log folder: vulns.json (the last answers, the records, what a
person accepted) beside packages.jsonl.
"""

import json
import os
import threading
import time
from datetime import datetime, timezone

import yaml

from ai_paladin import paths
from ai_paladin.bus import metrics, packages
from ai_paladin.bus import notifications as bus
from ai_paladin.router import postures, rules
from ai_paladin.security import egress_guard, manifests
from ai_paladin.server import api_guard, cvss, osv, syspkgs

STORE = paths.log_file("vulns.json")
SETTINGS_FILE = "vulnerability_scan.yaml"
HOOK_ENDPOINT = paths.log_file("hook-endpoint.json")

SCOPES = ("package_log", "project", "own_environment")
SCOPE_LABELS = {"package_log": "packages in the package log",
                "project": "manifests and lockfiles in the project folder",
                "own_environment": "AI-Paladin's own Python environment and "
                                   "the installed Ollama"}
SYSTEM_KEYS = ("log", "scan", "fixable_only")
SYSTEM_AUTO_INTERVAL_S = 24 * 3600   # the system scan: once a day by itself
SYSTEM_MAX_RECORDS = 300          # read during the scan; the rest follow
# Records the scan did not get to are read afterwards, in the background,
# until none are left (fill_records). A machine can match thousands.
BACKGROUND_FILL = True
FILL_BATCH = 200
FILL_WORKERS = 3
READ_RETRY_WAIT_S = 1.0
RETRY_UNREADABLE_S = 15 * 60       # a failed read is usually passing
SYSTEM_FINDINGS_SHOWN = 200
# Installers that mean "the system's package manager put this here".
SYSTEM_INSTALLERS = ("debian", "dpkg", "apt", "rpm", "dnf", "apk", "pacman")
AUTO_INTERVAL_S = 3600            # by itself, never more than once an hour
MANUAL_INTERVAL_S = 10
RECHECK_S = 24 * 3600             # ask again about a version after a day
RECORD_REFRESH_S = 7 * 24 * 3600
MAX_RECORDS_PER_SCAN = 400
CHECK_TIMEOUT_S = 4.0             # the hook is waiting

PROJECT_MAX_DEPTH = 5
PROJECT_MAX_FILES = 300
PROJECT_SKIP = {"node_modules", ".git", ".hg", ".svn", ".venv", "venv", "env",
                "target", "dist", "build", "__pycache__", ".tox", "vendor",
                "site-packages", ".mypy_cache", ".pytest_cache", ".cache"}

OLLAMA_MODULE = "github.com/ollama/ollama"       # as the database names it

_lock = threading.RLock()
_scan_lock = threading.Lock()
_fill_lock = threading.Lock()
_state = {"scanning": False, "last_error": "", "reading": None,
          "own_skipped": 0, "quick_pending": False, "last_alert": None}
_view = {"sig": None, "store": None, "found": {}}


# ---------------------------------------------------------------------------
# What the router tells this module about itself. app.py replaces these;
# the defaults read the files, so the module also works on its own.
# ---------------------------------------------------------------------------

def _policy() -> dict:
    from ai_paladin.nodes import bots
    return bots.policy()


def _start_posture() -> str:
    d = (_policy().get("defaults") or {})
    return d.get("lock_mode") or d.get("mode") or "slow"


def _workspace_root():
    from ai_paladin.router import classifier
    return (classifier.CORPORA.get(classifier.WORKSPACE_ID) or {}).get("root")


def _keyword_groups() -> list:
    from ai_paladin import config_layers
    return config_layers.load_keywords()[0].get("protected_terms", [])


def _ollama_version():
    from ai_paladin.nodes import bots
    try:
        return (bots._get_json("/api/version") or {}).get("version")
    except Exception:
        return None


def _system():
    dist = syspkgs.distribution()
    return dist, (syspkgs.installed(dist) if dist["supported"] else [])


SYSTEM = _system                  # () -> (distribution, installed packages)
POLICY = _policy                  # () -> the policy in force
POSTURE = _start_posture          # () -> the posture id in force now
PROJECT_ROOT = _workspace_root    # () -> the registered project folder
KEYWORD_GROUPS = _keyword_groups  # () -> protected_terms groups
OLLAMA_VERSION = _ollama_version  # () -> the running Ollama's version
CLIENT = osv.Client               # () -> an osv.Client


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

def settings_path() -> str:
    return paths.user_config(SETTINGS_FILE)


def _override() -> dict:
    try:
        with open(settings_path(), "r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
    except (OSError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}


def settings(policy: dict = None, override: dict = None) -> dict:
    """
    The scan settings in force: policy.yaml's `vulnerability_scan`, then
    this machine's saved choices unless the policy locks them. A policy
    with no such section means the defaults (on, every scope on).
    """
    section = (POLICY() if policy is None else policy).get("vulnerability_scan")
    section = section if isinstance(section, dict) else {}
    lock = bool(section.get("lock"))
    base_scopes = section.get("scopes") if isinstance(section.get("scopes"),
                                                      dict) else {}
    out = {"enabled": section.get("enabled", True) is not False,
           "source": "osv", "lock": lock,
           "scopes": {s: base_scopes.get(s, True) is not False
                      for s in SCOPES},
           "from": "policy.yaml"}
    out["policy"] = {"enabled": out["enabled"], "scopes": dict(out["scopes"])}
    ov = _override() if override is None else override
    if not lock and isinstance(ov, dict):
        if isinstance(ov.get("enabled"), bool) and ov["enabled"] != out["enabled"]:
            out["enabled"], out["from"] = ov["enabled"], "dashboard"
        for s, v in (ov.get("scopes") or {}).items() if isinstance(
                ov.get("scopes"), dict) else ():
            if s in SCOPES and isinstance(v, bool) and v != out["scopes"][s]:
                out["scopes"][s], out["from"] = v, "dashboard"
    out["scopes_off"] = [s for s in SCOPES if not out["scopes"][s]]
    # System packages: their own switches (docs/ROADMAP.md, section 10).
    sp = section.get("system_packages")
    sp = sp if isinstance(sp, dict) else {}
    sys_lock = lock or bool(sp.get("lock"))
    system = {k: sp.get(k, True) is not False for k in SYSTEM_KEYS}
    system_policy = dict(system)
    ovs = ov.get("system_packages") if isinstance(ov, dict) else None
    if not sys_lock and isinstance(ovs, dict):
        for k in SYSTEM_KEYS:
            if isinstance(ovs.get(k), bool):
                system[k] = ovs[k]
    system["lock"] = sys_lock
    system["policy"] = system_policy
    # Off on this machine while policy.yaml has it on: less is scanned.
    system["weakened"] = system_policy["scan"] and not system["scan"]
    out["system"] = system
    return out


def set_settings(changes: dict, actor: str) -> dict:
    """
    A dashboard change: {"enabled": bool} and/or {"scopes": {name: bool}}.
    Saved for this machine and audited. Raises PermissionError when the
    policy locks the settings, ValueError on anything it does not know.
    """
    before = settings()
    if before["lock"]:
        bus.notify("vulns", "Vulnerability scan change refused",
                   "The settings are locked by vulnerability_scan.lock in "
                   "router/policy.yaml. Asked by %s." % actor,
                   severity="warning", actor=actor)
        raise PermissionError("the vulnerability scan settings are locked by "
                              "vulnerability_scan.lock in router/policy.yaml")
    ov = _override()
    said = []
    if "enabled" in changes:
        if not isinstance(changes["enabled"], bool):
            raise ValueError("enabled must be true or false")
        ov["enabled"] = changes["enabled"]
        said.append("scan %s" % ("on" if changes["enabled"] else "off"))
    scopes = changes.get("scopes")
    if scopes is not None:
        if not isinstance(scopes, dict):
            raise ValueError("scopes must be an object of name -> true/false")
        saved = ov.get("scopes") if isinstance(ov.get("scopes"), dict) else {}
        for name, on in scopes.items():
            if name not in SCOPES:
                raise ValueError("unknown scope %r (known: %s)"
                                 % (name, ", ".join(SCOPES)))
            if not isinstance(on, bool):
                raise ValueError("scope %s must be true or false" % name)
            saved[name] = on
            said.append("scope %s %s" % (name, "on" if on else "off"))
        ov["scopes"] = saved
    sysch = changes.get("system_packages")
    if sysch is not None:
        if not isinstance(sysch, dict):
            raise ValueError("system_packages must be an object")
        if before["system"]["lock"]:
            raise PermissionError("the system package settings are locked "
                                  "in router/policy.yaml")
        saved = ov.get("system_packages") if isinstance(
            ov.get("system_packages"), dict) else {}
        for name, on in sysch.items():
            if name not in SYSTEM_KEYS:
                raise ValueError("unknown system package setting %r (known: "
                                 "%s)" % (name, ", ".join(SYSTEM_KEYS)))
            if not isinstance(on, bool):
                raise ValueError("%s must be true or false" % name)
            saved[name] = on
            said.append("system packages %s %s" % (name, "on" if on else "off"))
        if sysch.get("scan") is False and before["system"]["scan"]:
            # Fewer findings will be seen: a weakening. It takes a
            # single-use confirmation the server issued for this change.
            change = json.dumps({"system_packages": sysch}, sort_keys=True)
            if not api_guard.CONFIRMATIONS.consume(changes.get("confirm"),
                                                   change):
                raise api_guard.ConfirmationRequired(
                    "switching off the system package scan means known "
                    "vulnerabilities in installed system packages are no "
                    "longer looked up", api_guard.CONFIRMATIONS.issue(change))
        ov["system_packages"] = saved
    if not said:
        raise ValueError("nothing to change")
    path = settings_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write("# This machine's vulnerability scan settings, written by "
                 "the AI-Paladin dashboard.\n# policy.yaml's "
                 "vulnerability_scan gives the defaults; lock: true there "
                 "overrides this file.\n")
        yaml.safe_dump({k: ov[k] for k in ("enabled", "scopes",
                                           "system_packages") if k in ov},
                       fh, sort_keys=False)
    os.replace(tmp, path)
    after = settings()
    turned_off = (before["enabled"] and not after["enabled"]) or \
        set(after["scopes_off"]) - set(before["scopes_off"]) or \
        (before["system"]["scan"] and not after["system"]["scan"])
    bus.notify("vulns", "Vulnerability scan settings changed",
               "%s. Changed by %s.%s" % (
                   "; ".join(said), actor,
                   " Switching it off means known vulnerabilities there are "
                   "no longer looked up; nothing is sent about it."
                   if turned_off else ""),
               severity="warning" if turned_off else "info", actor=actor)
    return after


# ---------------------------------------------------------------------------
# The one switch point: may a query be made at all?
# ---------------------------------------------------------------------------

def osv_query_allowed(mode, allow_domains, narrow=None) -> tuple:
    """
    May OSV.dev be asked, in this posture? Returns (allowed, reason).
    EVERY query goes through here (the scan, Scan now, the hook's log-only
    lookup, the system scan); nothing else decides it. Decision: Rob,
    2026-11-30 ("Nothing should go to osv in off-grid mode.").

        posture                                         query   shown
        off-grid                                        NEVER   stored results, "off-grid: not refreshed"
        sovereign, api.osv.dev NOT on allow_domains     NEVER   stored results, "sovereign: not refreshed;
                                                                add api.osv.dev to allow_domains to refresh"
        sovereign, api.osv.dev on allow_domains         yes     fresh results
        slow, fast, superfast                           yes     fresh results

    `mode` is a posture id, or a mode from policy.yaml (seal_egress means
    off-grid, block_bigai means sovereign). `allow_domains` is
    internet_access.allow_domains, and `narrow` the further filter from
    policy.local.yaml (None when there is none): the host must be on both.
    Host matching is the egress guard's (postures.host_on), so a listed
    parent domain such as osv.dev counts. A posture this function does not
    know is refused: it fails closed.

    Under an armed sovereign the egress guard would refuse an unlisted host
    anyway. This check comes first, so that no query is even built.
    """
    if isinstance(mode, dict):
        mode = ("off-grid" if postures.is_off_grid(mode) else
                "sovereign" if mode.get("block_bigai") else mode.get("id"))
    if mode == "off-grid":
        return False, "off-grid: not refreshed"
    if mode == "sovereign":
        allow = postures.norm_domains(allow_domains)
        ok = postures.host_on(osv.HOST, allow)
        if ok and narrow is not None:
            ok = postures.host_on(osv.HOST, postures.norm_domains(narrow))
        if not ok:
            return False, ("sovereign: not refreshed; add %s to "
                           "allow_domains to refresh" % osv.HOST)
        return True, ""
    if mode in ("slow", "fast", "superfast"):
        return True, ""
    return False, "posture %r is not known: not refreshed" % (mode,)


def current_posture() -> tuple:
    """(posture id, allow_domains, narrow) as things are now. The egress
    guard's state and the node's posture are both read, and the more
    restrictive wins: a guard armed to loopback is off-grid whatever the
    mode bar says."""
    ia = (POLICY().get("internet_access") or {})
    allow = ia.get("allow_domains") or []
    narrow = ia.get("allow_domains_local")
    mode = postures.resolve(POSTURE(), {m.get("id"): m for m in
                                        POLICY().get("modes") or []})
    g = egress_guard.status()
    if g.get("armed"):
        if g.get("scope") == egress_guard.SCOPE_ALLOWLIST:
            if mode != "off-grid":
                return "sovereign", list(g.get("allow") or []), g.get("narrow")
        else:
            return "off-grid", [], None
    return mode, allow, narrow


def query_allowed() -> tuple:
    """(allowed, reason) for a query made now."""
    return osv_query_allowed(*current_posture())


# ---------------------------------------------------------------------------
# The store
# ---------------------------------------------------------------------------

def _empty() -> dict:
    return {"version": 1, "scanned_at": None, "refreshed_at": None,
            "auto_at": 0, "manual_at": 0, "stale": "", "packages": {},
            "records": {}, "accepted": {}, "inventory": [], "withheld": [],
            "notified": [], "system": {}}


def load() -> dict:
    with _lock:
        try:
            with open(STORE, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return _empty()
        if not isinstance(data, dict):
            return _empty()
        base = _empty()
        base.update(data)
        return base


def save(store: dict):
    with _lock:
        os.makedirs(os.path.dirname(STORE), exist_ok=True)
        tmp = "%s.%d.tmp" % (STORE, os.getpid())
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(store, fh)
        os.replace(tmp, STORE)


def view() -> dict:
    """The store for READING ONLY, parsed once per change of the file. The
    panel asks every few seconds and the file can be large; do not change
    what this returns (use load() to change and save)."""
    try:
        st = os.stat(STORE)
        sig = (STORE, st.st_mtime_ns, st.st_size)
    except OSError:
        sig = (STORE, None, None)
    with _lock:
        if _view["sig"] != sig:
            _view.update(sig=sig, store=load(), found={})
        return _view["store"]


def _found(store: dict, st: dict) -> list:
    """findings(), remembered while the store and the settings that shape
    it are unchanged."""
    if store is not _view["store"]:
        return findings(store, st)
    key = json.dumps([st["scopes"], st["system"]["scan"],
                      st["system"]["fixable_only"]], sort_keys=True)
    with _lock:
        if key not in _view["found"]:
            _view["found"][key] = findings(store, st)
        return _view["found"][key]


def pkg_key(ecosystem: str, name: str, version: str) -> str:
    base = str(ecosystem).split(":", 1)[0]
    return "%s|%s|%s" % (ecosystem, manifests.norm(base, name), version)


# ---------------------------------------------------------------------------
# Inventory: what would be asked about. Reading only; nothing is sent here.
# ---------------------------------------------------------------------------

def _project_files(root: str) -> list:
    out = []
    root = os.path.realpath(root)
    for here, dirs, files in os.walk(root):
        depth = here[len(root):].count(os.sep)
        dirs[:] = sorted(d for d in dirs if d not in PROJECT_SKIP
                         and not d.startswith(".")) if depth < PROJECT_MAX_DEPTH \
            else []
        for f in sorted(files):
            if manifests.kind_of(f):
                out.append(os.path.join(here, f))
                if len(out) >= PROJECT_MAX_FILES:
                    return out
    return out


def system_packaged(installer: str, location: str) -> bool:
    """
    Was this Python package put here by the system's package manager?

    Such a package must not be judged by its upstream version number: a
    distribution fixes a flaw in place and keeps the version (Ubuntu's
    pillow 10.2.0 is not PyPI's pillow 10.2.0). Asking the database about
    it as a PyPI package reports flaws that are already fixed. It belongs
    to the system scan, which asks about the distribution's own version.

    True when the installer recorded in the package's metadata is a system
    package manager, or when none is recorded and the package sits under
    /usr/lib (pip and its relatives always record themselves).
    """
    inst = (installer or "").strip().lower()
    if inst in SYSTEM_INSTALLERS:
        return True
    loc = os.path.realpath(location or "")
    return not inst and (loc.startswith("/usr/lib/") or
                         loc.startswith("/usr/lib64/") or
                         loc.startswith("/usr/share/"))


def _own_environment() -> list:
    """AI-Paladin's own Python packages, as PyPI packages. Ones the
    system's package manager installed are left out and counted
    (_state["own_skipped"]): the system scan covers those."""
    from importlib import metadata
    out, skipped = [], 0
    for dist in metadata.distributions():
        try:
            name, version = dist.metadata["Name"], dist.version
            installer = dist.read_text("INSTALLER") or ""
            location = str(dist.locate_file(""))
        except Exception:
            continue
        if not (name and version):
            continue
        if system_packaged(installer, location):
            skipped += 1
            continue
        out.append({"ecosystem": "PyPI", "name": name, "version": version,
                    "where": "AI-Paladin's Python environment"})
    _state["own_skipped"] = skipped
    return out


def inventory(st: dict = None) -> list:
    """
    Every distinct (ecosystem, name, version) in the scopes that are on:
    [{"ecosystem", "name", "version", "scopes": [...], "where": [...],
      "resolved": bool}]. Only versions the database can be asked about:
    an entry with no exact version is not here.
    """
    st = st or settings()
    found = {}

    def add(scope, eco, name, version, where, resolved=False):
        if not (eco in osv.ECOSYSTEMS and name and version):
            return
        key = pkg_key(eco, name, version)
        e = found.setdefault(key, {"key": key, "ecosystem": eco, "name": name,
                                   "version": str(version), "scopes": [],
                                   "where": [], "resolved": False})
        if scope not in e["scopes"]:
            e["scopes"].append(scope)
        if where and where not in e["where"] and len(e["where"]) < 8:
            e["where"].append(where)
        e["resolved"] = e["resolved"] or resolved

    if st["scopes"]["package_log"]:
        for p in packages.inventory():
            add("package_log", p["ecosystem"], p["name"], p["version"],
                "package log (%s)" % ", ".join(p["via"]), p["resolved"])
    if st["scopes"]["project"]:
        root = PROJECT_ROOT()
        if root and os.path.isdir(root):
            for path in _project_files(root):
                rel = os.path.relpath(path, root)
                for d in manifests.parse_file(path):
                    add("project", d["ecosystem"], d["name"], d["version"], rel)
    if st["scopes"]["own_environment"]:
        for d in _own_environment():
            add("own_environment", d["ecosystem"], d["name"], d["version"],
                d["where"])
        ver = OLLAMA_VERSION()
        if ver:
            add("own_environment", "Go", OLLAMA_MODULE, ver,
                "the Ollama that is running")
    return sorted(found.values(), key=lambda e: e["key"])


def withheld(name: str) -> bool:
    """A package whose name matches a protected keyword is never sent. The
    name is also read with its separators as spaces, so `project-falcon`
    matches the term "Project Falcon"."""
    import re
    try:
        groups = KEYWORD_GROUPS()
        name = str(name)
        spaced = re.sub(r"[-_./@:]+", " ", name).strip()
        return bool(rules.scan_text(name, groups, "package")
                    or rules.scan_text(spaced, groups, "package"))
    except Exception:
        return True                      # cannot tell: do not send it


# ---------------------------------------------------------------------------
# Scanning
# ---------------------------------------------------------------------------

def _refresh(store: dict, items: list, client, force: bool, timeout=None,
             max_records: int = None):
    """Ask about `items` and read new records, into `store`. Returns the
    number of versions asked about. Raises osv.OsvError."""
    now = time.time()
    ask = [i for i in items
           if force or i["key"] not in store["packages"]
           or now - float(store["packages"][i["key"]].get("checked", 0))
           > RECHECK_S]
    if not ask:
        return 0
    if timeout:
        client.timeout = timeout
    answers = client.query_batch(ask)
    for item, ids in zip(ask, answers):
        store["packages"][item["key"]] = {"checked": now, "ids": ids}
    wanted = []
    for ids in answers:
        for vid in ids:
            have = store["records"].get(vid)
            if vid in wanted:
                continue
            if not have or now - float(have.get("_read", 0)) > RECORD_REFRESH_S:
                wanted.append(vid)
    keep = _keep_releases(store)
    if max_records is None:
        max_records = MAX_RECORDS_PER_SCAN
    for vid in wanted[:max_records]:
        try:
            rec = osv.brief(client.record(vid), keep)
        except osv.OsvError:
            if vid in store["records"]:
                continue                 # keep the copy we have
            rec = _unreadable(vid)
        rec["_read"] = now
        store["records"][vid] = rec
    metrics.record_scan(client.sent["queries"], client.sent["bytes"])
    return len(ask)


def _unreadable(vid: str) -> dict:
    return {"id": vid, "aliases": [], "summary": "", "details": "",
            "severity": [], "affected": [], "references": [],
            "_missing": True, "_read": time.time()}


def _keep_releases(store: dict):
    """Which entries of a record are kept: any that is not a distribution
    release, and this machine's release."""
    mine = (store.get("system") or {}).get("ecosystem") or ""
    return lambda eco: ":" not in eco or eco == mine


def _matched(store: dict, st: dict) -> tuple:
    """(project ids, system ids): every record id the database matched to
    something in the last inventory, in the scopes that are on."""
    proj, system = [], []
    for item in store.get("inventory") or []:
        if any(st["scopes"].get(s) for s in item.get("scopes") or []):
            proj += (store["packages"].get(item["key"]) or {}).get("ids") or []
    if st["system"]["scan"]:
        for item in (store.get("system") or {}).get("inventory") or []:
            system += (store["packages"].get(item["key"]) or {}).get("ids") or []
    return sorted(set(proj)), sorted(set(system))


def unread(store: dict, st: dict) -> tuple:
    """(project, system): how many matched records have not been read
    yet, or could not be. Until they are read their severity and fix are
    unknown, so a group with any is never reported as "none known"."""
    recs = store["records"]

    def n(ids):
        return sum(1 for v in ids if not recs.get(v) or recs[v].get("_missing"))
    proj, system = _matched(store, st)
    return n(proj), n(system)


def _fill_todo(store: dict, st: dict) -> list:
    """Record ids still to read, project first. One that could not be read
    is tried again after RETRY_UNREADABLE_S, not sooner."""
    recs, now, out = store["records"], time.time(), []
    for ids in _matched(store, st):
        for v in ids:
            r = recs.get(v)
            if r is None or (r.get("_missing") and now - float(
                    r.get("_read") or 0) > RETRY_UNREADABLE_S):
                out.append(v)
    return out


def _read_one(vid: str, keep) -> tuple:
    client = CLIENT()
    before = client.sent["bytes"]
    rec = None
    for attempt in (0, 1):               # one more try: most failures pass
        try:
            rec = osv.brief(client.record(vid), keep)
            rec["_read"] = time.time()
            break
        except osv.OsvError:
            if attempt == 0:
                time.sleep(READ_RETRY_WAIT_S)
    if rec is None:
        rec = _unreadable(vid)
    return vid, rec, client.sent["bytes"] - before


def fill_records() -> int:
    """
    Read the records the scan did not get to, a batch at a time, until
    none are left. Returns how many were read. The same rule as every
    other query: it stops as soon as osv_query_allowed() says no, or the
    scan is switched off. A read sends only the record's id.
    """
    if not _fill_lock.acquire(blocking=False):
        return 0
    done = 0
    try:
        from concurrent.futures import ThreadPoolExecutor
        while True:
            st = settings()
            if not st["enabled"]:
                break
            store = load()
            todo = _fill_todo(store, st)
            if not todo:
                break
            if not query_allowed()[0]:
                break
            _state["reading"] = {"read": done, "left": len(todo)}
            keep = _keep_releases(store)
            with ThreadPoolExecutor(FILL_WORKERS) as pool:
                got = list(pool.map(lambda v: _read_one(v, keep),
                                    todo[:FILL_BATCH]))
            with _lock:
                store = load()
                for vid, rec, _ in got:
                    store["records"][vid] = rec
                for rec in store["records"].values():
                    osv.trim(rec, keep)
                save(store)
            metrics.record_scan(0, sum(sent for _, _, sent in got))
            done += len(got)
        if done:
            with _lock:
                store = load()
                _notify_new(store, "fill", "")
                _notify_system(store, settings())
                save(store)
    finally:
        _state["reading"] = None
        _fill_lock.release()
    return done


# ---------------------------------------------------------------------------
# New arrivals: looked up at once, and said out loud
# ---------------------------------------------------------------------------
# While someone is coding with an AI, packages arrive all the time: an
# install command, a lockfile that grew. Waiting for the hourly scan would
# mean hearing an hour late that a critical flaw just came in. So the
# package versions that are NEW since the last look are asked about within
# seconds. Only those are sent, which is why this is not held to the
# once-an-hour limit; the posture rule is, as for every query.

_project_seen = {}


def project_changed() -> bool:
    """Have the project's dependency files changed since this was last
    asked? The first call only takes note. Reads names, times and sizes."""
    root = PROJECT_ROOT() if settings()["scopes"]["project"] else None
    sig = None
    if root and os.path.isdir(root):
        sig = []
        for path in _project_files(root):
            try:
                st = os.stat(path)
                sig.append((path, st.st_mtime_ns, st.st_size))
            except OSError:
                pass
        sig = tuple(sig)
    first = _project_seen.get("sig", "unset") == "unset"
    changed = not first and sig != _project_seen["sig"]
    _project_seen["sig"] = sig
    return changed


def _top(found: list):
    open_ = [f for f in found if f["group"] == "project" and not f["accepted"]]
    return min(open_, key=cvss.sort_key) if open_ else None


def quick_check(reason: str = "arrived") -> dict:
    """
    Look up the package versions that have arrived since the last look,
    and say so if they make things worse. Returns the alert raised, or {}.

    Asks OSV.dev only about versions it has no stored answer for, and only
    when osv_query_allowed() says yes; otherwise they wait, shown as "not
    checked". Tells a person (decision, Rob, 2026-11-30):

      - when the project's worst known score RISES, naming the score
        before and after and the package that did it;
      - for any other new high or critical finding.

    New low and medium findings simply appear in the list.
    """
    st = settings()
    if not st["enabled"]:
        return {}
    if not _scan_lock.acquire(blocking=False):
        _state["quick_pending"] = True      # a scan is running: look after
        return {}
    alert = {}
    try:
        _state["quick_pending"] = False
        store = load()
        if not store.get("scanned_at"):
            return {}                       # the first scan reports it all
        try:
            packages.resolve_pending()
        except Exception:
            pass
        items = inventory(st)
        had = {i["key"] for i in store.get("inventory") or []}
        new = [i for i in items if i["key"] not in had]
        if not new and len(items) == len(had):
            return {}
        before = findings(store, st)
        held = sorted({i["name"] for i in items if withheld(i["name"])})
        ask = [i for i in new if i["name"] not in held
               and i["key"] not in store["packages"]]
        if ask:
            allowed, why = query_allowed()
            if allowed:
                try:
                    _refresh(store, ask, CLIENT(), False)
                except osv.OsvError as exc:
                    _state["last_error"] = str(exc)
        store["inventory"] = items
        store["withheld"] = held
        alert = _announce(store, st, before, new)
        save(store)
    finally:
        _scan_lock.release()
    return alert


def _announce(store: dict, st: dict, before: list, new_items: list) -> dict:
    """Compare the findings before and after new packages arrived, and
    tell a person what got worse. Returns the alert, or {}."""
    after = findings(store, st)
    was_keys = {f["key"] for f in before}
    seen = set(store.get("notified") or [])
    arrived = {i["key"] for i in new_items}
    fresh = [f for f in after if f["group"] == "project"
             and f["key"] not in was_keys and not f["accepted"]
             and f["key"].rsplit("|", 1)[0] in arrived]
    if not fresh:
        return {}
    was, now = _top(before), _top(after)
    rose = now is not None and now["key"] not in was_keys and (
        was is None or cvss.sort_key(now) < cvss.sort_key(was))
    loud = [f for f in fresh if f["band"] in ("high", "critical")]
    store["notified"] = sorted(seen | {f["key"] for f in fresh})[-5000:]
    if not rose and not loud:
        return {}
    lead = now if rose else loud[0]
    others = [f for f in loud if f["key"] != lead["key"]]
    was_text = severity_text(was) if was else "none known"
    if rose:
        title = ("Vulnerabilities just got worse: %s, was %s"
                 % (severity_text(now), was_text))
        body = ("%s %s just arrived (%s) and carries %s, %s. The worst known "
                "score in this project was %s and is now %s."
                % (lead["name"], lead["version"],
                   "; ".join(lead["where"]) or "the package log",
                   lead["cve"], severity_text(lead), was_text,
                   severity_text(now)))
    else:
        title = ("A package that just arrived has a known %s vulnerability"
                 % lead["band"])
        body = ("%s %s just arrived (%s) and carries %s, %s. The worst known "
                "score in this project is unchanged at %s."
                % (lead["name"], lead["version"],
                   "; ".join(lead["where"]) or "the package log",
                   lead["cve"], severity_text(lead), was_text))
    body += (" Fixed in %s." % lead["fixed"] if lead["fixed"]
             else " The record names no fixed version.")
    if others:
        body += " Also new: %s." % "; ".join(
            "%s %s (%s, %s)" % (f["name"], f["version"], f["cve"],
                                severity_text(f)) for f in others[:6])
        if len(others) > 6:
            body += " And %d more." % (len(others) - 6)
    body += " v0.5.0 reports this; it did not block the install."
    severity = "critical" if lead["band"] == "critical" or rose and \
        lead["band"] == "high" else "warning"
    bus.notify("vulns", title, body, severity=severity, package=lead["name"],
               version=lead["version"], vuln=lead["id"], band=lead["band"],
               score=lead["score"], rose=rose)
    alert = {"id": "%s@%s" % (lead["key"], store.get("scanned_at") or ""),
             "ts": _now(), "rose": rose, "title": title, "body": body,
             "key": lead["key"], "package": lead["name"],
             "version": lead["version"], "cve": lead["cve"],
             "band": lead["band"], "score": lead["score"],
             "fixed": lead["fixed"], "was": was_text,
             "now": severity_text(now) if now else "none known",
             "others": len(others)}
    _state["last_alert"] = alert
    bus.emit("vuln_alert", **alert)
    return alert


def maybe_fill() -> bool:
    """Carry on reading unread records in the background, if there are
    any and a query is allowed now. True if reading was started."""
    if not BACKGROUND_FILL or _state["reading"] or _state["scanning"]:
        return False
    st = settings()
    if not st["enabled"] or not _fill_todo(view(), st) \
            or not query_allowed()[0]:
        return False
    threading.Thread(target=fill_records, daemon=True).start()
    return True


def scan(reason: str = "manual", actor: str = "", force: bool = False) -> dict:
    """
    Read the inventory and, when the posture allows it, ask OSV.dev about
    it. Returns state(). Never raises: a failure is kept in the state.

    `reason` is "boot", "changed" (the package list changed) or "manual"
    (Scan now). The first two are refused within AUTO_INTERVAL_S of the
    last automatic scan.
    """
    st = settings()
    if not st["enabled"]:
        return state()
    if not _scan_lock.acquire(blocking=False):
        return state()
    try:
        _state["scanning"] = True
        store = load()
        now = time.time()
        if reason == "manual":
            if now - float(store.get("manual_at") or 0) < MANUAL_INTERVAL_S:
                return state()
            store["manual_at"] = now
            # Scan now also tries again, at once, what could not be read.
            for rec in store["records"].values():
                if rec.get("_missing"):
                    rec["_read"] = 0
        else:
            if now - float(store.get("auto_at") or 0) < AUTO_INTERVAL_S:
                return state()
            store["auto_at"] = now
        try:
            packages.resolve_pending()   # versions of earlier installs
        except Exception:
            pass
        items = inventory(st)
        held = sorted({i["name"] for i in items if withheld(i["name"])})
        sendable = [i for i in items if i["name"] not in held]
        store["inventory"] = items
        store["withheld"] = held
        store["scanned_at"] = _now()
        allowed, why = query_allowed()
        _state["last_error"] = ""
        if not allowed:
            # No request is built. The stored answers are served as they are.
            store["stale"] = why
        else:
            try:
                _refresh(store, sendable, CLIENT(), force or reason == "manual")
                store["stale"] = ""
                store["refreshed_at"] = store["scanned_at"]
            except osv.OsvError as exc:
                _state["last_error"] = str(exc)
                store["stale"] = "the last refresh failed: %s" % exc
        store["own_skipped"] = _state["own_skipped"] \
            if st["scopes"]["own_environment"] else 0
        _notify_new(store, reason, actor)
        _scan_system(store, st, reason)
        _notify_system(store, st)
        with _lock:
            # records read in the background while this scan ran are kept
            for vid, rec in load()["records"].items():
                if vid not in store["records"] or (
                        store["records"][vid].get("_missing")
                        and not rec.get("_missing")):
                    store["records"][vid] = rec
            save(store)
        more = bool(_fill_todo(store, st)) and query_allowed()[0]
    finally:
        _state["scanning"] = False
        _scan_lock.release()
    if more and BACKGROUND_FILL:
        threading.Thread(target=fill_records, daemon=True).start()
    return state()


def _scan_system(store: dict, st: dict, reason: str):
    """
    The system packages part of a scan: what the distribution's package
    manager has installed, asked about by release. Once a day by itself;
    Scan now always. The same posture rule and keyword rule apply. On a
    distribution that is not scanned, it says so and asks nothing.
    """
    if not st["system"]["scan"]:
        return
    was = store.get("system") or {}
    now = time.time()
    if reason != "manual" and now - float(was.get("auto_at") or 0) \
            < SYSTEM_AUTO_INTERVAL_S:
        return
    dist, pkgs = SYSTEM()
    sysrec = {"auto_at": now if reason != "manual" else was.get("auto_at", 0),
              "distribution": dist["name"], "ecosystem": dist["ecosystem"],
              "supported": dist["supported"], "why": dist["why"],
              "scanned_at": _now(), "refreshed_at": was.get("refreshed_at"),
              "stale": "", "inventory": [], "withheld": [],
              "installed": len(pkgs), "kernel_note": "",
              "top_notified": was.get("top_notified", "")}
    store["system"] = sysrec
    if not dist["supported"]:
        return
    items = []
    for e in syspkgs.by_source(pkgs):
        items.append({"key": pkg_key(dist["ecosystem"], e["name"], e["version"]),
                      "ecosystem": dist["ecosystem"], "name": e["name"],
                      "version": e["version"], "scopes": ["system"],
                      "where": e["binaries"][:12], "resolved": False})
    held = sorted({i["name"] for i in items if withheld(i["name"])})
    sysrec["inventory"], sysrec["withheld"] = items, held
    sysrec["kernel_note"] = syspkgs.kernel_note(pkgs)
    allowed, why = query_allowed()
    if not allowed:
        sysrec["stale"] = why           # no request is built
        return
    try:
        _refresh(store, [i for i in items if i["name"] not in held], CLIENT(),
                 reason == "manual", max_records=SYSTEM_MAX_RECORDS)
        sysrec["refreshed_at"] = sysrec["scanned_at"]
    except osv.OsvError as exc:
        sysrec["stale"] = "the last refresh failed: %s" % exc


def _notify_system(store: dict, st: dict):
    """One notification for the system group when its worst counted
    finding changes, not one per finding."""
    sysrec = store.get("system") or {}
    if not st["system"]["scan"] or not sysrec.get("supported"):
        return
    counted = [f for f in findings(store, st) if f["group"] == "system"
               and f["counted"] and not f["accepted"]]
    worst = [f for f in counted if f["band"] in ("high", "critical")]
    top = worst[0]["key"] if worst else ""
    if worst and top != sysrec.get("top_notified"):
        f = worst[0]
        bus.notify("vulns", "System packages: %d known high or critical "
                   "vulnerabilit%s" % (len(worst),
                                       "y" if len(worst) == 1 else "ies"),
                   "On %s. The worst is %s in %s %s (%s)%s. Fixing a system "
                   "package takes an administrator; AI-Paladin does not "
                   "install or upgrade system packages."
                   % (sysrec.get("distribution"), f["cve"], f["name"],
                      f["version"], severity_text(f),
                      ", fixed in %s" % f["fixed"] if f["fixed"] else ""),
                   severity="warning", band=f["band"], score=f["score"])
    sysrec["top_notified"] = top


def _notify_new(store: dict, reason: str, actor: str):
    """A notification for high and critical findings not announced before.
    One found in a version read back after an install (the command gave no
    version, or the package was pulled in by another) is critical: it is
    already installed."""
    seen = set(store.get("notified") or [])
    fresh = [f for f in findings(store) if f["key"] not in seen
             and f["group"] == "project"
             and not f["accepted"] and f["band"] in ("high", "critical")]
    for f in fresh[:20]:
        after = f["after_install"]
        bus.notify(
            "vulns",
            "Known %s vulnerability%s: %s %s"
            % (f["band"], " in an installed package" if after else "",
               f["name"], f["version"]),
            "%s (%s). %s%s Seen in: %s. v0.5.0 logs and reports this; it does "
            "not block the install."
            % (f["cve"], severity_text(f), f["summary"] or "No summary in the record.",
               " Fixed in %s." % f["fixed"] if f["fixed"] else
               " The record names no fixed version.",
               "; ".join(f["where"]) or "the package log"),
            severity="critical" if after or f["band"] == "critical"
            else "warning",
            package=f["name"], version=f["version"], vuln=f["id"],
            band=f["band"], score=f["score"])
    store["notified"] = sorted(seen | {f["key"] for f in fresh})[-5000:]


def maybe_scan(reason: str = "changed") -> bool:
    """Start an automatic scan in the background if one is due. True if
    one was started."""
    if not settings()["enabled"] or _state["scanning"]:
        return False
    if time.time() - float(load().get("auto_at") or 0) < AUTO_INTERVAL_S:
        return False
    threading.Thread(target=scan, args=(reason,), daemon=True).start()
    return True


_NEVER = object()
_watch = {"seen": _NEVER}


def package_list_changed() -> bool:
    """Has packages.jsonl changed since this was last asked? The first
    call only takes note."""
    try:
        st = os.stat(packages.SINK)
        now = (st.st_mtime_ns, st.st_size)
    except OSError:
        now = None
    changed = _watch["seen"] is not _NEVER and now != _watch["seen"]
    _watch["seen"] = now
    return changed


# ---------------------------------------------------------------------------
# Findings
# ---------------------------------------------------------------------------

def severity_text(f: dict) -> str:
    """'9.1 critical' / 'high, advisory rating' / 'unscored'."""
    if f.get("score") is not None:
        return "%.1f %s" % (f["score"], f["band"])
    if f.get("band") and f["band"] != cvss.UNSCORED:
        return "%s, %s" % (f["band"], f.get("severity_source") or "rating")
    return "unscored"


def _finding(item: dict, rec: dict, accepted: dict, group: str = "project",
             fixable_only: bool = False) -> dict:
    sev = osv.severity(rec, item["ecosystem"], item["name"])
    fixes = osv.fixed_versions(rec, item["ecosystem"], item["name"])
    key = "%s|%s" % (item["key"], rec.get("id"))
    return {
        "key": key, "group": group, "id": rec.get("id"),
        # A system finding with no fixed version published is listed, and
        # not counted, while fixable_only is on: there is nothing to do yet.
        "counted": bool(fixes) or not fixable_only,
        "cve": osv.cve_id(rec), "aliases": rec.get("aliases") or [],
        "ecosystem": item["ecosystem"], "name": item["name"],
        "version": item["version"], "summary": rec.get("summary") or "",
        "score": sev["score"], "band": sev["band"],
        "severity_source": sev["source"], "vector": sev["vector"],
        "fixed": osv.nearest_fix(fixes, item["version"]),
        "fixed_versions": fixes, "where": list(item.get("where") or []),
        "scopes": list(item.get("scopes") or []),
        "after_install": bool(item.get("resolved")),
        "links": osv.links(rec), "accepted": accepted.get(key),
        "record_missing": bool(rec.get("_missing")),
        "would_block_at": cvss.would_block_at(sev),
    }


def _merge_same(found: list) -> list:
    """
    The database often holds two records for one flaw in one package (a
    GitHub advisory and a PyPA or distribution record, sharing a CVE
    number). They are one finding: the record with the more severe rating
    is kept, with the other's id, links and fixed versions added. Records
    with no id in common stay separate.
    """
    out, seen = [], {}
    for f in found:
        ids = {f["id"]} | set(f["aliases"] or [])
        hit = next((seen[(f["ecosystem"], f["name"], f["version"], i)]
                    for i in ids
                    if (f["ecosystem"], f["name"], f["version"], i) in seen),
                   None)
        if hit is None:
            f = dict(f, also=[])
            out.append(f)
        else:
            keep, other = hit, f
            if cvss.sort_key(other) < cvss.sort_key(keep):
                # the newcomer is rated worse: it becomes the finding,
                # in the same place in the list
                i = next(n for n, x in enumerate(out) if x is keep)
                other = dict(other, also=keep["also"] + [keep["id"]],
                             accepted=other["accepted"] or keep["accepted"])
                out[i], keep, other = other, other, keep
            else:
                keep["also"].append(other["id"])
                keep["accepted"] = keep["accepted"] or other["accepted"]
            for l in other["links"]:
                if l["url"] not in {x["url"] for x in keep["links"]}:
                    keep["links"].append(l)
            fixes = sorted(set(keep["fixed_versions"]) | set(other["fixed_versions"]),
                           key=osv._num_key)
            if fixes != keep["fixed_versions"]:
                keep["fixed_versions"] = fixes
                keep["fixed"] = keep["fixed"] or osv.nearest_fix(fixes,
                                                                 keep["version"])
                keep["counted"] = keep["counted"] or bool(fixes)
            keep["aliases"] = sorted(set(keep["aliases"]) | set(other["aliases"])
                                     | {other["id"]} - {keep["id"]})
            f = keep
        for i in {f["id"]} | set(f["aliases"] or []) | ids:
            seen[(f["ecosystem"], f["name"], f["version"], i)] = f
    return out


def findings(store: dict = None, st: dict = None) -> list:
    """Every known vulnerability in the last inventory, worst first.
    Findings for a scope that has since been switched off are left out.
    Two records for the same flaw in the same package are one finding."""
    store = store or load()
    st = st or settings()
    out = []
    for item in store.get("inventory") or []:
        if not any(st["scopes"].get(s) for s in item.get("scopes") or []):
            continue
        for vid in (store["packages"].get(item["key"]) or {}).get("ids") or []:
            rec = store["records"].get(vid)
            # not read yet, or unreadable: counted by unread(), not shown
            if not rec or rec.get("withdrawn") or rec.get("_missing"):
                continue
            out.append(_finding(item, rec, store.get("accepted") or {}))
    if st["system"]["scan"]:
        for item in (store.get("system") or {}).get("inventory") or []:
            for vid in (store["packages"].get(item["key"]) or {}).get("ids") or []:
                rec = store["records"].get(vid)
                if not rec or rec.get("withdrawn") or rec.get("_missing"):
                    continue
                out.append(_finding(item, rec, store.get("accepted") or {},
                                    "system", st["system"]["fixable_only"]))
    out.sort(key=lambda f: (cvss.sort_key(f), f["name"], f["id"] or ""))
    out = _merge_same(out)
    out.sort(key=lambda f: (cvss.sort_key(f), f["name"], f["id"] or ""))
    return out


def chip(found: list, store: dict, st: dict, word: str = "CVE",
         enabled: bool = None, unread: int = 0) -> dict:
    """A top-bar chip: the highest score among open findings. Always
    words, never colour alone. `store` needs "scanned_at" and "stale".
    While matched records are still unread it never says "none known":
    their severity is not known yet."""
    enabled = st["enabled"] if enabled is None else enabled
    if not enabled:
        return {"state": "off", "label": "%s not scanned" % word, "band": "",
                "score": None, "accepted": 0, "stale": "",
                "title": "This scan is switched off."}
    if not store.get("scanned_at"):
        return {"state": "not-scanned", "label": "%s not scanned" % word,
                "band": "", "score": None, "accepted": 0,
                "stale": store.get("stale", ""),
                "title": store.get("why") or "No scan has run yet."}
    open_ = [f for f in found if not f["accepted"]]
    n_acc = len(found) - len(open_)
    tail = ", %d accepted" % n_acc if n_acc else ""
    stale = store.get("stale") or ""
    if not open_ and unread:
        return {"state": "reading", "band": "", "score": None,
                "accepted": n_acc, "stale": stale,
                "label": "%s %d not read yet%s" % (word, unread, tail),
                "title": "The database matched %d record%s that %s not been "
                         "read yet, so how severe they are is not known. "
                         "This is not a clean result."
                         % (unread, "" if unread == 1 else "s",
                            "has" if unread == 1 else "have")}
    if unread:
        tail += ", %d not read yet" % unread
    if not open_:
        label, band, score = "%s none known%s" % (word, tail), "none", None
    else:
        top = open_[0]
        band, score = top["band"], top["score"]
        # The chip leads with the worst finding that HAS a score or a
        # rating, in its colour, and says when unscored ones are known as
        # well: an unscored finding beside a 10 must not hide the 10, nor
        # be hidden by it.
        n_un = sum(1 for f in open_ if f["band"] == cvss.UNSCORED)
        also = " (+%d unscored known)" % n_un if n_un else ""
        if score is not None:
            label = "%s %.1f %s%s%s" % (word, score, band, also, tail)
        elif band != cvss.UNSCORED:
            label = "%s %s (%s)%s%s" % (word, band, top["severity_source"],
                                        also, tail)
        else:
            label = "%s %d unscored known%s" % (word, n_un, tail)
    if stale:
        label += " (not refreshed)"
    return {"state": "found" if open_ else "none", "label": label,
            "band": band, "score": score, "accepted": n_acc, "stale": stale,
            "title": stale or "The highest score among open findings."}


def state() -> dict:
    """Everything the panel shows. Reads the store; sends nothing."""
    st = settings()
    store = view()
    every = _found(store, st) if st["enabled"] else []
    found = [f for f in every if f["group"] == "project"]
    allowed, why = query_allowed()
    checked = set(store["packages"])
    inv = store.get("inventory") or []
    held = set(store.get("withheld") or [])
    n_proj, n_sys = unread(store, st) if st["enabled"] else (0, 0)
    project_chip = chip(found, store, st, unread=n_proj)
    system = system_state(store, st, every, n_sys)
    return {
        "system": system,
        # Records still being read in the background, or None.
        "reading": _state["reading"],
        # The last "this just got worse" message, for the editor to show.
        "last_alert": _state["last_alert"],
        "own_skipped": store.get("own_skipped", 0),
        # Two scores side by side, so that a long-standing system finding
        # cannot hide a new project one.
        "chip_label": "%s \u00b7 %s" % (project_chip["label"],
                                        system["chip"]["label"]),
        "settings": st,
        "scope_labels": SCOPE_LABELS,
        "blocks_installs": False,
        "note": "v0.5.0 does not stop a vulnerable install; it records it "
                "and tells you.",
        "query_allowed": allowed, "query_why": why,
        "posture": current_posture()[0],
        "scanning": _state["scanning"], "last_error": _state["last_error"],
        "scanned_at": store.get("scanned_at"),
        "refreshed_at": store.get("refreshed_at"),
        "stale": store.get("stale") or "",
        "chip": project_chip,
        "findings": found,
        "counts": {"open": sum(1 for f in found if not f["accepted"]),
                   "accepted": sum(1 for f in found if f["accepted"]),
                   "packages": len(inv),
                   "not_checked": sum(1 for i in inv if i["key"] not in checked
                                      and i["name"] not in held),
                   "unread": n_proj,
                   "withheld": len(held)},
        "withheld": sorted(held),
        "source": {"name": "OSV.dev", "host": osv.HOST,
                   "sends": "package names, versions and the ecosystem; "
                            "nothing else"},
        "files": {"vulns": STORE, "packages": packages.SINK,
                  "settings": settings_path()},
    }


def _lead_with_worst(c: dict, found: list, counted: list, n_unread: int,
                     stale: str) -> dict:
    """
    The system chip never hides the worst thing known. `fixable_only`
    decides what is COUNTED (and what Suggest fixable works on), not what
    may be shown: when a finding with no published fix outranks every
    fixable one, the chip leads with it, in its colour, says "no fix yet",
    and gives the number that can be fixed beside it (decision, Rob,
    2026-11-30). Otherwise the chip is unchanged.
    """
    if c["state"] in ("off", "not-scanned", "unsupported"):
        return c
    open_all = [f for f in found if not f["accepted"]]
    if not open_all:
        return c
    top = min(open_all, key=cvss.sort_key)
    open_fix = [f for f in counted if not f["accepted"]]
    if top["counted"] or top["band"] == cvss.UNSCORED:
        return c
    if open_fix and cvss.sort_key(min(open_fix, key=cvss.sort_key)) \
            <= cvss.sort_key(top):
        return c
    what = ("%.1f %s" % (top["score"], top["band"]) if top["score"] is not None
            else "%s (%s)" % (top["band"], top["severity_source"]))
    label = "system %s, no fix yet \u00b7 %s fixable" % (
        what, len(open_fix) if open_fix else "none")
    if c["accepted"]:
        label += ", %d accepted" % c["accepted"]
    if n_unread:
        label += ", %d not read yet" % n_unread
    if stale:
        label += " (not refreshed)"
    n_nofix = sum(1 for f in open_all if not f["counted"])
    return dict(c, state="found", band=top["band"], score=top["score"],
                label=label,
                title="The worst known system finding has no fix published "
                      "by the distribution yet (%d findings have none). %s "
                      "can be fixed now." % (n_nofix, len(open_fix) or "None"))


def system_state(store: dict = None, st: dict = None, every: list = None,
                 n_unread: int = None) -> dict:
    """The System group of the panel, and the second half of the chip."""
    st = st or settings()
    store = store or view()
    if n_unread is None:
        n_unread = unread(store, st)[1] if st["enabled"] else 0
    sysrec = store.get("system") or {}
    on = st["enabled"] and st["system"]["scan"]
    if every is None:
        every = _found(store, st) if st["enabled"] else []
    found = [f for f in every if f["group"] == "system"] if on else []
    # what counts first, each part worst first
    found = [f for f in found if f["counted"]] + \
        [f for f in found if not f["counted"]]
    counted = [f for f in found if f["counted"]]
    supported = sysrec.get("supported")
    if on and sysrec.get("scanned_at") and not supported:
        c = {"state": "unsupported", "label": "system not scanned",
             "band": "", "score": None, "accepted": 0, "stale": "",
             "title": "Not scanned on this distribution: %s."
                      % (sysrec.get("why") or "it is not one this version scans")}
    else:
        c = chip(counted, sysrec, st, word="system", enabled=on,
                 unread=n_unread if on else 0)
        c = _lead_with_worst(c, found, counted, n_unread if on else 0,
                             sysrec.get("stale") or "")
    checked = set(store["packages"])
    inv = sysrec.get("inventory") or []
    held = set(sysrec.get("withheld") or [])
    return {
        "settings": st["system"], "enabled": on,
        "distribution": sysrec.get("distribution") or "",
        "ecosystem": sysrec.get("ecosystem") or "",
        "supported": bool(supported), "why": sysrec.get("why") or "",
        "scanned_at": sysrec.get("scanned_at"),
        "refreshed_at": sysrec.get("refreshed_at"),
        "stale": sysrec.get("stale") or "",
        "kernel_note": sysrec.get("kernel_note") or "",
        "chip": c,
        # the worst ones; a machine can have thousands with no fix
        "findings": found[:SYSTEM_FINDINGS_SHOWN],
        "findings_total": len(found),
        "counts": {"open": sum(1 for f in counted if not f["accepted"]),
                   "unread": n_unread if on else 0,
                   "accepted": sum(1 for f in found if f["accepted"]),
                   "no_fix": sum(1 for f in found if not f["counted"]),
                   "installed": sysrec.get("installed", 0),
                   "packages": len(inv),
                   "not_checked": sum(1 for i in inv if i["key"] not in checked
                                      and i["name"] not in held),
                   "withheld": len(held)},
        "limits": [
            "Coverage depends on the distribution. Scanned: %s. Others are "
            "logged and reported as not scanned." % ", ".join(syspkgs.SUPPORTED),
            "Snap, Flatpak and AppImage packages are logged when an agent "
            "asks for them, and not scanned.",
            "Software installed by hand (a tarball, make install, a vendor "
            "script) is invisible to the package manager and to this scan.",
            "It reports the package version, not whether the vulnerable "
            "feature is in use or reachable.",
            "Fixing a system package takes an administrator. AI-Paladin "
            "never runs sudo and never installs or upgrades one."],
    }


# ---------------------------------------------------------------------------
# Accepting a finding
# ---------------------------------------------------------------------------

ACCEPT_STATUSES = ("accepted", "not-applicable")


def accept(key: str, status: str, reason: str, actor: str) -> dict:
    """
    A person marks a finding as accepted, or as not applicable, with a
    written reason. It stops counting on the chip and stays in the panel
    with who and why. Audited, and reported at every start while it stands.
    """
    if status not in ACCEPT_STATUSES:
        raise ValueError("status must be one of: %s" % ", ".join(ACCEPT_STATUSES))
    reason = " ".join(str(reason or "").split())
    if len(reason) < 5:
        raise ValueError("a written reason is needed (at least a few words)")
    with _lock:
        store = load()
        f = next((x for x in findings(store) if x["key"] == key), None)
        if f is None:
            raise ValueError("no such finding")
        store["accepted"][key] = {"status": status, "reason": reason[:500],
                                  "actor": actor, "ts": _now()}
        save(store)
    bus.notify("vulns", "Vulnerability marked %s" % status.replace("-", " "),
               "%s in %s %s (%s) no longer counts on the chip. Reason given "
               "by %s: %s" % (f["cve"], f["name"], f["version"],
                              severity_text(f), actor, reason[:300]),
               severity="warning", actor=actor, vuln=f["id"],
               package=f["name"], version=f["version"])
    return state()


def unaccept(key: str, actor: str) -> dict:
    with _lock:
        store = load()
        # A finding merged from two records may have been accepted under
        # either record's key.
        f = next((x for x in findings(store) if x["key"] == key), None)
        base = key.rsplit("|", 1)[0]
        keys = [key] + ["%s|%s" % (base, v) for v in (f["also"] if f else [])]
        gone = [store["accepted"].pop(k, None) for k in keys]
        was = next((g for g in gone if g), None)
        if was is None:
            raise ValueError("that finding is not marked accepted")
        save(store)
    bus.notify("vulns", "Vulnerability acceptance removed",
               "%s counts again. Removed by %s (it was %s by %s: %s)."
               % (key.rsplit("|", 1)[-1], actor, was.get("status"),
                  was.get("actor"), was.get("reason")),
               severity="info", actor=actor)
    return state()


# ---------------------------------------------------------------------------
# One version, for the hook and for a proposed edit. Log only.
# ---------------------------------------------------------------------------

def _answer(item: dict, store: dict) -> dict:
    entry = store["packages"].get(item["key"])
    if entry is None:
        return {"check": "not checked"}
    worst, ids, fixed = None, [], None
    for vid in entry.get("ids") or []:
        rec = store["records"].get(vid)
        if not rec or rec.get("withdrawn"):
            continue
        sev = osv.severity(rec, item["ecosystem"], item["name"])
        if cvss.worse(worst, sev) is not worst:
            worst = sev
            fixed = osv.nearest_fix(osv.fixed_versions(
                rec, item["ecosystem"], item["name"]), item["version"])
        if osv.cve_id(rec) not in ids:
            ids.append(osv.cve_id(rec))
    if not ids:
        return {"check": "none known"}
    return {"check": "known", "score": worst["score"], "band": worst["band"],
            "severity_source": worst["source"], "vulns": ids[:20],
            "fixed": fixed, "would_block_at": cvss.would_block_at(worst)}


def check(pkgs: list, actor: str = "hook", outcome: str = "",
          notify: bool = True, timeout: float = CHECK_TIMEOUT_S) -> list:
    """
    What is known about each {"ecosystem", "name", "version"}, in order.
    Each answer has "check": "known" (with score, band, vulns, fixed and
    would_block_at), "none known", "not checked" (with "why") or
    "unresolved" (no version to ask about).

    Answers from vulns.json; asks OSV.dev about a version it has not seen
    only when osv_query_allowed() says yes. THIS NEVER BLOCKS ANYTHING: it
    is the v0.5.0 log-only check. A high or critical answer raises a
    warning notification.
    """
    st = settings()
    out = [None] * len(pkgs)
    items = []
    for n, p in enumerate(pkgs[:200]):
        eco, name, ver = p.get("ecosystem"), p.get("name"), p.get("version")
        if not ver:
            out[n] = {"check": "unresolved"}
        elif not st["enabled"]:
            out[n] = {"check": "not checked", "why": "the scan is switched off"}
        elif eco not in osv.ECOSYSTEMS:
            out[n] = {"check": "not checked",
                      "why": "system packages are looked up by the system "
                             "scan, once installed" if eco in
                             ("apt", "dnf", "zypper", "apk", "pacman")
                             else "%s is not an ecosystem this check covers"
                             % eco}
        elif withheld(name):
            out[n] = {"check": "not checked",
                      "why": "the name matches a protected keyword and is "
                             "never sent"}
        else:
            items.append((n, {"key": pkg_key(eco, name, ver), "ecosystem": eco,
                              "name": name, "version": str(ver)}))
    if items:
        with _lock:
            store = load()
            unseen = [i for _, i in items if i["key"] not in store["packages"]]
            why = ""
            if unseen:
                allowed, why = query_allowed()
                if allowed:
                    try:
                        _refresh(store, unseen, CLIENT(), False, timeout)
                        save(store)
                    except osv.OsvError as exc:
                        why = str(exc)
            for n, item in items:
                ans = _answer(item, store)
                if ans["check"] == "not checked":
                    ans["why"] = why or "no stored answer"
                out[n] = ans
    for n in range(len(pkgs)):
        if out[n] is None:
            out[n] = {"check": "not checked", "why": "too many packages"}
    if notify:
        for p, ans in zip(pkgs, out):
            if ans.get("check") == "known" and ans.get("band") in ("high",
                                                                   "critical"):
                bus.notify(
                    "vulns", "An AI agent asked to install a version with a "
                    "known %s vulnerability" % ans["band"],
                    "%s %s: %s (%s).%s %s v0.5.0 logs this and does not "
                    "block it on vulnerability grounds."
                    % (p.get("name"), p.get("version"),
                       ", ".join(ans["vulns"][:5]),
                       "%.1f %s" % (ans["score"], ans["band"])
                       if ans.get("score") is not None else ans["band"],
                       " Fixed in %s." % ans["fixed"] if ans.get("fixed") else "",
                       {"allowed": "The hook allowed the command.",
                        "blocked": "The hook refused the command under its "
                                   "own rules (not because of this)."}
                       .get(outcome, "")),
                    severity="warning", actor=actor, package=p.get("name"),
                    version=p.get("version"), band=ans["band"],
                    score=ans.get("score"))
    return out


# ---------------------------------------------------------------------------
# The hook's way in
# ---------------------------------------------------------------------------
# The hook runs in another process and has no API token (the token is
# never written to disk). For the one read-only question it asks -
# POST /api/vulns/check - the router writes a separate, single-purpose token
# to a file only this user can read. It is good for that endpoint only.
# LIMIT: any program running as this user can read it and ask the same
# question; the answer is what the database says about a package version.

def write_hook_endpoint(port: int) -> str:
    import secrets
    token = secrets.token_urlsafe(24)
    try:
        os.makedirs(os.path.dirname(HOOK_ENDPOINT), exist_ok=True)
        fd = os.open(HOOK_ENDPOINT, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"port": int(port), "token": token, "pid": os.getpid()}, fh)
        os.chmod(HOOK_ENDPOINT, 0o600)
    except OSError:
        return ""
    return token


def remove_hook_endpoint():
    try:
        with open(HOOK_ENDPOINT, "r", encoding="utf-8") as fh:
            if json.load(fh).get("pid") != os.getpid():
                return
        os.remove(HOOK_ENDPOINT)
    except (OSError, ValueError, AttributeError):
        pass


# ---------------------------------------------------------------------------
# Start-up report
# ---------------------------------------------------------------------------

def report_lines() -> list:
    """Lines for the boot banner: whether the scan is on, which scopes are
    off, whether a query may be made now, and what a person accepted."""
    st = settings()
    lines = []
    if not st["enabled"]:
        lines.append("OFF  (vulnerability_scan.enabled: false%s). Nothing is "
                     "looked up and nothing is sent."
                     % (", set on this machine" if st["from"] == "dashboard"
                        else ""))
        return lines
    allowed, why = query_allowed()
    lines.append("on, source OSV.dev - %s. Logs and reports; blocks nothing."
                 % ("queries allowed in this posture" if allowed else why))
    for s in st["scopes_off"]:
        lines.append("scope off: %s (not read, nothing sent)" % SCOPE_LABELS[s])
    sp = st["system"]
    if sp["weakened"]:
        lines.append("WEAKENED  the system package scan is switched off "
                     "(dashboard setting in %s)" % SETTINGS_FILE)
    elif not sp["scan"]:
        lines.append("system packages: scan off (policy.yaml)")
    else:
        sysrec = load().get("system") or {}
        if sysrec.get("scanned_at") and not sysrec.get("supported"):
            lines.append("system packages: not scanned on this distribution "
                         "(%s)" % sysrec.get("why"))
        else:
            lines.append("system packages: scanned once a day%s"
                         % ("" if sp["fixable_only"] else
                            ", counting findings with no fix published"))
    if not sp["log"]:
        lines.append("system packages: installs an agent asks for are not "
                     "written to the package log (log: off)")
    acc = [f for f in findings(load(), st) if f["accepted"]]
    for f in acc[:10]:
        lines.append("ACCEPTED  %s in %s %s (%s) - %s by %s: %s"
                     % (f["cve"], f["name"], f["version"], severity_text(f),
                        f["accepted"]["status"], f["accepted"]["actor"],
                        f["accepted"]["reason"][:80]))
    if len(acc) > 10:
        lines.append("ACCEPTED  ... and %d more" % (len(acc) - 10))
    return lines


def report_boot():
    """Audit, at start, what reduces what the scan covers."""
    st = settings()
    if not st["enabled"] and st["policy"]["enabled"]:
        bus.notify("vulns", "Vulnerability scan is switched off",
                   "policy.yaml has it on and this machine's %s switches it "
                   "off. Known vulnerabilities are not looked up."
                   % SETTINGS_FILE, severity="warning")
    off = [s for s in st["scopes_off"] if st["policy"]["scopes"].get(s)]
    if st["enabled"] and off:
        bus.notify("vulns", "Vulnerability scan scopes switched off",
                   "Not scanned on this machine: %s."
                   % "; ".join(SCOPE_LABELS[s] for s in off), severity="info")
    if st["enabled"] and st["system"]["weakened"]:
        bus.notify("rules.weakened", "System package scan is switched off",
                   "policy.yaml has it on and this machine's %s switches it "
                   "off. Known vulnerabilities in installed system packages "
                   "are not looked up." % SETTINGS_FILE, severity="warning")
    acc = [f for f in findings(load(), st) if f["accepted"]] \
        if st["enabled"] else []
    if acc:
        bus.notify("vulns", "%d accepted vulnerabilit%s"
                   % (len(acc), "y" if len(acc) == 1 else "ies"),
                   "These known vulnerabilities do not count on the chip "
                   "because a person accepted them: %s."
                   % "; ".join("%s in %s %s (%s)" % (f["cve"], f["name"],
                                                     f["version"],
                                                     f["accepted"]["reason"][:60])
                               for f in acc[:10]),
                   severity="warning")
