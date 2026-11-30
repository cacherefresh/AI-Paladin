"""
The five postures: their order, the v0.5.0 rename, and the local override.

ORDER, MOST RESTRICTIVE FIRST

    off-grid    nothing leaves this process: the egress guard is armed
                process-wide and allows loopback only, DNS included. BIG-AI
                is unreachable and the on-device model's internet access is
                forced off.
    sovereign   BIG-AI is blocked (the gateway is refused). The on-device
                model's internet access setting is honoured (off, read-only
                or read/write), through the keyword gate, the method classes
                and the audit log, but only to hosts on
                internet_access.allow_domains. An EMPTY allowlist under
                sovereign allows no host at all, only loopback.
    slow        on-device first; a person may escalate one task to BIG-AI.
    fast        protected work stays on-device, other work may go to BIG-AI.
    superfast   the minimum slice goes to BIG-AI, after full disclosure.

Every posture keeps the invariant: a protected-term match runs on-device.

MIGRATION (v0.5.0)

Up to v0.4.0, `sovereign` meant what `off-grid` means now. A policy.yaml
without `posture_schema: 2` was written for that meaning, so it is read the
old way: its `sovereign` mode becomes `off-grid` (sealed), and
`defaults.lock_mode` or `defaults.mode` set to `sovereign` become `off-grid`.
An upgrade therefore never loosens a posture. The file on disk is not
rewritten; each boot reports the migration in the audit log until the file
is updated. Choosing the new sovereign takes a file that says
`posture_schema: 2`, which is an explicit choice, and it is audited too.

LOCAL OVERRIDE (policy.local.yaml)

A gitignored file in the settings folder (paths.user_config) that can only
NARROW what policy.yaml allows. It is meant for one machine's stricter
settings, so they stay out of a public repository. Every key is checked
here, in code; a key that would widen anything, or that is not known, stops
the router from starting (OverrideError), the same way a malformed keywords
overlay does. Allowed keys:

    lock_mode       pin a posture at least as strict as policy.yaml's pin
                    and its default posture
    default_mode    a starting posture at least as strict as policy.yaml's
    internet_access:
      lock          pin internet access no wider than policy.yaml's lock
                    and default
      default       start no wider than policy.yaml's default
      allow_domains a further filter: a host must be on policy.yaml's list
                    (when it has one) AND on this one. Under sovereign an
                    empty policy.yaml list still allows nothing.
      limits        numbers that may only go down

See router/policy.local.example.yaml for a commented example.
"""

import copy
import ipaddress
import os
from typing import List, Optional, Tuple

import yaml

from ai_paladin.config_layers import OverlayError

# Most restrictive first. A larger number is stricter.
ORDER = ("off-grid", "sovereign", "slow", "fast", "superfast")
STRICTNESS = {m: len(ORDER) - i for i, m in enumerate(ORDER)}

# Internet access for the on-device model, widest last.
INTERNET_ORDER = ("off", "read", "readwrite")
INTERNET_WIDTH = {m: i for i, m in enumerate(INTERNET_ORDER)}

SCHEMA = 2
LOCAL_FILE = "policy.local.yaml"

OVERRIDE_KEYS = {"lock_mode", "default_mode", "internet_access"}
OVERRIDE_IA_KEYS = {"lock", "default", "allow_domains", "limits"}


class OverrideError(OverlayError):
    """policy.local.yaml cannot be applied: it would widen policy.yaml, or
    it is malformed."""


# ---------------------------------------------------------------------------
# Order
# ---------------------------------------------------------------------------

def strictness(mode_id) -> int:
    """Higher is stricter. Unknown ids rank below every known posture."""
    return STRICTNESS.get(mode_id, 0)


def ordered(modes: list) -> list:
    """Modes sorted most restrictive first; unknown ids keep their order,
    after the known ones."""
    known = [m for m in modes if m.get("id") in STRICTNESS]
    other = [m for m in modes if m.get("id") not in STRICTNESS]
    return sorted(known, key=lambda m: -strictness(m["id"])) + other


def resolve(mode_id, modes) -> str:
    """A requested posture id, read against the modes this node has. A
    request for 'sovereign' on a node whose policy predates v0.5.0 (so has
    no such mode, only the migrated 'off-grid') gets off-grid, never a
    fallback to something looser."""
    if mode_id in modes:
        return mode_id
    if mode_id == "sovereign" and "off-grid" in modes:
        return "off-grid"
    return mode_id


def is_off_grid(mode: dict) -> bool:
    """Sealed to loopback: the egress guard is armed process-wide."""
    return bool((mode or {}).get("seal_egress"))


