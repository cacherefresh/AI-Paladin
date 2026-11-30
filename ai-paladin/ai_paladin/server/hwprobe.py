"""
What this machine has: cores, RAM, GPUs, free disk, and how Ollama is set up.

Standard library only. Linux only. Read-only: nothing here changes the
machine, and nothing here needs sudo.

Every value carries a `source`:

  detected   read from the kernel or from a tool's output on this machine
  assumed    a fallback or a judgement (for example "under 4 GB of VRAM is
             an integrated GPU"). Shown as such in the dashboard.

Nothing is guessed silently. A probe that cannot read a value returns None
for it with source "assumed" and a `note` saying why.

LIMITS: GPU memory comes from sysfs (amdgpu, i915/xe expose totals there) or
from nvidia-smi. A GPU whose driver exposes neither is listed with no memory
figure and is not used by the fit calculation. The NPU is reported if
present, and never counted: Ollama cannot use it.
"""

import os
import re
import shutil
import subprocess

GIB = 1024 ** 3
PCI_VENDORS = {"0x10de": "NVIDIA", "0x1002": "AMD", "0x8086": "Intel"}
# Under this much dedicated memory an AMD/Intel device is treated as an
# integrated GPU (its "VRAM" is a carve-out of system RAM). A judgement, so
# the result is marked assumed.
INTEGRATED_BELOW_GIB = 4.0
SERVICE_KEYS = ("OLLAMA_KV_CACHE_TYPE", "OLLAMA_FLASH_ATTENTION",
                "OLLAMA_MAX_LOADED_MODELS", "OLLAMA_NUM_PARALLEL",
                "OLLAMA_IGPU_ENABLE", "OLLAMA_MODELS", "OLLAMA_HOST")


class System:
    """The machine, behind one small interface so tests can stand in for it."""

    def read(self, path: str):
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                return fh.read()
        except OSError:
            return None

    def listdir(self, path: str):
        try:
            return sorted(os.listdir(path))
        except OSError:
            return []

    def exists(self, path: str) -> bool:
        return os.path.exists(path)

    def which(self, name: str):
        return shutil.which(name)

    def run(self, argv, timeout: float = 4.0):
        """Output of a read-only command, or None if it is missing or fails."""
        try:
            out = subprocess.run(argv, capture_output=True, text=True,
                                 timeout=timeout, check=False)
        except (OSError, subprocess.SubprocessError):
            return None
        return out.stdout if out.returncode == 0 else None

    def disk_free(self, path: str):
        try:
            return shutil.disk_usage(path).free
        except OSError:
            return None

    def affinity(self):
        try:
            return len(os.sched_getaffinity(0))
        except (AttributeError, OSError):
            return os.cpu_count()

    def home(self) -> str:
        return os.path.expanduser("~")


def _gib(n) -> float:
    return round(n / GIB, 1)


def cpu(sys_: System) -> dict:
    text = sys_.read("/proc/cpuinfo") or ""
    model = re.search(r"^model name\s*:\s*(.+)$", text, re.M)
    threads = len(re.findall(r"^processor\s*:", text, re.M))
    # physical cores: distinct (physical id, core id) pairs
    pairs = set()
    for block in text.split("\n\n"):
        pid = re.search(r"^physical id\s*:\s*(\d+)", block, re.M)
        cid = re.search(r"^core id\s*:\s*(\d+)", block, re.M)
        if pid and cid:
            pairs.add((pid.group(1), cid.group(1)))
    usable = sys_.affinity()
    if not threads:
        return {"model": None, "threads": usable, "cores": None,
                "usable_threads": usable, "source": "assumed",
                "note": "/proc/cpuinfo could not be read"}
    return {"model": model.group(1).strip() if model else None,
            "threads": threads,
            "cores": len(pairs) or None,
            "usable_threads": usable or threads,
            "source": "detected"}


def ram(sys_: System) -> dict:
    text = sys_.read("/proc/meminfo") or ""
    total = re.search(r"^MemTotal:\s*(\d+)\s*kB", text, re.M)
    avail = re.search(r"^MemAvailable:\s*(\d+)\s*kB", text, re.M)
    if not total:
        return {"total_gb": None, "available_gb": None, "source": "assumed",
                "note": "/proc/meminfo could not be read"}
    return {"total_gb": _gib(int(total.group(1)) * 1024),
            "available_gb": _gib(int(avail.group(1)) * 1024) if avail else None,
            "source": "detected"}


