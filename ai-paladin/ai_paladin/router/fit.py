"""
Will this model fit on this machine, and which one should each bot use?

    need = weights + K/V cache at the chosen context + overhead

and the result is placed in one tier (docs/ROADMAP.md section 8):

    green   GPU, half or less   fits in VRAM using <= 50% of it
    blue    GPU, full           fits in VRAM, uses > 50%
    amber   split               part VRAM, and <= 50% of RAM for the rest
    purple  RAM, half or less   CPU only, <= 50% of RAM
    orange  heavy               > 50% of RAM, CPU only or split
    red     will not fit        shown disabled, with the reason

Every tier carries a text label; colour is never the only signal.

WHAT IS CALCULATED AND WHAT IS ASSUMED. Weights come from the catalog
(the download size). The K/V cache is calculated from the model's own
dimensions when they are known (catalog `kv_bytes_per_token`, or Ollama's
/api/show), and otherwise from a size-class fallback marked "assumed".
Speed is always an estimate: tokens/s ~= memory bandwidth / bytes read per
token, with an assumed bandwidth unless a measured figure is passed in.

This module decides nothing about what may leave the machine. It is advice
and a resource budget; the gates are in router/dispatch.py.
"""

OVERHEAD_GB = 1.0
SMALL_MODEL_GB = 2.0          # below this, no speed estimate is offered
DEFAULT_CTX = 4096            # Ollama's own default context length

# Bytes per stored K/V value. f16 is exact. q8_0 and q4_0 are Ollama's real
# cache types (block formats: 8.5 and 4.5 bits per value). turbo3 is what a
# 3-bit TurboQuant cache WOULD take - no Ollama or mainline llama.cpp build
# runs it (2026-11), so it is only ever shown as an estimate.
KV_BYTES = {"f16": 2.0, "q8_0": 1.0625, "q4_0": 0.5625, "turbo3": 0.375}
KV_REAL = ("f16", "q8_0", "q4_0")
KV_ESTIMATE_ONLY = ("turbo3",)

# Assumed effective memory bandwidth, GB/s, when nothing was measured here.
# bench/ measured 75 GB/s on a Ryzen AI 9 HX 370 (CPU only); 60 is a
# cautious figure for an unknown desktop CPU.
ASSUMED_BANDWIDTH = {"cpu": 60.0, "gpu": 300.0}

TIERS = {
    "green":  {"label": "GPU, room to spare", "rank": 0},
    "blue":   {"label": "GPU, fills it", "rank": 1},
    "amber":  {"label": "split between GPU and RAM", "rank": 2},
    "purple": {"label": "CPU, room to spare", "rank": 3},
    "orange": {"label": "heavy - takes most of the RAM", "rank": 4},
    "red":    {"label": "will not fit", "rank": 9},
}
# Tiers a recommendation will use without being asked twice, best first.
COMFORTABLE = ("green", "blue", "amber", "purple")


def kv_bytes_per_token(model: dict) -> tuple:
    """(bytes per context token at f16, source)."""
    known = model.get("kv_bytes_per_token")
    if known:
        return float(known), model.get("kv_source", "catalog")
    if "embed" in (model.get("capabilities") or []):
        return 0.0, "calculated"          # embedding models keep no K/V cache
    # Fallback by size class. Marked assumed wherever it is shown.
    params = float(model.get("params_b") or 0)
    if params >= 60:
        return 260_000.0, "assumed"
    if params >= 15:
        return 110_000.0, "assumed"
    if params >= 3:
        return 60_000.0, "assumed"
    return 24_000.0, "assumed"


def kv_from_model_info(info: dict):
    """
    Bytes per context token at f16, from Ollama's /api/show `model_info`.
    None if the dimensions are not all there.

        2 (keys and values) x layers x kv heads x head size x 2 bytes
    """
    arch = info.get("general.architecture")
    if not arch:
        return None
    get = lambda key: info.get("%s.%s" % (arch, key))
    layers = get("block_count")
    heads = get("attention.head_count")
    kv_heads = get("attention.head_count_kv") or heads
    width = get("embedding_length")
    key_len = get("attention.key_length")
    val_len = get("attention.value_length")
    if not (layers and kv_heads):
        return None
    if not (key_len and val_len):
        if not (width and heads):
            return None
        key_len = val_len = width // heads
    return float(layers * kv_heads * (key_len + val_len) * 2)


def kv_gb(model: dict, ctx: int, kv_type: str = "f16") -> tuple:
    per_token, source = kv_bytes_per_token(model)
    scale = KV_BYTES[kv_type] / KV_BYTES["f16"]
    return per_token * ctx * scale / 1e9, source


def need(model: dict, ctx: int = None, kv_type: str = "f16") -> dict:
    ctx = int(ctx or DEFAULT_CTX)
    weights = float(model.get("weights_gb") or 0)
    cache, source = kv_gb(model, ctx, kv_type)
    return {"weights_gb": round(weights, 2),
            "kv_gb": round(cache, 2),
            "kv_source": source,
            "overhead_gb": OVERHEAD_GB,
            "total_gb": round(weights + cache + OVERHEAD_GB, 2),
            "ctx": ctx, "kv_type": kv_type}