def blocks_bigai(mode: dict) -> bool:
    """BIG-AI unreachable: true of off-grid and of sovereign."""
    mode = mode or {}
    return bool(mode.get("seal_egress") or mode.get("block_bigai"))


# ---------------------------------------------------------------------------
# Hosts
# ---------------------------------------------------------------------------

def norm_domains(values) -> List[str]:
    return [str(d).lower().strip().strip(".") for d in (values or [])
            if str(d).strip().strip(".")]


def host_on(host: str, domains: List[str]) -> bool:
    """True when host is one of domains or a subdomain of one. An IP
    literal matches only itself."""
    h = str(host or "").lower().strip(".")
    if not h:
        return False
    try:
        ipaddress.ip_address(h)
        return h in domains
    except ValueError:
        pass
    return any(h == d or h.endswith("." + d) for d in domains)


# ---------------------------------------------------------------------------
# Migration
# ---------------------------------------------------------------------------

def migrate(policy: dict) -> Tuple[dict, List[str]]:
    """
    Read a pre-v0.5.0 policy the way it was meant. Returns (policy, notes);
    notes is empty when nothing changed. Pure: the argument is not modified.
    """
    policy = copy.deepcopy(policy or {})
    try:
        schema = int(policy.get("posture_schema") or 1)
    except (TypeError, ValueError):
        schema = 1
    if schema >= SCHEMA:
        return policy, []
    notes = []
    modes = policy.get("modes") or []
    ids = [m.get("id") for m in modes if isinstance(m, dict)]
    out = []
    for m in modes:
        if isinstance(m, dict) and m.get("id") == "sovereign":
            if "off-grid" in ids:
                notes.append("dropped the old 'sovereign' mode: the file "
                             "already defines 'off-grid'")
                continue
            m = dict(m, id="off-grid", seal_egress=True)
            m["name"] = str(m.get("name", "")).replace("sovereign", "off-grid") \
                or "off-grid"
            notes.append("mode 'sovereign' (sealed, pre-v0.5.0) is read as "
                         "'off-grid'")
        out.append(m)
    if modes:
        policy["modes"] = out
    defaults = policy.get("defaults")
    if isinstance(defaults, dict):
        for key in ("lock_mode", "mode"):
            if defaults.get(key) == "sovereign":
                defaults[key] = "off-grid"
                notes.append("defaults.%s: sovereign -> off-grid" % key)
    if notes:
        policy["posture_schema"] = SCHEMA
        policy["_migrated_from_schema"] = schema
    return policy, notes


# ---------------------------------------------------------------------------
# Local override: narrow only
# ---------------------------------------------------------------------------

def _posture_floor(policy: dict) -> int:
    """How strict the base policy already is: its pin and its default."""
    d = policy.get("defaults") or {}
    return max(strictness(d.get("lock_mode")), strictness(d.get("mode")))


def _check_posture(key: str, want, policy: dict) -> str:
    modes = {m.get("id") for m in policy.get("modes") or []}
    if want not in modes or want not in STRICTNESS:
        raise OverrideError("%s: %r is not a posture in policy.yaml (%s)"
                            % (key, want, ", ".join(m for m in ORDER
                                                    if m in modes)))
    floor = _posture_floor(policy)
    if strictness(want) < floor:
        d = policy.get("defaults") or {}
        raise OverrideError(
            "%s: %r is less strict than policy.yaml (lock_mode %r, mode %r). "
            "policy.local.yaml can only narrow." %
            (key, want, d.get("lock_mode"), d.get("mode")))
    return want


def _check_internet(key: str, want, ia: dict) -> str:
    if want not in INTERNET_WIDTH:
        raise OverrideError("internet_access.%s: %r is not one of %s"
                            % (key, want, ", ".join(INTERNET_ORDER)))
    ceiling = min(INTERNET_WIDTH.get(ia.get("lock"), 99),
                  INTERNET_WIDTH.get(ia.get("default"), 99))
    if INTERNET_WIDTH[want] > ceiling:
        raise OverrideError(
            "internet_access.%s: %r is wider than policy.yaml (lock %r, "
            "default %r). policy.local.yaml can only narrow."
            % (key, want, ia.get("lock"), ia.get("default")))
    return want


