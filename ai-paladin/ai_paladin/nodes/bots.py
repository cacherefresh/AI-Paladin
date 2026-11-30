"""
The bots and what each one runs on.

"Bots" are the roster entries that run a local model: the sentry (semantic
gate), the clerk (triage) and the engineer (the on-prem model that answers).
For each, this module holds this machine's settings and decides the model
and the Ollama options actually used.

Settings live in local_models.yaml in the user's settings folder, written by
the dashboard:

    bots:
      engineer: {model: gpt-oss:20b, cores: 12, gpu_pct: 100, ram_gb: 24, ctx: 8192}
      clerk:    {model: granite4:micro}
    gpu: true               # one switch for every bot; false forces CPU
    kv_cache: f16           # f16 | q8_0 | q4_0 (see ai_paladin/nodes/ollama_service.py)
    model_origin: {restrict: false}     # only if policy.yaml does not lock it

WHAT EACH SETTING REALLY DOES

  cores     Ollama's num_thread for that bot's requests. Exact.
  gpu_pct   Share of the model's layers placed on the GPU (num_gpu). 0 is CPU
            only, 100 lets Ollama place as many as fit. Exact when the layer
            count is known; otherwise anything above 0 means "as many as fit".
  ram_gb    A BUDGET, enforced here: a model whose need (weights + K/V cache
            + overhead) exceeds it is refused, and the context length is
            shortened to fit. It is not an operating-system limit. Ollama's
            real usage is shown beside it in the dashboard.
  ctx       Context length asked for (num_ctx).

SHARED MODELS. Two bots may use the same model, and Ollama then keeps one
copy in memory. Ollama reloads a model whenever its load-time options
differ, so bots sharing a model share cores, gpu_pct and ctx: changing one
changes the others. Per-request settings (prompt, temperature, answer
length) stay each bot's own.

THE RULES A MODEL MUST PASS to be used by a bot, checked in check():
licence on the catalog allowlist; origin allowed (router/origin.py); the
model's roles include the bot; downloaded; a sentry model has a measured
match threshold; and the need fits the bot's RAM budget. A bot with no model
that passes is STOPPED - it never falls back to a model that fails a rule.
A stopped sentry or clerk only ever removes advice; the keyword gate runs
without them.
"""

import copy
import json
import os
import threading
import time
import urllib.error
import urllib.request

import yaml

from ai_paladin import config_layers, paths
from ai_paladin.router import fit, origin

BOTS = ("sentry", "clerk", "engineer")
LOAD_FIELDS = ("cores", "gpu_pct", "ctx")
SETTINGS_FILE = "local_models.yaml"
CUSTOM_FILE = "custom_models.yaml"
KV_TYPES = fit.KV_REAL
ENDPOINT = "http://localhost:11434"

CUSTOM_REQUIRED = ("id", "name", "vendor", "origin", "license", "roles",
                   "weights_gb")
ROLE_SET = set(BOTS)

_lock = threading.RLock()
_cache = {}


def _now() -> float:
    return time.monotonic()


def _cached(key, ttl, build):
    with _lock:
        hit = _cache.get(key)
        if hit and _now() - hit[0] < ttl:
            return hit[1]
    value = build()
    with _lock:
        _cache[key] = (_now(), value)
    return value


def forget(*keys):
    """Drop cached lookups (all of them if no key is given)."""
    with _lock:
        if not keys:
            _cache.clear()
        for k in keys:
            _cache.pop(k, None)


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------

def settings_path() -> str:
    return paths.user_config(SETTINGS_FILE)


def custom_path() -> str:
    return paths.user_config(CUSTOM_FILE)


