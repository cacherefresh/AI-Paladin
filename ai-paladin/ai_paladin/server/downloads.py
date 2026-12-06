"""
Downloading a model, on a person's say-so.

Through v0.3 the rule was "the server never downloads a model". From v0.4
it is: NEVER UNASKED. A download happens only when

  - a person asks for one named model in the dashboard, and
  - the request echoes a single-use confirmation the server issued for that
    exact model (api_guard.CONFIRMATIONS), after the person was shown its
    size and where it comes from, and
  - the off-grid posture is not armed, and
  - the model passes the same licence and origin rules as selecting it.

SOVEREIGN ALLOWS IT (decision, Rob, 2026-11-30: "The setup should not block
things."). Sovereign blocks BIG-AI and limits the on-device model's web
access to an allowlist; it does not stop a person fetching Ollama or a
model, with the same confirmation, audit line and package-log line. Only
off-grid (loopback only) refuses.

Nothing here runs at start-up, on a timer, or because a model is missing.

WHO REACHES THE INTERNET. The router asks the local Ollama (loopback) to
pull; Ollama makes the outbound connection to its registry. That traffic is
outside the router's process-level egress guard, which is why the posture
is checked here in code, before Ollama is asked. A person running
`ollama pull` in a terminal is not stopped by any of this.

Every request, refusal, completion and failure is written to the audit log
(topic models.download) and to metrics.jsonl. A confirmed download is also
written to the package log (packages.jsonl): `accepted` when it starts, then
`installed` or `failed`, in every posture that allows it.
"""

import json
import threading
import time
import urllib.error
import urllib.request

from ai_paladin.bus import metrics, packages
from ai_paladin.bus import notifications as bus
from ai_paladin.nodes import bots
from ai_paladin.router import fit
from ai_paladin.security import egress_guard
from ai_paladin.server import api_guard

SOURCE = "the Ollama registry (registry.ollama.ai), fetched by your local Ollama"
SPARE_DISK_GB = 2.0

_lock = threading.Lock()
_pulls = {}


def state() -> list:
    with _lock:
        return [dict(p) for p in _pulls.values()]


def _refuse(kind, tag, why, actor, severity="warning"):
    bus.notify("models.download", "Model download refused",
               "%s was not downloaded: %s. Asked by %s." % (tag, why, actor),
               severity=severity, actor=actor, model=tag)
    raise kind(why)


def request(data: dict, actor: str, start=True) -> dict:
    """
    Ask for one model to be downloaded. Raises ValueError, PermissionError
    or api_guard.ConfirmationRequired; returns the new pull's state.
    """
    tag = str(data.get("model") or "").strip()
    m = bots.entry(tag)
    if m is None:
        raise ValueError("model %r is not in the catalog. Add it under "
                         "Settings > Add a model first." % tag)
    tag = m["id"]
    if egress_guard.is_sealed():
        _refuse(PermissionError, tag,
                "the off-grid posture is armed - nothing may be fetched "
                "from outside this machine", actor, "critical")
    if not m.get("license_ok"):
        _refuse(ValueError, tag, "licence %s is not on the catalog's allowlist"
                % m.get("license"), actor)
    if not m.get("origin_ok"):
        _refuse(ValueError, tag, m.get("origin_why"), actor)
    names = bots.installed()
    if names is None:
        raise ValueError("Ollama is not answering. Start it, or run: "
                         "ai-paladin setup")
    if bots.is_installed(tag, names):
        raise ValueError("%s is already downloaded" % tag)
    with _lock:
        if tag in _pulls and not _pulls[tag]["done"]:
            raise ValueError("%s is already downloading" % tag)
    hw = bots.hardware()
    a = fit.assess(bots.enriched(m), hw, bots.gpu_on())
    if a["tier"]["id"] == "red":
        _refuse(ValueError, tag, "it will not fit on this machine (%s)"
                % a["tier"]["why"], actor)
    size = float(m.get("weights_gb") or 0)
    free = (hw.get("disk") or {}).get("free_gb")
    if free is not None and size + SPARE_DISK_GB > free:
        _refuse(ValueError, tag, "it needs %.1f GB and %.1f GB is free at %s"
                % (size, free, hw["disk"]["path"]), actor)

    change = json.dumps({"pull": tag}, sort_keys=True)
    if not api_guard.CONFIRMATIONS.consume(data.get("confirm"), change):
        raise api_guard.ConfirmationRequired(
            "This downloads %s (%.1f GB) from %s."
            % (m.get("name", tag), size, SOURCE),
            api_guard.CONFIRMATIONS.issue(change))

    pull = {"model": tag, "name": m.get("name", tag), "size_gb": size,
            "status": "starting", "completed": 0, "total": 0,
            "started": time.time(), "done": False, "ok": None, "error": ""}
    with _lock:
        _pulls[tag] = pull
    bus.notify("models.download", "Model download started",
               "%s (%.1f GB) from %s. Confirmed by %s."
               % (tag, size, SOURCE, actor),
               severity="warning", actor=actor, model=tag, size_gb=size)
    metrics.record_pull(tag, "started", size_gb=size)
    packages.record("setup", "setup:model", "ollama-model", tag,
                    command="ollama pull " + tag, outcome="accepted",
                    actor=actor)
    if start:
        threading.Thread(target=run, args=(tag,), daemon=True).start()
    return dict(pull)


def _update(tag, **fields):
    with _lock:
        if tag in _pulls:
            _pulls[tag].update(fields)
            snap = dict(_pulls[tag])
        else:
            snap = None
    if snap:
        bus.emit("pull", model=tag, status=snap["status"],
                 completed=snap["completed"], total=snap["total"],
                 done=snap["done"], ok=snap["ok"], error=snap["error"])


def _stream(tag):
    """Yield Ollama's progress records for a pull."""
    req = urllib.request.Request(
        bots.ENDPOINT + "/api/pull",
        data=json.dumps({"model": tag, "stream": True}).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=3600) as r:
        for line in r:
            line = line.strip()
            if line:
                yield json.loads(line.decode("utf-8"))


def run(tag: str, stream=_stream):
    layers = {}
    last = 0.0
    ok, error = False, ""
    try:
        for rec in stream(tag):
            if rec.get("error"):
                error = str(rec["error"])
                break
            if rec.get("digest") and rec.get("total"):
                layers[rec["digest"]] = (rec.get("completed") or 0, rec["total"])
            if rec.get("status") == "success":
                ok = True
            now = time.time()
            if now - last > 0.5 or ok:
                last = now
                _update(tag, status=rec.get("status", ""),
                        completed=sum(c for c, _ in layers.values()),
                        total=sum(t for _, t in layers.values()))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        error = str(exc)
    if not ok and not error:
        error = "the download ended without Ollama reporting success"
    bots.forget("installed")
    total = sum(t for _, t in layers.values())
    _update(tag, status="downloaded" if ok else "failed", done=True, ok=ok,
            error=error, completed=total if ok else sum(c for c, _ in layers.values()),
            total=total)
    metrics.record_pull(tag, "finished" if ok else "failed", bytes_in=total,
                        error=error)
    packages.record("setup", "setup:model", "ollama-model", tag,
                    command="ollama pull " + tag,
                    outcome="installed" if ok else "failed", reason=error)
    if ok:
        bus.notify("models.download", "Model downloaded",
                   "%s is ready to select (%.1f GB received)."
                   % (tag, total / 1e9), severity="info", model=tag)
    else:
        bus.notify("models.download", "Model download failed",
                   "%s: %s" % (tag, error), severity="warning", model=tag)