def apply_local(policy: dict, local: dict) -> Tuple[dict, List[str]]:
    """
    Narrow `policy` with `local`. Returns (policy, changes). Raises
    OverrideError on anything that would widen, or is unknown. Pure.
    """
    if local is None:
        return copy.deepcopy(policy), []
    if not isinstance(local, dict):
        raise OverrideError("top level must be a mapping")
    unknown = set(local) - OVERRIDE_KEYS
    if unknown:
        raise OverrideError("unknown key(s) %s. Allowed: %s"
                            % (", ".join(sorted(unknown)),
                               ", ".join(sorted(OVERRIDE_KEYS))))
    out = copy.deepcopy(policy)
    defaults = out.setdefault("defaults", {})
    changes = []

    if local.get("lock_mode") is not None:
        want = _check_posture("lock_mode", local["lock_mode"], out)
        if want != defaults.get("lock_mode"):
            changes.append("lock_mode %s -> %s"
                           % (defaults.get("lock_mode"), want))
        defaults["lock_mode"] = want
        # A pin is also where the node starts.
        if strictness(defaults.get("mode")) < strictness(want):
            defaults["mode"] = want

    if local.get("default_mode") is not None:
        want = _check_posture("default_mode", local["default_mode"], out)
        if want != defaults.get("mode"):
            changes.append("defaults.mode %s -> %s"
                           % (defaults.get("mode"), want))
        defaults["mode"] = want

    lia = local.get("internet_access")
    if lia is not None:
        if not isinstance(lia, dict):
            raise OverrideError("internet_access must be a mapping")
        unknown = set(lia) - OVERRIDE_IA_KEYS
        if unknown:
            raise OverrideError("internet_access: unknown key(s) %s. "
                                "Allowed: %s"
                                % (", ".join(sorted(unknown)),
                                   ", ".join(sorted(OVERRIDE_IA_KEYS))))
        ia = out.setdefault("internet_access", {})
        if lia.get("lock") is not None:
            want = _check_internet("lock", lia["lock"], ia)
            changes.append("internet_access.lock %s -> %s"
                           % (ia.get("lock"), want))
            ia["lock"] = want
            if INTERNET_WIDTH.get(ia.get("default"), 99) > INTERNET_WIDTH[want]:
                ia["default"] = want
        if lia.get("default") is not None:
            want = _check_internet("default", lia["default"], ia)
            changes.append("internet_access.default %s -> %s"
                           % (ia.get("default"), want))
            ia["default"] = want
        if lia.get("allow_domains") is not None:
            raw = lia["allow_domains"]
            if not isinstance(raw, list) or not all(isinstance(d, str)
                                                    for d in raw):
                raise OverrideError("internet_access.allow_domains must be "
                                    "a list of host names")
            mine = norm_domains(raw)
            base = norm_domains(ia.get("allow_domains"))
            if base:
                wider = [d for d in mine if not host_on(d, base)]
                if wider:
                    raise OverrideError(
                        "internet_access.allow_domains: %s not on "
                        "policy.yaml's allow_domains. policy.local.yaml can "
                        "only narrow." % ", ".join(wider))
            ia["allow_domains_local"] = mine
            changes.append("internet_access.allow_domains narrowed to %d "
                           "host(s)" % len(mine))
        if lia.get("limits") is not None:
            if not isinstance(lia["limits"], dict):
                raise OverrideError("internet_access.limits must be a mapping")
            limits = ia.setdefault("limits", {})
            for k, v in lia["limits"].items():
                if k not in limits:
                    raise OverrideError("internet_access.limits.%s is not "
                                        "set in policy.yaml" % k)
                if (isinstance(v, bool) or not isinstance(v, (int, float))
                        or v < 0):
                    raise OverrideError("internet_access.limits.%s must be a "
                                        "number >= 0" % k)
                if v > limits[k]:
                    raise OverrideError(
                        "internet_access.limits.%s: %s is above policy.yaml's "
                        "%s. policy.local.yaml can only narrow."
                        % (k, v, limits[k]))
                if v != limits[k]:
                    changes.append("internet_access.limits.%s %s -> %s"
                                   % (k, limits[k], v))
                limits[k] = v
    return out, changes


def load_local(path: str) -> Optional[dict]:
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
    except yaml.YAMLError as exc:
        raise OverrideError("%s: %s" % (path, exc)) from exc
    return {} if data is None else data


def prepare(policy: dict, local_path: str = None) -> Tuple[dict, dict]:
    """
    The policy the router runs with: migrated, then narrowed by the local
    override. Returns (policy, report). Raises OverrideError.
    """
    migrated, notes = migrate(policy)
    report = {"migrated": notes, "local": None, "local_changes": []}
    if local_path:
        local = load_local(local_path)
        if local is not None:
            try:
                migrated, changes = apply_local(migrated, local)
            except OverrideError as exc:
                raise OverrideError("%s: %s" % (local_path, exc)) from exc
            report["local"] = local_path
            report["local_changes"] = changes
    if migrated.get("modes"):
        migrated["modes"] = ordered(migrated["modes"])
    return migrated, report
