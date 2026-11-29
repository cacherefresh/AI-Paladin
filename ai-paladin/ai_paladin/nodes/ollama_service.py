"""
The Ollama process: is it answering, who started it, and with what settings.

Three situations, and what AI-Paladin can do in each WITHOUT SUDO:

  system service   `ollama.service` exists (the official installer made it).
                   AI-Paladin never starts, stops or reconfigures it - that
                   takes sudo. It reads the service's settings with
                   `systemctl show` and tells the person the one command to
                   run when a setting would have to change.
  ours             No system service, and an `ollama` binary is available
                   (the copy `ai-paladin setup` put under
                   ~/.local/share/ai-paladin/ollama, or one on PATH). If
                   nothing is answering, AI-Paladin starts `ollama serve`
                   itself, as this user, with the settings chosen in the
                   dashboard, and stops it again on exit.
  someone else's   Something is already answering that AI-Paladin did not
                   start (a person ran `ollama serve`). It is used as it is.

K/V CACHE TYPE is a setting of the Ollama PROCESS (OLLAMA_KV_CACHE_TYPE:
f16, q8_0 or q4_0; it needs flash attention). It is global to that process -
every model uses the same type - and it only changes when Ollama restarts.
So `kv_in_force()` reports what the running process was actually started
with, and where that was read from; the dashboard never shows the chosen
setting as if it were already in effect.

Ollama's own network use (pulling models) is outside AI-Paladin's
process-level egress guard, whoever started it.
"""

import atexit
import os
import subprocess
import threading
import time
import urllib.error
import urllib.request

from ai_paladin import paths

ENDPOINT = "http://localhost:11434"
KV_ENV = "OLLAMA_KV_CACHE_TYPE"
KV_TYPES = ("f16", "q8_0", "q4_0")

_lock = threading.Lock()
_ours = {"proc": None, "kv": None, "binary": None, "log": None}


def answering(timeout: float = 2.0) -> bool:
    try:
        urllib.request.urlopen(ENDPOINT + "/api/tags", timeout=timeout).read()
        return True
    except (urllib.error.URLError, OSError):
        return False


def serve_env(kv_cache: str = "f16", base: dict = None) -> dict:
    """The environment `ollama serve` is started with."""
    env = dict(os.environ if base is None else base)
    env["OLLAMA_HOST"] = "127.0.0.1:11434"       # loopback only
    if kv_cache in ("q8_0", "q4_0"):
        env[KV_ENV] = kv_cache
        env["OLLAMA_FLASH_ATTENTION"] = "1"      # the cache types require it
    else:
        env.pop(KV_ENV, None)
    return env


def startable(hw_ollama: dict):
    """
    The binary AI-Paladin may start itself, or None. Never when a system
    service exists: that one is the administrator's, and starting a second
    Ollama beside it would split the model store.
    """
    if hw_ollama.get("service_loaded"):
        return None
    return hw_ollama.get("managed_binary") or hw_ollama.get("binary")


def start(binary: str, kv_cache: str = "f16", wait_s: float = 25.0,
          popen=subprocess.Popen) -> bool:
    """Start `ollama serve` as this user. True once it answers."""
    with _lock:
        if _ours["proc"] is not None and _ours["proc"].poll() is None:
            return True
        os.makedirs(paths.LOG_DIR, exist_ok=True)
        log_path = paths.log_file("ollama.log")
        log = open(log_path, "ab")
        try:
            proc = popen([binary, "serve"], env=serve_env(kv_cache),
                         stdout=log, stderr=subprocess.STDOUT,
                         stdin=subprocess.DEVNULL, start_new_session=True)
        except OSError:
            log.close()
            return False
        _ours.update(proc=proc, kv=kv_cache if kv_cache in KV_TYPES else "f16",
                     binary=binary, log=log_path)
    atexit.register(stop)
    deadline = time.time() + wait_s
    while time.time() < deadline:
        if proc.poll() is not None:
            return False
        if answering(1.0):
            return True
        time.sleep(0.4)
    return False


