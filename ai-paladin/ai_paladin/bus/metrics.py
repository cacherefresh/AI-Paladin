"""
The ledger: what BIG-AI cost us, and what the gate kept home.

Two questions an executive actually asks, tracked from the first prompt:

  1. What are we spending outside?   -> tokens sent to and returned from BIG-AI
  2. What did we keep inside?        -> tasks pinned, terms fired, bytes withheld

Both are derived from records the router already produces, so nothing here
needs new instrumentation in the hot path. Counters are process-lifetime and
also appended to logs/metrics.jsonl so a session survives a restart for audit.
"""

import json
import os
import threading
from datetime import datetime, timezone

from ai_paladin.paths import log_file
SINK = log_file("metrics.jsonl")

_lock = threading.Lock()

_M = {
    # ---- intellectual property protection -----------------------------
    "tasks_total": 0,
    "tasks_pinned": 0,          # invariant fired: protected IP, on-prem, locked
    "tasks_local": 0,           # ran on-prem for any reason
    "tasks_escalated": 0,       # actually went to BIG-AI
    "tasks_sealed": 0,          # decided under a sealed posture (no egress path)
    "egress_denied": 0,         # human refused at the gate
    "egress_blocked": 0,        # policy refused (e.g. outbound net)
    "terms_fired": 0,           # total protected-term hits
    "unique_terms": [],         # which distinct terms have ever fired
    "bytes_withheld_by_gate": 0,      # would have left, but the task was pinned
    "bytes_withheld_by_minimisation": 0,  # cut from staged files before sending
    "bytes_withheld_by_denial": 0,    # staged, then refused by a human
    # Kept separate from the gate figure on purpose. "The rules engine caught
    # protected IP" and "the posture had no exit for anything" are different
    # claims, and folding the second into the first would flatter the first.
    "bytes_withheld_by_posture": 0,
    "bytes_egressed": 0,        # actually left the network
    "web_requests": 0,          # on-prem model's own internet requests
    "web_writes": 0,            # of which POST (readwrite mode only)
    "web_bytes_out": 0,         # request bytes those sent - also in bytes_egressed
    # Model downloads a person confirmed. Inbound bytes, so not "egressed",
    # but they are the router causing traffic, and are counted.
    "model_pulls": 0,
    "model_pulls_failed": 0,
    "model_bytes_downloaded": 0,
    # The vulnerability scan asking OSV.dev about package versions. The
    # names and versions it sends are egress, and are counted as such.
    "vuln_queries": 0,
    "vuln_bytes_out": 0,

    # ---- BIG-AI consumption -------------------------------------------
    "bigai_calls": 0,
    "bigai_tokens_in": 0,
    "bigai_tokens_out": 0,
    "bigai_seconds": 0.0,
    "bigai_estimated": True,    # true while the leg is simulated

    # ---- on-prem work done instead -------------------------------------
    "onprem_calls": 0,
    "onprem_tokens_in": 0,
    "onprem_tokens_out": 0,
    "onprem_seconds": 0.0,

    "started_at": datetime.now(timezone.utc).isoformat(),
}


