"""
The model-origin rule ("American only").

A gate, enforced in code: while it is on, the router refuses to select, run
or download a model whose catalog `origin` is not on the allowed list. It is
applied in four places - model selection, boot, the worker just before a
run, and the download endpoint - by calling `allowed()` here.

    router/policy.yaml
      model_origin:
        restrict: true        # the default this file ships with
        allow: [US]
        lock: false           # true: the dashboard cannot switch it off

A policy.yaml with no model_origin section is treated as restrict: true,
allow: [US]. An older replacement policy file therefore cannot switch the
rule off by simply not mentioning it.

A person may switch it off from the dashboard (unless locked). That needs a
server-issued confirmation, is written to the audit log, and is reported at
every boot as WEAKENED for as long as it stays off.

LIMIT, stated plainly: this checks a label. `origin` is the country of the
vendor that released the model, as recorded in models/catalog.yaml, or as
declared by whoever added a custom model. Nothing here verifies where a file
of weights actually came from, who trained it, or what it was trained on.
"""

DEFAULT_ALLOW = ("US",)


def rule(policy: dict, override: dict = None) -> dict:
    """
    The rule in force. `override` is this machine's saved dashboard choice
    (local_models.yaml `model_origin`); it is ignored when policy locks the
    rule.
    """
    section = (policy or {}).get("model_origin")
    if not isinstance(section, dict):
        section = {}
    allow = section.get("allow")
    if not isinstance(allow, list) or not allow:
        allow = list(DEFAULT_ALLOW)
    allow = [str(a).strip() for a in allow if str(a).strip()]
    policy_restrict = section.get("restrict", True) is not False
    lock = bool(section.get("lock"))
    restrict, source = policy_restrict, "policy.yaml"
    if (not lock and isinstance(override, dict)
            and isinstance(override.get("restrict"), bool)
            and override["restrict"] != policy_restrict):
        restrict, source = override["restrict"], "dashboard"
    return {"restrict": restrict, "allow": allow, "lock": lock,
            "policy_restrict": policy_restrict, "source": source,
            # Off while the shipped policy says on: protection was lowered.
            "weakened": policy_restrict and not restrict}


def allowed(model: dict, active: dict) -> tuple:
    """(ok, why). `active` is what rule() returned."""
    if not active.get("restrict"):
        return True, ""
    origin = str((model or {}).get("origin") or "").strip()
    if origin in active["allow"]:
        return True, ""
    listed = ", ".join(active["allow"])
    if not origin:
        return False, ("no origin is recorded for this model, and only %s "
                       "models are allowed" % listed)
    return False, ("vendor origin is %s, and only %s models are allowed"
                   % (origin, listed))


def describe(active: dict) -> str:
    if not active.get("restrict"):
        return "any vendor origin is allowed"
    return ("only models whose catalog origin is %s (a recorded label, not a "
            "check of where the weights came from)" % ", ".join(active["allow"]))