def _nvidia(sys_: System) -> list:
    if not sys_.which("nvidia-smi"):
        return []
    out = sys_.run(["nvidia-smi",
                    "--query-gpu=name,memory.total,memory.used",
                    "--format=csv,noheader,nounits"])
    if out is None:
        # the tool is there and the driver is not answering
        return [{"name": "NVIDIA GPU", "vendor": "NVIDIA", "kind": "discrete",
                 "vram_total_gb": None, "vram_used_gb": None,
                 "source": "assumed",
                 "note": "nvidia-smi is installed but returned an error - "
                         "the driver may not be loaded"}]
    gpus = []
    for line in out.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 3:
            continue
        try:
            total, used = float(parts[1]), float(parts[2])
        except ValueError:
            continue
        gpus.append({"name": parts[0], "vendor": "NVIDIA", "kind": "discrete",
                     "vram_total_gb": round(total / 1024, 1),
                     "vram_used_gb": round(used / 1024, 1),
                     "source": "detected"})
    return gpus


def _sysfs_gpus(sys_: System) -> list:
    gpus = []
    for entry in sys_.listdir("/sys/class/drm"):
        if not re.fullmatch(r"card\d+", entry):
            continue
        dev = "/sys/class/drm/%s/device" % entry
        vendor_id = (sys_.read(dev + "/vendor") or "").strip().lower()
        vendor = PCI_VENDORS.get(vendor_id)
        if vendor is None or vendor == "NVIDIA":
            continue                      # NVIDIA is read from nvidia-smi
        device_id = (sys_.read(dev + "/device") or "").strip().lower()
        total = sys_.read(dev + "/mem_info_vram_total")
        used = sys_.read(dev + "/mem_info_vram_used")
        shared = sys_.read(dev + "/mem_info_gtt_total")
        gpu = {"name": "%s GPU %s:%s" % (vendor, vendor_id[2:], device_id[2:]),
               "vendor": vendor, "card": entry}
        try:
            total_gb = int(total) / GIB
        except (TypeError, ValueError):
            gpu.update(kind="unknown", vram_total_gb=None, vram_used_gb=None,
                       source="assumed",
                       note="the driver does not report its memory")
            gpus.append(gpu)
            continue
        gpu["vram_total_gb"] = round(total_gb, 1)
        try:
            gpu["vram_used_gb"] = _gib(int(used))
        except (TypeError, ValueError):
            gpu["vram_used_gb"] = None
        try:
            gpu["shared_gb"] = _gib(int(shared))
        except (TypeError, ValueError):
            pass
        if total_gb < INTEGRATED_BELOW_GIB:
            gpu.update(kind="integrated", source="assumed",
                       note="under %d GB of dedicated memory, so treated as "
                            "an integrated GPU sharing system RAM"
                            % INTEGRATED_BELOW_GIB)
        else:
            gpu.update(kind="discrete", source="detected")
        gpus.append(gpu)
    return gpus


def gpus(sys_: System) -> list:
    return _nvidia(sys_) + _sysfs_gpus(sys_)


def usable_vram_gb(gpu_list) -> float:
    """
    VRAM the fit calculation may plan on: the largest single discrete GPU
    with a known size. Ollama can spread a model over several cards; planning
    on one is the cautious figure.
    """
    sizes = [g["vram_total_gb"] for g in gpu_list
             if g.get("kind") == "discrete" and g.get("vram_total_gb")]
    return max(sizes) if sizes else 0.0


def npu(sys_: System) -> dict:
    present = bool(sys_.listdir("/dev/accel"))
    return {"present": present,
            "note": ("An NPU is present. Ollama cannot use it, so it is not "
                     "counted.") if present else ""}


def _service_env(sys_: System) -> dict:
    """The system service's Environment=, without sudo. {} if not readable."""
    out = sys_.run(["systemctl", "show", "ollama", "-p", "Environment",
                    "-p", "ActiveState", "-p", "LoadState"])
    info = {"loaded": False, "active": False, "env": {}}
    if not out:
        return info
    for line in out.splitlines():
        key, _, value = line.partition("=")
        if key == "LoadState":
            info["loaded"] = value.strip() == "loaded"
        elif key == "ActiveState":
            info["active"] = value.strip() == "active"
        elif key == "Environment":
            for pair in value.split():
                k, _, v = pair.partition("=")
                if k in SERVICE_KEYS:
                    info["env"][k] = v
    return info