def _append(record):
    try:
        os.makedirs(os.path.dirname(SINK), exist_ok=True)
        with open(SINK, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")
    except OSError:
        pass


def record_decision(decision: dict):
    """Called once per routing decision, before anything executes."""
    matched = decision.get("classification", {}).get("matched")
    sealed = decision.get("sealed")
    with _lock:
        _M["tasks_total"] += 1
        if sealed:
            _M["tasks_sealed"] += 1
        if decision.get("locked") and matched:
            # The gate fired: this would have been withheld in ANY posture.
            _M["tasks_pinned"] += 1
            _M["bytes_withheld_by_gate"] += decision.get("withheld_bytes", 0)
            matches = decision.get("classification", {}).get("matches", [])
            _M["terms_fired"] += len(matches)
            for m in matches:
                if m["term"] not in _M["unique_terms"]:
                    _M["unique_terms"].append(m["term"])
        elif sealed:
            # Clean traffic that a permissive posture would have let out.
            # Credit it to the posture, never to the rules engine.
            _M["bytes_withheld_by_posture"] += decision.get("withheld_bytes", 0)
    _append({"ts": datetime.now(timezone.utc).isoformat(), "kind": "decision",
             "task_id": decision.get("task_id"), "target": decision.get("target"),
             "locked": decision.get("locked"), "sealed": bool(sealed),
             "posture": decision.get("posture", ""),
             "withheld_bytes": decision.get("withheld_bytes", 0)})


def record_egress(staged: dict, approved: bool, task_id: str = ""):
    """Called when a human resolves the egress gate."""
    total = staged.get("total_bytes", 0)
    saved = sum(max(0, f.get("full_bytes", 0) - f.get("bytes", 0))
                for f in staged.get("files", []))
    with _lock:
        if approved:
            _M["tasks_escalated"] += 1
            _M["bytes_egressed"] += total
            _M["bytes_withheld_by_minimisation"] += saved
        else:
            _M["egress_denied"] += 1
            _M["bytes_withheld_by_denial"] += total
    _append({"ts": datetime.now(timezone.utc).isoformat(), "kind": "egress",
             "task_id": task_id, "approved": approved, "bytes": total,
             "minimised_away": saved})


def record_web(method: str, bytes_out: int, task_id: str = "", host: str = ""):
    """
    One request the on-prem model made to the internet (nodes/web_tools.py).
    Its outbound bytes - URL, headers we set, body - are egress and are
    counted as such. Downloaded bytes are not: inbound is not disclosure.
    """
    with _lock:
        _M["web_requests"] += 1
        if method != "GET":
            _M["web_writes"] += 1
        _M["web_bytes_out"] += int(bytes_out)
        _M["bytes_egressed"] += int(bytes_out)
    _append({"ts": datetime.now(timezone.utc).isoformat(), "kind": "web",
             "task_id": task_id, "method": method, "host": host,
             "bytes": int(bytes_out)})


def record_pull(model: str, outcome: str, size_gb: float = 0.0,
                bytes_in: int = 0, error: str = ""):
    """A confirmed model download: 'started', 'finished' or 'failed'."""
    with _lock:
        if outcome == "finished":
            _M["model_pulls"] += 1
            _M["model_bytes_downloaded"] += int(bytes_in)
        elif outcome == "failed":
            _M["model_pulls_failed"] += 1
    rec = {"ts": datetime.now(timezone.utc).isoformat(), "kind": "model_pull",
           "model": model, "outcome": outcome}
    if size_gb:
        rec["size_gb"] = size_gb
    if bytes_in:
        rec["bytes"] = int(bytes_in)
    if error:
        rec["error"] = error
    _append(rec)


def record_scan(queries: int, bytes_out: int):
    """Package versions the vulnerability scan asked OSV.dev about, and the
    request bytes that carried them (names, versions, ecosystems). Outbound,
    so counted in bytes_egressed."""
    if not queries and not bytes_out:
        return
    with _lock:
        _M["vuln_queries"] += int(queries)
        _M["vuln_bytes_out"] += int(bytes_out)
        _M["bytes_egressed"] += int(bytes_out)
    _append({"ts": datetime.now(timezone.utc).isoformat(), "kind": "vuln_scan",
             "queries": int(queries), "bytes": int(bytes_out),
             "host": "api.osv.dev"})


def record_kv(model: str, kv_type: str, ctx: int, size_bytes: int,
              size_vram: int = 0):
    """
    A loaded model's real memory, as Ollama reports it, under the K/V cache
    type its process was started with. Appended only when the figure for
    (model, type, context) changes. ai_paladin/server/kvstats.py reads these
    back to show a measured saving.
    """
    _append({"ts": datetime.now(timezone.utc).isoformat(), "kind": "kv",
             "model": model, "kv_type": kv_type, "ctx": int(ctx),
             "size_bytes": int(size_bytes), "size_vram": int(size_vram)})


def files() -> list:
    """The audit files on disk, for the Metrics menu."""
    out = []
    for name, what in (("metrics.jsonl", "routing decisions, token use, "
                        "egress, web calls, model downloads, K/V readings"),
                       ("events.jsonl", "everything the console shows"),
                       ("notifications.jsonl", "the notification screen"),
                       ("hooks.jsonl", "Claude Code hook decisions"),
                       ("packages.jsonl", "the package log: installs asked "
                        "for through AI work, and AI-Paladin's own downloads"),
                       ("vulns.json", "the vulnerability scan's last answers, "
                        "the records, and what a person accepted"),
                       ("ollama.log", "the Ollama AI-Paladin started itself")):
        path = log_file(name)
        try:
            st = os.stat(path)
            out.append({"name": name, "path": path, "what": what,
                        "exists": True, "bytes": st.st_size,
                        "modified": datetime.fromtimestamp(
                            st.st_mtime, timezone.utc).isoformat()})
        except OSError:
            out.append({"name": name, "path": path, "what": what,
                        "exists": False, "bytes": 0, "modified": None})
    return out


def record_block():
    with _lock:
        _M["egress_blocked"] += 1


def record_usage(source: str, tokens_in: int, tokens_out: int, seconds: float,
                 estimated: bool = False):
    """Called once per completed model call, from the done event."""
    p = "bigai" if source == "bigai" else "onprem"
    with _lock:
        _M[p + "_calls"] += 1
        _M[p + "_tokens_in"] += int(tokens_in or 0)
        _M[p + "_tokens_out"] += int(tokens_out or 0)
        _M[p + "_seconds"] += float(seconds or 0)
        if p == "onprem":
            _M["tasks_local"] += 1
        if p == "bigai":
            _M["bigai_estimated"] = estimated
    _append({"ts": datetime.now(timezone.utc).isoformat(), "kind": "usage",
             "source": source, "tokens_in": tokens_in, "tokens_out": tokens_out,
             "seconds": seconds, "estimated": estimated})


def snapshot(pricing: dict = None) -> dict:
    """Current ledger, plus derived figures the UI and the deck both use."""
    with _lock:
        m = dict(_M)
        m["unique_terms"] = list(_M["unique_terms"])

    m["unique_term_count"] = len(m["unique_terms"])
    m["bytes_withheld_total"] = (m["bytes_withheld_by_gate"]
                                 + m["bytes_withheld_by_minimisation"]
                                 + m["bytes_withheld_by_denial"]
                                 + m["bytes_withheld_by_posture"])

    # Share of everything that could have left which actually did.
    exposed = m["bytes_egressed"] + m["bytes_withheld_total"]
    m["containment_pct"] = round(100.0 * m["bytes_withheld_total"] / exposed, 1) \
        if exposed else 100.0

    m["bigai_tokens_total"] = m["bigai_tokens_in"] + m["bigai_tokens_out"]
    m["onprem_tokens_total"] = m["onprem_tokens_in"] + m["onprem_tokens_out"]
    total_tok = m["bigai_tokens_total"] + m["onprem_tokens_total"]
    m["local_token_share_pct"] = round(100.0 * m["onprem_tokens_total"] / total_tok, 1) \
        if total_tok else 0.0

    # Cost is computed from a rate the operator sets in policy.yaml. We do not
    # ship a vendor price list; an unset rate yields null, not a guess.
    pricing = pricing or {}
    rin, rout = pricing.get("price_per_mtok_in"), pricing.get("price_per_mtok_out")
    if rin is not None and rout is not None:
        m["bigai_cost_usd"] = round(m["bigai_tokens_in"] / 1e6 * float(rin)
                                    + m["bigai_tokens_out"] / 1e6 * float(rout), 4)
        # What the locally-handled tokens would have cost at the same rate.
        m["avoided_cost_usd"] = round(m["onprem_tokens_in"] / 1e6 * float(rin)
                                      + m["onprem_tokens_out"] / 1e6 * float(rout), 4)
        m["pricing_configured"] = True
    else:
        m["bigai_cost_usd"] = None
        m["avoided_cost_usd"] = None
        m["pricing_configured"] = False
    return m