def stop():
    """Stop the Ollama AI-Paladin started. Never touches any other."""
    with _lock:
        proc, _ours["proc"] = _ours["proc"], None
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()


def ours() -> bool:
    with _lock:
        return _ours["proc"] is not None and _ours["proc"].poll() is None


def restart(kv_cache: str) -> bool:
    """Restart OUR Ollama with a new K/V cache type. False if it is not ours."""
    with _lock:
        binary = _ours["binary"]
    if not ours() or not binary:
        return False
    stop()
    return start(binary, kv_cache)


def _serve_process_env(proc_root: str = "/proc"):
    """
    The environment of a running `ollama serve` this user can read, or None.
    Another user's process (the system service) is not readable; that case
    is answered from `systemctl show` instead.
    """
    try:
        pids = [p for p in os.listdir(proc_root) if p.isdigit()]
    except OSError:
        return None
    for pid in pids:
        base = os.path.join(proc_root, pid)
        try:
            with open(os.path.join(base, "cmdline"), "rb") as fh:
                argv = fh.read().split(b"\0")
            if not (len(argv) >= 2 and os.path.basename(argv[0]) == b"ollama"
                    and argv[1] == b"serve"):
                continue
            with open(os.path.join(base, "environ"), "rb") as fh:
                raw = fh.read().split(b"\0")
        except OSError:
            continue
        env = {}
        for item in raw:
            key, sep, value = item.partition(b"=")
            if sep:
                env[key.decode("utf-8", "replace")] = value.decode("utf-8", "replace")
        return env
    return None


def kv_in_force(hw_ollama: dict, proc_root: str = "/proc") -> dict:
    """
    The K/V cache type the running Ollama was started with.
    {type: f16|q8_0|q4_0|unknown, source: how we know}
    """
    if ours():
        with _lock:
            return {"type": _ours["kv"], "source": "started by AI-Paladin"}
    env = _serve_process_env(proc_root)
    if env is not None:
        kind = env.get(KV_ENV) or "f16"
        return {"type": kind if kind in KV_TYPES else "unknown",
                "source": "read from the running Ollama process"}
    if hw_ollama.get("service_active"):
        kind = (hw_ollama.get("service_env") or {}).get(KV_ENV) or "f16"
        return {"type": kind if kind in KV_TYPES else "unknown",
                "source": "the system service's settings (systemctl show)"}
    return {"type": "unknown",
            "source": "Ollama is not running, or its settings cannot be read"}


def how_to_apply(kv_cache: str, hw_ollama: dict) -> dict:
    """What it takes for a chosen K/V cache type to come into force."""
    if ours():
        return {"automatic": True, "needs_sudo": False,
                "text": "AI-Paladin restarts the Ollama it started; loaded "
                        "models are unloaded and reload on next use."}
    if hw_ollama.get("service_loaded"):
        lines = ["sudo systemctl edit ollama",
                 "#   add under [Service]:"]
        if kv_cache in ("q8_0", "q4_0"):
            lines += ['#   Environment="OLLAMA_KV_CACHE_TYPE=%s"' % kv_cache,
                      '#   Environment="OLLAMA_FLASH_ATTENTION=1"']
        else:
            lines += ["#   (remove any OLLAMA_KV_CACHE_TYPE line)"]
        lines += ["sudo systemctl restart ollama"]
        return {"automatic": False, "needs_sudo": True,
                "text": "Ollama runs as a system service here, so this setting "
                        "is the administrator's. AI-Paladin does not change it. "
                        "A person with sudo runs:",
                "commands": lines}
    return {"automatic": False, "needs_sudo": False,
            "text": "This Ollama was started outside AI-Paladin. Stop it and "
                    "start AI-Paladin again (it will start Ollama with this "
                    "setting), or start it yourself with:",
            "commands": ["OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=%s "
                         "ollama serve" % kv_cache
                         if kv_cache in ("q8_0", "q4_0") else "ollama serve"]}