def managed_ollama_dir(sys_: System) -> str:
    """Where `ai-paladin setup` puts a user-level Ollama. No sudo needed."""
    data = os.environ.get("XDG_DATA_HOME") or os.path.join(
        sys_.home(), ".local", "share")
    return os.path.join(data, "ai-paladin", "ollama")


def managed_ollama_binary(sys_: System):
    path = os.path.join(managed_ollama_dir(sys_), "bin", "ollama")
    return path if sys_.exists(path) else None


def ollama(sys_: System, answering=None) -> dict:
    """
    How Ollama is installed here.

    mode:
      system-service  a systemd unit named ollama exists. Its settings can
                      only be changed with sudo.
      managed         the user-level copy `ai-paladin setup` installed.
                      AI-Paladin starts it itself and sets its options.
      user            an `ollama` binary on PATH with no system service.
      none            not installed.
    """
    service = _service_env(sys_)
    managed = managed_ollama_binary(sys_)
    on_path = sys_.which("ollama")
    if service["loaded"]:
        mode = "system-service"
    elif managed:
        mode = "managed"
    elif on_path:
        mode = "user"
    else:
        mode = "none"
    models_dir = service["env"].get("OLLAMA_MODELS")
    if not models_dir:
        models_dir = ("/usr/share/ollama/.ollama/models"
                      if mode == "system-service"
                      and sys_.exists("/usr/share/ollama/.ollama/models")
                      else os.path.join(sys_.home(), ".ollama", "models"))
    return {"mode": mode,
            "binary": managed if mode == "managed" else (on_path or managed),
            "managed_binary": managed,
            "service_loaded": service["loaded"],
            "service_active": service["active"],
            "service_env": service["env"],
            "needs_sudo_to_configure": mode == "system-service",
            "models_dir": models_dir,
            "answering": answering,
            "source": "detected"}


def disk(sys_: System, models_dir: str) -> dict:
    path = models_dir
    while path and not sys_.exists(path):
        parent = os.path.dirname(path)
        if parent == path:
            break
        path = parent
    free = sys_.disk_free(path or "/")
    if free is None:
        return {"path": models_dir, "free_gb": None, "source": "assumed",
                "note": "free space could not be read"}
    return {"path": models_dir, "free_gb": _gib(free), "source": "detected"}


def probe(sys_: System = None, answering=None) -> dict:
    sys_ = sys_ or System()
    gpu_list = gpus(sys_)
    oll = ollama(sys_, answering)
    return {"cpu": cpu(sys_),
            "ram": ram(sys_),
            "gpus": gpu_list,
            "usable_vram_gb": usable_vram_gb(gpu_list),
            "npu": npu(sys_),
            "ollama": oll,
            "disk": disk(sys_, oll["models_dir"])}


def summary_lines(hw: dict) -> list:
    """Plain-text report, for `ai-paladin setup` and the boot banner."""
    c, r = hw["cpu"], hw["ram"]
    lines = ["CPU     %s - %s cores, %s threads (%s)"
             % (c.get("model") or "unknown", c.get("cores") or "?",
                c.get("threads") or "?", c["source"]),
             "RAM     %s GB total, %s GB available (%s)"
             % (r.get("total_gb") or "?", r.get("available_gb") or "?",
                r["source"])]
    if not hw["gpus"]:
        lines.append("GPU     none found - models will run on the CPU")
    for g in hw["gpus"]:
        size = ("%s GB" % g["vram_total_gb"]) if g.get("vram_total_gb") else "size unknown"
        lines.append("GPU     %s - %s, %s (%s)%s"
                     % (g["name"], g.get("kind", "unknown"), size, g["source"],
                        " - " + g["note"] if g.get("note") else ""))
    if hw["npu"]["present"]:
        lines.append("NPU     present, not used (Ollama cannot use it)")
    d = hw["disk"]
    lines.append("Disk    %s GB free at %s (%s)"
                 % (d.get("free_gb") if d.get("free_gb") is not None else "?",
                    d["path"], d["source"]))
    o = hw["ollama"]
    lines.append("Ollama  %s%s" % (
        {"system-service": "installed as a system service",
         "managed": "installed for this user by ai-paladin setup",
         "user": "installed (%s)" % o.get("binary"),
         "none": "NOT INSTALLED - run: ai-paladin setup"}[o["mode"]],
        "" if o["answering"] is None
        else (", answering" if o["answering"] else ", not running")))
    return lines