def kv_savings(model: dict, ctx: int = None) -> dict:
    """K/V cache size under each cache type, and what each saves against f16."""
    ctx = int(ctx or DEFAULT_CTX)
    base, source = kv_gb(model, ctx, "f16")
    rows = []
    for kind in KV_REAL + KV_ESTIMATE_ONLY:
        size, _ = kv_gb(model, ctx, kind)
        rows.append({"type": kind,
                     "kv_gb": round(size, 3),
                     "saved_gb": round(base - size, 3),
                     "saved_pct": round(100 * (1 - size / base), 1) if base else 0.0,
                     "runs_here": kind in KV_REAL,
                     "basis": "calculated" if source != "assumed" else "assumed"})
    return {"ctx": ctx, "source": source, "rows": rows}


def tier(total_gb: float, ram_gb: float, vram_gb: float, gpu_on: bool) -> dict:
    """Place a memory need on this machine. ram_gb / vram_gb are totals."""
    ram_gb = float(ram_gb or 0)
    vram_gb = float(vram_gb or 0) if gpu_on else 0.0
    if vram_gb and total_gb <= vram_gb:
        tid = "green" if total_gb <= 0.5 * vram_gb else "blue"
        why = "%.1f GB of %.1f GB VRAM" % (total_gb, vram_gb)
    elif vram_gb and total_gb <= vram_gb + ram_gb:
        # The part that spills into system RAM is judged like any RAM use.
        tid = "amber" if total_gb - vram_gb <= 0.5 * ram_gb else "orange"
        why = ("%.1f GB needed: %.1f GB VRAM plus %.1f GB of %.1f GB system RAM"
               % (total_gb, vram_gb, total_gb - vram_gb, ram_gb))
    elif total_gb <= ram_gb:
        tid = "purple" if total_gb <= 0.5 * ram_gb else "orange"
        why = "%.1f GB of %.1f GB RAM" % (total_gb, ram_gb)
    else:
        tid = "red"
        why = ("needs %.1f GB; this machine has %.1f GB RAM%s"
               % (total_gb, ram_gb,
                  (" and %.1f GB VRAM" % vram_gb) if vram_gb else ""))
    return dict(TIERS[tid], id=tid, why=why)


def speed(model: dict, where: str, bandwidth: float = None) -> dict:
    """
    Estimated tokens/s. `where` is 'cpu' or 'gpu'. Always an estimate; a
    mixture-of-experts model reads only its active share of the weights.
    """
    weights = float(model.get("weights_gb") or 0)
    params = float(model.get("params_b") or 0)
    active = float(model.get("active_b") or params or 0)
    if not weights or "embed" in (model.get("capabilities") or []):
        return {"tok_s": None, "basis": "not applicable"}
    if weights < SMALL_MODEL_GB:
        # Bandwidth is not what limits a very small model; the rule would
        # print a number in the hundreds that no machine delivers.
        return {"tok_s": None, "basis": "not estimated for a model this small"}
    read_gb = weights * (active / params) if params else weights
    bw = bandwidth or ASSUMED_BANDWIDTH[where]
    return {"tok_s": round(bw / read_gb, 1),
            "basis": "estimate (%s bandwidth %s GB/s)"
                     % ("measured" if bandwidth else "assumed",
                        ("%g" % bw))}


def assess(model: dict, hw: dict, gpu_on: bool, ctx: int = None,
           kv_type: str = "f16", budget_gb: float = None,
           bandwidth: float = None) -> dict:
    """Everything the picker shows for one model on this machine."""
    n = need(model, ctx, kv_type)
    ram_gb = (hw.get("ram") or {}).get("total_gb") or 0
    vram_gb = hw.get("usable_vram_gb") or 0
    t = tier(n["total_gb"], ram_gb, vram_gb, gpu_on)
    # A split model is paced by its slower, system-RAM part, so only a
    # model wholly in VRAM is estimated at GPU speed.
    on_gpu = t["id"] in ("green", "blue")
    over = budget_gb is not None and n["total_gb"] > float(budget_gb)
    return {"need": n, "tier": t,
            "speed": speed(model, "gpu" if on_gpu else "cpu", bandwidth),
            "over_budget": over,
            "budget_gb": budget_gb,
            "fits": t["id"] != "red" and not over}


def ctx_for_budget(model: dict, budget_gb: float, kv_type: str = "f16",
                   want_ctx: int = None, floor: int = 2048):
    """
    The largest context (a multiple of 1024, at most want_ctx) whose total
    need stays within budget_gb. None if even `floor` does not fit - the
    caller refuses the model rather than run it over budget.
    """
    want = int(want_ctx or DEFAULT_CTX)
    ctx = want
    while ctx >= floor:
        if need(model, ctx, kv_type)["total_gb"] <= budget_gb:
            return ctx
        ctx -= 1024
    return None


def recommend(models: list, role: str, hw: dict, gpu_on: bool,
              allowed=None, kv_type: str = "f16", label: str = None):
    """
    The model a bot should use on this machine.

    The catalog lists models best-first within a role, so the recommendation
    is the first entry for `role` (and carrying `label`, if given) that the
    caller allows and that lands in a comfortable tier. If none does, the
    first that fits at all. None if nothing fits.

    `allowed(model) -> (ok, why)` applies the licence and origin rules; this
    module does not know them.
    """
    fallback = None
    for m in models:
        if role not in (m.get("roles") or []):
            continue
        if label and label not in (m.get("labels") or []):
            continue
        if allowed is not None and not allowed(m)[0]:
            continue
        a = assess(m, hw, gpu_on, kv_type=kv_type)
        if a["tier"]["id"] in COMFORTABLE:
            return dict(model=m, **a)
        if fallback is None and a["tier"]["id"] != "red":
            fallback = dict(model=m, **a)
    return fallback