def _load_yaml(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
    except (OSError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}


def settings() -> dict:
    """This machine's saved settings, normalised. Never raises."""
    def build():
        raw = _load_yaml(settings_path())
        bots = raw.get("bots") if isinstance(raw.get("bots"), dict) else {}
        out = {"bots": {b: dict(bots.get(b) or {}) if isinstance(bots.get(b), dict)
                        else {} for b in BOTS}}
        # v0.3 wrote only `onprem: {model: ...}` for the engineer.
        legacy = raw.get("onprem") if isinstance(raw.get("onprem"), dict) else {}
        if legacy.get("model") and not out["bots"]["engineer"].get("model"):
            out["bots"]["engineer"]["model"] = legacy["model"]
        out["gpu"] = raw.get("gpu") if isinstance(raw.get("gpu"), bool) else None
        out["kv_cache"] = (raw.get("kv_cache") if raw.get("kv_cache") in KV_TYPES
                           else "f16")
        mo = raw.get("model_origin")
        out["model_origin"] = mo if isinstance(mo, dict) else None
        return out
    return copy.deepcopy(_cached("settings", 2.0, build))


def _save(state: dict):
    path = settings_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    body = {"bots": {b: {k: v for k, v in state["bots"][b].items()
                         if v is not None}
                     for b in BOTS if state["bots"].get(b)}}
    if state.get("gpu") is not None:
        body["gpu"] = state["gpu"]
    if state.get("kv_cache") and state["kv_cache"] != "f16":
        body["kv_cache"] = state["kv_cache"]
    if state.get("model_origin"):
        body["model_origin"] = state["model_origin"]
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write("# Per-machine model and resource settings, written by the "
                 "AI-Paladin dashboard.\n")
        yaml.safe_dump(body, fh, sort_keys=False)
    os.replace(tmp, path)
    forget("settings")


def policy() -> dict:
    """policy.yaml as the router reads it: a pre-v0.5.0 'sovereign' read as
    'off-grid', narrowed by policy.local.yaml (ai_paladin/router/postures.py)."""
    def build():
        from ai_paladin.router import postures
        try:
            raw = config_layers.load_whole("policy.yaml")[0]
        except (OSError, yaml.YAMLError, ValueError):
            return {}
        try:
            return postures.prepare(raw, paths.user_config(postures.LOCAL_FILE))[0]
        except (OSError, ValueError):
            # The router refuses to start on a bad override; here, keep at
            # least the migration so nothing reads looser than it should.
            return postures.migrate(raw)[0]
    return _cached("policy", 2.0, build)


def roster() -> dict:
    def build():
        try:
            return config_layers.load_whole("roster.yaml")[0]
        except (OSError, yaml.YAMLError, ValueError):
            return {}
    return _cached("roster", 2.0, build)


def roster_spec(bot: str) -> dict:
    for spec in roster().get("roster", []):
        if spec.get("id") == bot:
            return spec
    return {}


# ---------------------------------------------------------------------------
# Rules and catalog
# ---------------------------------------------------------------------------

def origin_rule() -> dict:
    return origin.rule(policy(), settings().get("model_origin"))


def same_tag(a: str, b: str) -> bool:
    """'flint' and 'flint:latest' name the same model."""
    norm = lambda t: t if ":" in t.rsplit("/", 1)[-1] else t + ":latest"
    return norm(a or "") == norm(b or "")


def validate_custom(entry, taken=()) -> str:
    """'' if a custom model entry is usable, else the reason it is not."""
    if not isinstance(entry, dict):
        return "an entry must be a mapping"
    for key in CUSTOM_REQUIRED:
        if entry.get(key) in (None, "", []):
            return "missing %s" % key
    for key in ("id", "name", "vendor", "origin", "license"):
        if not isinstance(entry[key], str) or len(entry[key]) > 200:
            return "%s must be a short piece of text" % key
    tag = entry["id"]
    if any(c.isspace() for c in tag) or any(c in tag for c in "\"'`;|&$<>\\"):
        return "id must be an Ollama model tag, with no spaces or shell characters"
    roles = entry["roles"]
    if not isinstance(roles, list) or not roles or not set(roles) <= ROLE_SET:
        return "roles must be a list drawn from: %s" % ", ".join(BOTS)
    try:
        if float(entry["weights_gb"]) <= 0:
            return "weights_gb must be above 0"
    except (TypeError, ValueError):
        return "weights_gb must be a number"
    if any(same_tag(tag, t) for t in taken):
        return "a model with this id is already in the catalog"
    return ""


def load_custom() -> tuple:
    """(valid entries, notes about the ones skipped)."""
    raw = _load_yaml(custom_path()).get("models")
    good, notes = [], []
    if raw is None:
        return good, notes
    if not isinstance(raw, list):
        return good, ["%s: `models` must be a list - ignored" % CUSTOM_FILE]
    for item in raw:
        why = validate_custom(item, [g["id"] for g in good])
        if why:
            notes.append("%s: skipped %r - %s"
                         % (CUSTOM_FILE, (item or {}).get("id") if isinstance(item, dict) else item, why))
            continue
        good.append(dict(item, custom=True))
    return good, notes


def catalog() -> dict:
    """
    The shipped (or replaced) catalog plus this user's custom models, each
    entry marked with whether the licence and origin rules let it be used.
    """
    def build():
        try:
            cat = config_layers.load_whole("catalog.yaml")[0]
        except (OSError, yaml.YAMLError, ValueError):
            cat = {}
        cat = dict(cat)
        models = [dict(m) for m in (cat.get("models") or []) if isinstance(m, dict)]
        custom, notes = load_custom()
        for c in custom:
            if any(same_tag(c["id"], m["id"]) for m in models):
                notes.append("%s: skipped %r - already in the catalog"
                             % (CUSTOM_FILE, c["id"]))
                continue
            c.setdefault("labels", [])
            c.setdefault("capabilities", ["embed"] if c["roles"] == ["sentry"]
                         else [])
            models.append(c)
        cat["models"] = models
        cat["notes"] = notes
        return cat
    cat = copy.deepcopy(_cached("catalog", 2.0, build))
    allow = set(cat.get("license_allowlist") or [])
    active = origin_rule()
    for m in cat["models"]:
        m["license_ok"] = m.get("license") in allow
        m["origin_ok"], m["origin_why"] = origin.allowed(m, active)
    return cat


def entry(tag: str, cat: dict = None):
    if not tag:
        return None
    for m in (cat or catalog()).get("models", []):
        if same_tag(m["id"], tag):
            return m
    return None


def _write_custom(models: list):
    path = custom_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write("# Models you added. They join the shipped catalog; the "
                 "licence and origin rules still apply.\n# `origin` here is "
                 "what you declared - AI-Paladin cannot verify it.\n")
        yaml.safe_dump({"models": models}, fh, sort_keys=False)
    os.replace(tmp, path)
    forget("catalog")


def add_custom(item: dict) -> dict:
    """Add a model to custom_models.yaml. Raises ValueError with the reason."""
    keep = {k: item[k] for k in item if k in (
        "id", "name", "vendor", "origin", "license", "license_url", "roles",
        "weights_gb", "params_b", "active_b", "labels", "capabilities",
        "max_tokens", "think", "notes", "huggingface", "sentry_threshold",
        "kv_bytes_per_token")}
    with _lock:
        shipped_ids = [m["id"] for m in catalog()["models"]]
        why = validate_custom(keep, shipped_ids)
        if why:
            raise ValueError(why)
        keep["weights_gb"] = float(keep["weights_gb"])
        current = [dict((k, v) for k, v in c.items() if k != "custom")
                   for c in load_custom()[0]]
        _write_custom(current + [keep])
    return keep


def remove_custom(tag: str) -> bool:
    with _lock:
        current = [dict((k, v) for k, v in c.items() if k != "custom")
                   for c in load_custom()[0]]
        left = [c for c in current if not same_tag(c["id"], tag)]
        if len(left) == len(current):
            return False
        _write_custom(left)
    return True


# ---------------------------------------------------------------------------
# What Ollama has
# ---------------------------------------------------------------------------

def _get_json(path: str, body=None, timeout=3.0):
    req = urllib.request.Request(
        ENDPOINT + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def installed():
    """Model tags Ollama has, or None if it is not answering."""
    def build():
        try:
            return [m["name"] for m in _get_json("/api/tags").get("models", [])]
        except (urllib.error.URLError, OSError, ValueError, KeyError):
            return None
    return _cached("installed", 3.0, build)


def is_installed(tag: str, names) -> bool:
    return bool(names) and any(same_tag(tag, n) for n in names)


def model_facts(tag: str) -> dict:
    """
    Layer count and K/V bytes per token, from Ollama's own description of an
    installed model. {} if it is not installed or Ollama is not answering.
    """
    def build():
        try:
            info = _get_json("/api/show", {"model": tag}).get("model_info") or {}
        except (urllib.error.URLError, OSError, ValueError, KeyError):
            return {}
        arch = info.get("general.architecture")
        facts = {}
        if arch and info.get("%s.block_count" % arch):
            facts["layers"] = int(info["%s.block_count" % arch])
        kv = fit.kv_from_model_info(info)
        if kv:
            facts["kv_bytes_per_token"] = kv
        return facts
    return _cached("facts:" + tag, 600.0, build)


def enriched(m: dict) -> dict:
    """The entry, with K/V dimensions from Ollama when the catalog has none."""
    if m.get("kv_bytes_per_token"):
        return m
    facts = model_facts(m["id"])
    if facts.get("kv_bytes_per_token"):
        return dict(m, kv_bytes_per_token=facts["kv_bytes_per_token"],
                    kv_source="ollama")
    return m


def hardware() -> dict:
    from ai_paladin.server import hwprobe
    return _cached("hw", 30.0, hwprobe.probe)


def gpu_on(st: dict = None) -> bool:
    st = st or settings()
    return st["gpu"] if st.get("gpu") is not None else True


# ---------------------------------------------------------------------------
# Choosing and checking
# ---------------------------------------------------------------------------

def check(bot: str, m: dict, st: dict = None, names="ask",
          overrides: dict = None) -> tuple:
    """
    (ok, why): may this bot use this model? Every rule, in the order a
    person would want to hear about them.
    """
    st = st or settings()
    if m is None:
        return False, "the model is not in the catalog"
    if not m.get("license_ok"):
        return False, ("licence %s is not on the catalog's allowlist"
                       % m.get("license"))
    if not m.get("origin_ok"):
        return False, m.get("origin_why") or "origin not allowed"
    if bot in ROLE_SET and bot not in (m.get("roles") or []):
        return False, "the catalog does not list this model for the %s" % bot
    if bot == "sentry" and not m.get("sentry_threshold"):
        return False, ("no match threshold has been measured for this "
                       "embedding model, so the sentry cannot trust its scores")
    if names == "ask":
        names = installed()
    if names is not None and not is_installed(m["id"], names):
        return False, "not downloaded"
    b = dict(st["bots"].get(bot) or {}, **(overrides or {}))
    budget = b.get("ram_gb")
    if budget:
        ctx = fit.ctx_for_budget(enriched(m), float(budget),
                                 st.get("kv_cache", "f16"), want_ctx=b.get("ctx"))
        if ctx is None:
            n = fit.need(enriched(m), 2048, st.get("kv_cache", "f16"))
            return False, ("needs %.1f GB even at the shortest context; the "
                           "%s's RAM budget is %.1f GB"
                           % (n["total_gb"], bot, float(budget)))
    return True, ""


def _candidates(bot: str, st: dict, cat: dict) -> list:
    """(source, entry) to try, in order. Entries may be None."""
    out = []
    chosen = (st["bots"].get(bot) or {}).get("model")
    if chosen:
        out.append(("selected", entry(chosen, cat) or {"id": chosen, "_unknown": True}))
    if bot == "engineer":
        if cat.get("default"):
            out.append(("catalog default", entry(cat["default"], cat)))
    else:
        tag = roster_spec(bot).get("model")
        if tag:
            out.append(("roster", entry(tag, cat) or {"id": tag, "_unknown": True}))
    for m in cat.get("models", []):
        if bot in (m.get("roles") or []):
            out.append(("first allowed in the catalog", m))
    return out


def effective(bot: str) -> dict:
    """
    What this bot runs on right now.

    {bot, model, entry, source, stopped, options, why_not}
    `stopped` is '' when the bot has a model, else the reason it has none.
    """
    st = settings()
    cat = catalog()
    names = installed()
    first_why, why_not = "", []
    seen = set()
    for source, m in _candidates(bot, st, cat):
        if m is None:
            continue
        key = m["id"]
        if key in seen:
            continue
        seen.add(key)
        if m.get("_unknown"):
            ok, why = False, "the model is not in the catalog"
        else:
            ok, why = check(bot, m, st, names)
        if ok:
            return {"bot": bot, "model": m["id"], "entry": m, "source": source,
                    "stopped": "", "options": options(bot, m, st),
                    "why_not": why_not}
        if source in ("selected", "roster", "catalog default"):
            why_not.append({"model": key, "source": source, "why": why})
            first_why = first_why or "%s: %s" % (key, why)
    reason = first_why or "no model in the catalog is listed for the %s" % bot
    return {"bot": bot, "model": None, "entry": None, "source": "none",
            "stopped": reason, "options": {}, "why_not": why_not}


def options(bot: str, m: dict, st: dict = None) -> dict:
    """Ollama load-time options for this bot's requests."""
    st = st or settings()
    b = st["bots"].get(bot) or {}
    out = {}
    if b.get("cores"):
        out["num_thread"] = int(b["cores"])
    pct = b.get("gpu_pct")
    if not gpu_on(st) or pct == 0:
        out["num_gpu"] = 0
    elif pct is not None and pct < 100:
        layers = model_facts(m["id"]).get("layers")
        if layers:
            out["num_gpu"] = max(1, round(layers * pct / 100.0))
    ctx = b.get("ctx")
    if b.get("ram_gb"):
        ctx = fit.ctx_for_budget(enriched(m), float(b["ram_gb"]),
                                 st.get("kv_cache", "f16"), want_ctx=ctx)
    if ctx:
        out["num_ctx"] = int(ctx)
    return out


def sharing(st: dict = None) -> dict:
    """{bot: [other bots on the same model]} for bots that share one."""
    by_model = {}
    for bot in BOTS:
        tag = effective(bot)["model"]
        if tag:
            by_model.setdefault(tag if ":" in tag else tag + ":latest", []).append(bot)
    return {b: [o for o in group if o != b]
            for group in by_model.values() if len(group) > 1 for b in group}


# ---------------------------------------------------------------------------
# Changing settings
# ---------------------------------------------------------------------------

def _clean_number(name, value, lo, hi, whole=True):
    if value is None or value == "":
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        raise ValueError("%s must be a number" % name)
    if whole:
        num = int(round(num))
    if not lo <= num <= hi:
        raise ValueError("%s must be between %g and %g" % (name, lo, hi))
    return num


def set_bot(bot: str, changes: dict) -> dict:
    """
    Apply a change to one bot. Raises ValueError with the reason to refuse.
    Returns {"before": effective-before, "after": effective-after}.
    """
    if bot not in BOTS:
        raise ValueError("unknown bot %r" % bot)
    if not isinstance(changes, dict):
        raise ValueError("changes must be an object")
    unknown = set(changes) - {"model", "cores", "gpu_pct", "ram_gb", "ctx"}
    if unknown:
        raise ValueError("unknown setting: %s" % ", ".join(sorted(unknown)))
    hw = hardware()
    threads = (hw.get("cpu") or {}).get("usable_threads") or 1024
    ram_total = (hw.get("ram") or {}).get("total_gb") or 4096
    with _lock:
        st = settings()
        before = effective(bot)
        b = dict(st["bots"].get(bot) or {})
        if "cores" in changes:
            b["cores"] = _clean_number("cores", changes["cores"], 1, threads)
        if "gpu_pct" in changes:
            b["gpu_pct"] = _clean_number("gpu_pct", changes["gpu_pct"], 0, 100)
        if "ram_gb" in changes:
            b["ram_gb"] = _clean_number("ram_gb", changes["ram_gb"], 0.5,
                                        ram_total, whole=False)
        if "ctx" in changes:
            b["ctx"] = _clean_number("ctx", changes["ctx"], 1024, 262144)

        cat = catalog()
        if "model" in changes and changes["model"]:
            m = entry(changes["model"], cat)
            if m is None:
                raise ValueError("model %r is not in the catalog. Add it under "
                                 "Settings > Add a model first." % changes["model"])
            b["model"] = m["id"]
        elif "model" in changes:
            b.pop("model", None)        # back to the default for this bot
            m = None
        else:
            m = entry(b.get("model"), cat) if b.get("model") else before["entry"]

        st["bots"][bot] = b
        if m is not None:
            ok, why = check(bot, m, st)
            if not ok:
                raise ValueError("%s cannot use %s: %s" % (bot, m["id"], why))

        # Bots sharing a model share its load-time options.
        if m is not None:
            peers = [o for o in BOTS if o != bot
                     and same_tag(effective(o)["model"] or "", m["id"])]
            touched = [f for f in LOAD_FIELDS if f in changes]
            if "model" in changes and peers and not touched:
                for f in LOAD_FIELDS:            # adopt the peer's settings
                    val = (st["bots"].get(peers[0]) or {}).get(f)
                    if val is None:
                        b.pop(f, None)
                    else:
                        b[f] = val
            for peer in peers:
                pb = dict(st["bots"].get(peer) or {})
                for f in LOAD_FIELDS:
                    if b.get(f) is None:
                        pb.pop(f, None)
                    else:
                        pb[f] = b[f]
                st["bots"][peer] = pb
                ok, why = check(peer, m, st)
                if not ok:
                    raise ValueError(
                        "the %s shares %s and would no longer fit: %s"
                        % (peer, m["id"], why))
        _save(st)
        return {"before": before, "after": effective(bot)}


def set_gpu(on: bool):
    with _lock:
        st = settings()
        st["gpu"] = bool(on)
        _save(st)


def set_kv_cache(kind: str):
    if kind not in KV_TYPES:
        raise ValueError("kv_cache must be one of: %s" % ", ".join(KV_TYPES))
    with _lock:
        st = settings()
        st["kv_cache"] = kind
        _save(st)


def set_origin_restrict(restrict: bool) -> dict:
    """Save the dashboard's choice. PermissionError if policy locks the rule."""
    active = origin_rule()
    if active["lock"]:
        raise PermissionError("the model-origin rule is locked by "
                              "model_origin.lock in router/policy.yaml")
    with _lock:
        st = settings()
        if bool(restrict) == active["policy_restrict"]:
            st["model_origin"] = None           # back to what policy says
        else:
            st["model_origin"] = {"restrict": bool(restrict)}
        _save(st)
    return origin_rule()


# ---------------------------------------------------------------------------
# The dashboard's view
# ---------------------------------------------------------------------------

def state() -> dict:
    """Everything the Settings menu shows about bots and models."""
    st = settings()
    cat = catalog()
    names = installed()
    hw = hardware()
    on = gpu_on(st)
    kv = st.get("kv_cache", "f16")
    share = sharing(st)
    active = origin_rule()

    models = []
    for m in cat.get("models", []):
        e = enriched(m)
        a = fit.assess(e, hw, on, kv_type=kv)
        # None: Ollama is not answering, so it cannot be told.
        is_in = None if names is None else is_installed(m["id"], names)
        why = ""
        if not m["license_ok"]:
            why = ("licence %s is not on the allowlist (%s)"
                   % (m.get("license"), ", ".join(cat.get("license_allowlist") or [])))
        elif not m["origin_ok"]:
            why = m["origin_why"]
        elif a["tier"]["id"] == "red":
            why = a["tier"]["why"]
        models.append(dict(
            m, installed=is_in,
            blocked=why,                       # a rule refuses it outright
            downloadable=not why and is_in is False,
            fit=a, pull="ollama pull %s" % m["id"]))

    bots = []
    for bot in BOTS:
        eff = effective(bot)
        b = st["bots"].get(bot) or {}
        spec = roster_spec(bot)
        rec = fit.recommend(
            [enriched(m) for m in cat["models"]], bot, hw, on,
            allowed=lambda m, _bot=bot: check(_bot, m, st, names=None), kv_type=kv)
        need = (fit.need(enriched(eff["entry"]),
                         eff["options"].get("num_ctx"), kv)
                if eff["entry"] else None)
        bots.append({
            "id": bot, "role": spec.get("role", ""),
            "description": " ".join((spec.get("description") or "").split()),
            "model": eff["model"], "source": eff["source"],
            "stopped": eff["stopped"], "why_not": eff["why_not"],
            "settings": {"model": b.get("model"), "cores": b.get("cores"),
                         "gpu_pct": b.get("gpu_pct"), "ram_gb": b.get("ram_gb"),
                         "ctx": b.get("ctx")},
            "options": eff["options"], "need": need,
            "shares_with": share.get(bot, []),
            "recommended": rec["model"]["id"] if rec else None,
            "recommended_installed": bool(rec and is_installed(rec["model"]["id"], names)),
            "choices": [m["id"] for m in cat["models"]
                        if bot in (m.get("roles") or [])],
        })

    best = fit.recommend([enriched(m) for m in cat["models"]], "engineer", hw, on,
                         allowed=lambda m: check("engineer", m, st, names=None),
                         kv_type=kv, label="coding")
    return {"bots": bots, "models": models,
            "labels": cat.get("labels", {}),
            "license_allowlist": cat.get("license_allowlist") or [],
            "catalog_notes": cat.get("notes", []),
            "gpu": {"on": on, "usable_vram_gb": hw.get("usable_vram_gb") or 0,
                    "available": bool(hw.get("usable_vram_gb"))},
            "kv_cache": kv,
            "origin": dict(active, describe=origin.describe(active)),
            "best_coding": ({"model": best["model"]["id"],
                             "tier": best["tier"], "speed": best["speed"],
                             "installed": is_installed(best["model"]["id"], names)}
                            if best else None),
            "ollama_online": names is not None,
            "limits": {"threads": (hw.get("cpu") or {}).get("usable_threads"),
                       "ram_gb": (hw.get("ram") or {}).get("total_gb")}}
