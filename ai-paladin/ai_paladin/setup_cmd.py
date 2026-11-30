"""
`ai-paladin setup` - get from "pip install" to a working router.

    ai-paladin setup             look at this machine, recommend a model for
                                 each bot, install Ollama if it is missing,
                                 download the models you agree to
    ai-paladin setup --dry-run   say what it would do; download nothing
    ai-paladin setup --yes       answer yes to every question
    ai-paladin doctor            the hardware and Ollama report only

WHAT IT WILL AND WILL NOT DO

  - `pip install ai-paladin` downloads nothing but the package. Ollama and
    the models are only ever fetched here, by a person, one yes/no at a
    time, each naming the URL (or model) and its size first.
  - It never uses sudo. A missing Ollama is installed for THIS USER, under
    ~/.local/share/ai-paladin/ollama, from the official release archive.
    Where a system-wide install or a system service is involved, it prints
    the command for an administrator and stops there.
  - Nothing is downloaded when policy.yaml pins the node to the off-grid
    or sovereign posture.
  - The checksum it verifies comes from the same publisher as the archive:
    it shows the download is complete and matches what was published. It is
    not a signature, and it does not prove who published it.

Standard library only. Linux only.
"""

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

RELEASE_BASE = "https://github.com/ollama/ollama/releases/latest/download/"
SUMS_NAME = "sha256sum.txt"
ARCHIVES = {"x86_64": "ollama-linux-amd64.tar.zst",
            "amd64": "ollama-linux-amd64.tar.zst",
            "aarch64": "ollama-linux-arm64.tar.zst",
            "arm64": "ollama-linux-arm64.tar.zst"}
ARCHIVE_GB = 1.6                 # approximate; the real size is shown first
SYSTEM_INSTALL = "curl -fsSL https://ollama.com/install.sh | sh"


class Console:
    """Asking and telling, behind one interface so tests can stand in."""

    def __init__(self, assume_yes=False, dry_run=False, stream=None):
        self.assume_yes, self.dry_run = assume_yes, dry_run
        self.out = stream or sys.stdout

    def say(self, text=""):
        print(text, file=self.out)
        self.out.flush()

    def ask(self, question: str) -> bool:
        if self.dry_run:
            self.say("  [dry run] would ask: %s" % question)
            return False
        if self.assume_yes:
            self.say("  %s  yes (--yes)" % question)
            return True
        if not sys.stdin or not sys.stdin.isatty():
            self.say("  %s  no (not a terminal; nothing is done unasked)"
                     % question)
            return False
        try:
            answer = input("  %s [y/N] " % question).strip().lower()
        except (EOFError, KeyboardInterrupt):
            self.say()
            return False
        return answer in ("y", "yes")


# ---------------------------------------------------------------------------
# Posture: a sealed node downloads nothing
# ---------------------------------------------------------------------------

def sealed_by_policy(policy: dict):
    """The pinned posture's id when it is off-grid (sealed to loopback, so
    no downloads), or None. A pinned sovereign returns None: it blocks
    BIG-AI, not setup (decision, Rob, 2026-11-30). A pre-v0.5.0 'sovereign'
    is read as 'off-grid' first (ai_paladin/router/postures.py)."""
    from ai_paladin.router import postures
    policy, _ = postures.migrate(policy)
    lock = (policy.get("defaults") or {}).get("lock_mode")
    for mode in policy.get("modes") or []:
        if mode.get("id") == lock and postures.is_off_grid(mode):
            return lock
    return None


# ---------------------------------------------------------------------------
# Installing Ollama for this user
# ---------------------------------------------------------------------------

def archive_name(machine: str = None):
    return ARCHIVES.get((machine or platform.machine()).lower())


def can_unpack() -> bool:
    """GNU tar needs the zstd program to read a .tar.zst archive."""
    return bool(shutil.which("tar") and shutil.which("zstd"))


def _open(url: str, timeout: float = 60.0):
    req = urllib.request.Request(url, headers={"User-Agent": "ai-paladin-setup"})
    return urllib.request.urlopen(req, timeout=timeout)


def published_sha256(name: str, opener=_open) -> str:
    """The publisher's SHA-256 for `name`, from the release's sha256sum.txt."""
    with opener(RELEASE_BASE + SUMS_NAME) as r:
        text = r.read().decode("utf-8", "replace")
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[-1].lstrip("*./") == name:
            digest = parts[0].lower()
            if len(digest) == 64 and all(c in "0123456789abcdef" for c in digest):
                return digest
    raise ValueError("%s is not listed in the release's %s" % (name, SUMS_NAME))


