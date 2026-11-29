"""
K/V cache compression: what is chosen, what is really in force, and what it
saves.

Three different kinds of number are shown, and never mixed:

  MEASURED    Ollama's own figure for a loaded model's memory (/api/ps),
              recorded together with the cache type the Ollama process was
              started with. A saving is "measured" only when the same model
              at the same context length has been seen under f16 AND under
              the compressed type on this machine. The cache type only
              changes when Ollama restarts, so the two readings are taken at
              different times.
  CALCULATED  The cache size from the model's own dimensions (layers, heads,
              head size - from Ollama's /api/show or the catalog) times the
              context length times the bytes per value of each cache type.
              Exact for f16; for q8_0 / q4_0 it is the storage format's
              size, which Ollama's allocation follows closely.
  ESTIMATE    TurboQuant at 3 bits per value. No Ollama or mainline
              llama.cpp build runs TurboQuant (the llama.cpp request was
              closed in August 2026; only its rotation step was merged, and
              that is what q8_0 / q4_0 use). This row is arithmetic about a
              cache type that is NOT RUNNING, and is labelled so everywhere.

If the dimensions are not known the calculated rows fall back to a size-class
figure and are marked "assumed".
"""

import json
import threading
import urllib.error
import urllib.request

from ai_paladin.bus import metrics
from ai_paladin.nodes import bots, ollama_service
from ai_paladin.router import fit

_lock = threading.Lock()
_seen = None            # {(model, kv_type, ctx): size_bytes}


def _load_seen() -> dict:
    """Earlier readings from metrics.jsonl, so a restart keeps them."""
    seen = {}
    try:
        with open(metrics.SINK, "r", encoding="utf-8") as fh:
            for line in fh:
                if '"kind": "kv"' not in line:
                    continue
                try:
                    r = json.loads(line)
                    seen[(r["model"], r["kv_type"], int(r["ctx"]))] = int(r["size_bytes"])
                except (ValueError, KeyError, TypeError):
                    continue
    except OSError:
        pass
    return seen


def loaded_models():
    """What Ollama has in memory now, or None if it is not answering."""
    def build():
        try:
            with urllib.request.urlopen(bots.ENDPOINT + "/api/ps", timeout=3) as r:
                return json.loads(r.read().decode("utf-8")).get("models", [])
        except (urllib.error.URLError, OSError, ValueError):
            return None
    return bots._cached("ps", 4.0, build)


def observe(models, kv_type: str):
    """Record each loaded model's real memory under the cache type in force."""
    global _seen
    if kv_type not in fit.KV_REAL:
        return
    with _lock:
        if _seen is None:
            _seen = _load_seen()
        for m in models or []:
            ctx = int(m.get("context_length") or 0)
            size = int(m.get("size") or 0)
            name = m.get("name") or m.get("model")
            if not (name and size and ctx):
                continue
            key = (name, kv_type, ctx)
            if _seen.get(key) != size:
                _seen[key] = size
                metrics.record_kv(name, kv_type, ctx, size,
                                  int(m.get("size_vram") or 0))


def measured_saving(name: str, kv_type: str, ctx: int):
    """GB saved against f16 for this model and context, or None if either
    reading has not been taken on this machine."""
    with _lock:
        seen = _seen or {}
        base, now = seen.get((name, "f16", ctx)), seen.get((name, kv_type, ctx))
    if base is None or now is None or kv_type == "f16":
        return None
    return round((base - now) / 1e9, 3)


def state() -> dict:
    st = bots.settings()
    hw_ollama = bots.hardware()["ollama"]
    chosen = st.get("kv_cache", "f16")
    in_force = ollama_service.kv_in_force(hw_ollama)
    loaded = loaded_models()
    observe(loaded, in_force["type"])

    rows = []
    for m in loaded or []:
        name = m.get("name") or m.get("model")
        entry = bots.entry(name) or {"id": name, "weights_gb": (m.get("size") or 0) / 1e9}
        e = bots.enriched(entry)
        ctx = int(m.get("context_length") or 0) or fit.DEFAULT_CTX
        sav = fit.kv_savings(e, ctx)
        users = [b for b in bots.BOTS
                 if bots.same_tag(bots.effective(b)["model"] or "", name)]
        rows.append({
            "model": name, "bots": users, "ctx": ctx,
            "ctx_known": bool(m.get("context_length")),
            "memory_gb": round((m.get("size") or 0) / 1e9, 2),
            "vram_gb": round((m.get("size_vram") or 0) / 1e9, 2),
            "dimensions": sav["source"],          # catalog | ollama | assumed
            "calculated": sav["rows"],
            "measured_saved_gb": measured_saving(name, in_force["type"], ctx),
        })

    def total(kind):
        return round(sum(next(r["saved_gb"] for r in row["calculated"]
                              if r["type"] == kind) for row in rows), 3)

    return {
        "chosen": chosen,
        "in_force": in_force,
        "pending": in_force["type"] in fit.KV_REAL and chosen != in_force["type"],
        "apply": ollama_service.how_to_apply(chosen, hw_ollama),
        "types": [{"id": "f16", "label": "off (f16)", "runs_here": True},
                  {"id": "q8_0", "label": "q8_0 - about half", "runs_here": True},
                  {"id": "q4_0", "label": "q4_0 - about a quarter", "runs_here": True}],
        "ollama_online": loaded is not None,
        "models": rows,
        "saved_now_gb": (total(in_force["type"])
                         if in_force["type"] in fit.KV_REAL else None),
        "saved_now_basis": "calculated",
        "turboquant": {
            "runs_here": False,
            "would_save_gb": total("turbo3"),
            "label": "estimate - TurboQuant is not running",
            "why": "No Ollama or mainline llama.cpp build includes TurboQuant. "
                   "This is the arithmetic for a 3-bit cache, not a measurement.",
        },
    }