def remote_size(url: str, opener=_open):
    try:
        req = urllib.request.Request(url, method="HEAD",
                                     headers={"User-Agent": "ai-paladin-setup"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return int(r.headers.get("Content-Length") or 0) or None
    except (urllib.error.URLError, OSError, ValueError):
        return None


def download(url: str, dest: str, console: Console, opener=_open) -> str:
    """Download to dest. Returns the SHA-256 of what was written."""
    digest = hashlib.sha256()
    done, last = 0, -1
    with opener(url) as r, open(dest, "wb") as fh:
        total = int(r.headers.get("Content-Length") or 0)
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            fh.write(chunk)
            digest.update(chunk)
            done += len(chunk)
            pct = int(100 * done / total) if total else -1
            if pct != last and pct % 5 == 0:
                last = pct
                console.say("    %3d%%  %.2f GB" % (pct, done / 1e9))
    return digest.hexdigest()


def _log_package(what: str, name: str, outcome: str, source: str):
    """AI-Paladin's own confirmed downloads go in the package log too
    (ai_paladin/bus/packages.py). The version is not known here: Ollama is
    fetched as `latest`, and a model tag is not a version. The scan reads
    the installed Ollama's version from the running program."""
    from ai_paladin.bus import packages
    packages.record("setup", "setup:" + what,
                    "ollama" if what == "ollama" else "ollama-model", name,
                    resolved=False, command=source, outcome=outcome)


def install_ollama(target: str, console: Console, opener=_open,
                   unpack=None, machine: str = None) -> bool:
    """
    Install Ollama for this user under `target`. Asks first. True if an
    `ollama` binary is in place afterwards. A confirmed install is written
    to the package log: `accepted`, then `installed` or `failed`.
    """
    asked = []
    ok = _install_ollama(target, console, opener, unpack, machine, asked)
    if asked:
        _log_package("ollama", "ollama", "installed" if ok else "failed",
                     asked[0])
    return ok


def _install_ollama(target, console, opener, unpack, machine, asked) -> bool:
    name = archive_name(machine)
    if not name:
        console.say("  There is no official Ollama archive for this processor "
                    "type (%s)." % (machine or platform.machine()))
        return False
    if not can_unpack() and unpack is None:
        console.say("  Unpacking Ollama needs the `tar` and `zstd` programs, "
                    "and `zstd` was not found.\n  Install it (on Ubuntu an "
                    "administrator runs: sudo apt install zstd), then run "
                    "`ai-paladin setup` again.")
        return False
    url = RELEASE_BASE + name
    size = None if console.dry_run else remote_size(url, opener)
    console.say("  Ollama is the program that runs the models. It is not "
                "installed.")
    console.say("  Source   %s" % url)
    console.say("  Size     %s" % ("%.2f GB" % (size / 1e9) if size
                                   else "about %.1f GB" % ARCHIVE_GB))
    console.say("  Into     %s   (this user only; no sudo)" % target)
    if not console.ask("Download and install Ollama for this user?"):
        console.say("  Not installed. To install it system-wide instead, an "
                    "administrator can run:\n      %s" % SYSTEM_INSTALL)
        return False
    asked.append(url)
    _log_package("ollama", "ollama", "accepted", url)

    os.makedirs(target, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="download-", dir=target)
    archive = os.path.join(tmp, name)
    try:
        console.say("  Reading the publisher's checksum list ...")
        want = published_sha256(name, opener)
        console.say("  Downloading ...")
        got = download(url, archive, console, opener)
        if got != want:
            console.say("  CHECKSUM MISMATCH - the download was NOT installed.\n"
                        "    expected %s\n    received %s\n  A new release may "
                        "have been published mid-download; run setup again."
                        % (want, got))
            return False
        console.say("  Checksum matches the published one (%s...)." % want[:16])
        console.say("  Unpacking ...")
        (unpack or _unpack)(archive, target)
    except (urllib.error.URLError, OSError, ValueError,
            subprocess.SubprocessError) as exc:
        console.say("  Install failed: %s" % exc)
        return False
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    binary = os.path.join(target, "bin", "ollama")
    if not os.path.isfile(binary):
        console.say("  The archive did not contain bin/ollama; nothing was "
                    "installed.")
        return False
    console.say("  Installed: %s" % binary)
    return True


def _unpack(archive: str, target: str):
    subprocess.run(["tar", "--zstd", "-xf", archive, "-C", target,
                    "--no-same-owner"], check=True, timeout=900)


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------

def pull(tag: str, console: Console, endpoint: str) -> bool:
    """Ask the local Ollama to download one model, showing progress. The
    caller has already asked. Written to the package log: `accepted`, then
    `installed` or `failed`."""
    _log_package("model", tag, "accepted", "ollama pull " + tag)
    ok = _pull(tag, console, endpoint)
    _log_package("model", tag, "installed" if ok else "failed",
                 "ollama pull " + tag)
    return ok


def _pull(tag: str, console: Console, endpoint: str) -> bool:
    req = urllib.request.Request(
        endpoint + "/api/pull",
        data=json.dumps({"model": tag, "stream": True}).encode(),
        headers={"Content-Type": "application/json"})
    last, ok = -1, False
    try:
        with urllib.request.urlopen(req, timeout=3600) as r:
            for line in r:
                if not line.strip():
                    continue
                rec = json.loads(line.decode("utf-8"))
                if rec.get("error"):
                    console.say("    failed: %s" % rec["error"])
                    return False
                if rec.get("total"):
                    pct = int(100 * (rec.get("completed") or 0) / rec["total"])
                    if pct != last and pct % 10 == 0:
                        last = pct
                        console.say("    %3d%%" % pct)
                ok = ok or rec.get("status") == "success"
    except (urllib.error.URLError, OSError, ValueError) as exc:
        console.say("    failed: %s" % exc)
        return False
    return ok


def recommendations(bots, fit, hw) -> list:
    """One row per bot: what it runs on now and what is recommended."""
    st = bots.settings()
    cat = bots.catalog()
    names = bots.installed()
    on = bots.gpu_on(st)
    rows = []
    for bot in bots.BOTS:
        rec = fit.recommend(
            [bots.enriched(m) for m in cat["models"]], bot, hw, on,
            allowed=lambda m, _b=bot: bots.check(_b, m, st, names=None),
            kv_type=st.get("kv_cache", "f16"))
        eff = bots.effective(bot)
        rows.append({"bot": bot, "now": eff["model"], "stopped": eff["stopped"],
                     "rec": rec,
                     # None: Ollama is not answering, so it cannot be told
                     "installed": (None if names is None else
                                   bool(rec and bots.is_installed(
                                       rec["model"]["id"], names)))})
    best = fit.recommend([bots.enriched(m) for m in cat["models"]], "engineer",
                         hw, on,
                         allowed=lambda m: bots.check("engineer", m, st, names=None),
                         kv_type=st.get("kv_cache", "f16"), label="coding")
    return rows, best


# ---------------------------------------------------------------------------
# The command
# ---------------------------------------------------------------------------

def _parse(argv, prog):
    ap = argparse.ArgumentParser(
        prog=prog,
        description="Check this machine, recommend a model for each bot, and "
                    "install Ollama and those models - each only after you "
                    "say yes. Never uses sudo.")
    ap.add_argument("--dry-run", action="store_true",
                    help="say what would be done; download nothing")
    ap.add_argument("--yes", action="store_true",
                    help="answer yes to every question")
    ap.add_argument("--no-models", action="store_true",
                    help="do not offer to download models")
    return ap.parse_args(argv)


def doctor(argv=None) -> int:
    from ai_paladin.nodes import bots, ollama_service
    from ai_paladin.server import hwprobe
    hw = hwprobe.probe(answering=ollama_service.answering())
    print("\n".join("  " + line for line in hwprobe.summary_lines(hw)))
    for bot in bots.BOTS:
        eff = bots.effective(bot)
        print("  %-9s %s" % (bot, eff["model"] or "STOPPED - " + eff["stopped"]))
    return 0


def main(argv=None, console: Console = None) -> int:
    args = _parse(argv or [], "ai-paladin setup")
    console = console or Console(assume_yes=args.yes, dry_run=args.dry_run)

    from ai_paladin.nodes import bots, ollama_service
    from ai_paladin.router import fit, origin
    from ai_paladin.server import hwprobe

    console.say("\n  AI-Paladin setup%s" % ("  (dry run - nothing is changed)"
                                            if args.dry_run else ""))
    console.say("  " + "-" * 60)
    console.say("  1. This machine")
    hw = hwprobe.probe(answering=ollama_service.answering())
    for line in hwprobe.summary_lines(hw):
        console.say("     " + line)

    sealed = sealed_by_policy(bots.policy())
    if sealed:
        console.say("\n  This node is pinned to the '%s' posture "
                    "(defaults.lock_mode in policy.yaml).\n  Nothing may be "
                    "fetched from outside it, so setup downloads nothing.\n  "
                    "Bring Ollama and the models in by hand (see "
                    "docs/MODELS.md, 'Offline machines')." % sealed)
        return 1

    # -- Ollama ------------------------------------------------------------
    console.say("\n  2. Ollama")
    oll = hw["ollama"]
    started_here = False
    if oll["mode"] == "none":
        target = hwprobe.managed_ollama_dir(hwprobe.System())
        if install_ollama(target, console):
            bots.forget("hw")
            hw = hwprobe.probe()
            oll = hw["ollama"]
    if oll["mode"] == "system-service" and not hw["ollama"]["answering"]:
        if not ollama_service.answering():
            console.say("     Ollama is installed as a system service and is "
                        "not running.\n     Starting it needs an "
                        "administrator:  sudo systemctl start ollama\n     "
                        "AI-Paladin does not do that for you.")
    elif oll["mode"] in ("managed", "user") and not ollama_service.answering():
        binary = ollama_service.startable(oll)
        if args.dry_run:
            console.say("     [dry run] would start %s serve for this session"
                        % binary)
        elif binary:
            console.say("     Starting %s serve ..." % binary)
            started_here = ollama_service.start(binary,
                                                bots.settings()["kv_cache"])
            console.say("     %s" % ("Ollama is answering." if started_here else
                                     "It did not start; see %s"
                                     % os.path.join(os.environ.get(
                                         "AI_PALADIN_LOG_DIR", "the log folder"),
                                         "ollama.log")))
    elif ollama_service.answering():
        console.say("     Ollama is answering on %s." % ollama_service.ENDPOINT)
    online = ollama_service.answering()
    bots.forget("installed")

    # -- models ------------------------------------------------------------
    console.say("\n  3. A model for each bot")
    active = bots.origin_rule()
    console.say("     Rule: %s." % origin.describe(active))
    rows, best = recommendations(bots, fit, hw)
    wanted = []
    for row in rows:
        rec = row["rec"]
        if not rec:
            console.say("     %-8s no model in the catalog fits this machine "
                        "and passes the rules" % row["bot"])
            continue
        m = rec["model"]
        speed = rec["speed"]["tok_s"]
        console.say("     %-8s %-22s %5.1f GB  %s%s%s"
                    % (row["bot"], m["id"], m["weights_gb"], rec["tier"]["label"],
                       ("  ~%s tok/s (estimate)" % speed) if speed else "",
                       "  [installed]" if row["installed"] else ""))
        if row["installed"] is False and m["id"] not in [w["id"] for w in wanted]:
            wanted.append(m)
    if best:
        console.say("     Best for coding on this machine: %s (%s)"
                    % (best["model"]["id"], best["tier"]["label"]))
        if (online and best["model"]["id"] not in [w["id"] for w in wanted]
                and not bots.is_installed(best["model"]["id"], bots.installed())):
            wanted.append(best["model"])
    if not online:
        console.say("     Ollama is not answering, so setup cannot tell which "
                    "of these are already\n     downloaded, and offers no "
                    "downloads. Start Ollama and run setup again.")

    pulled = []
    if wanted and not args.no_models:
        console.say("\n  4. Downloads (from the Ollama registry, by your local "
                    "Ollama)")
        for m in wanted:
            if console.ask("Download %s (%.1f GB, %s, %s)?"
                           % (m["id"], m["weights_gb"], m.get("vendor", "?"),
                              m.get("license", "?"))):
                console.say("    pulling %s ..." % m["id"])
                if pull(m["id"], console, ollama_service.ENDPOINT):
                    pulled.append(m["id"])
                    console.say("    done")
        bots.forget("installed")

    # -- result ------------------------------------------------------------
    console.say("\n  Result%s" % ("" if ollama_service.answering() else
                                  "  (assuming these are downloaded - Ollama "
                                  "is not answering)"))
    for bot in bots.BOTS:
        eff = bots.effective(bot)
        console.say("     %-8s %s" % (bot, eff["model"] if eff["model"]
                                      else "STOPPED - %s" % eff["stopped"]))
    if started_here:
        ollama_service.stop()
    console.say("\n  Start the router with:  ai-paladin")
    console.say("  Then open http://localhost:8722 - Settings has the model "
                "pickers,\n  the sliders and the American-only switch.\n")
    return 0
