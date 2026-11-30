"""
Which packages a shell command asks a package manager to install.

Used by the Claude Code hook (ai_paladin/hook.py) to write the package log
(ai_paladin/bus/packages.py). It reads the command the way the hook's other
rules do (ai_paladin/shell_scan.py), so an install nested in `bash -c '...'`,
`eval`, `$(...)` or behind `sudo` / `env` is seen too.

THIS MODULE DECIDES NOTHING. It only reports what was asked for. The hook's
allow / refuse decision comes from packages.yaml and commands.yaml, exactly
as before.

Recognised: pip, pip3, python -m pip, pipx, uv, poetry, npm, pnpm, yarn,
cargo, go get / go install, gem, apt, apt-get, dnf, yum, zypper, apk,
pacman, brew, snap, flatpak.

LIMITS, the same as the rest of the hook: it reads the command text and does
not run it.

  - A logged command is a REQUEST, not proof of what was installed. With no
    exact version in the command (`pip install requests`, `requests>=2`),
    the version is chosen by the package manager at run time and `version`
    is None here.
  - Packages pulled in by other packages are not in the command.
  - A name or version held in a shell variable, or computed at run time, is
    not seen.
  - `-r requirements.txt`, `npm ci` and the like install from a file: the
    file is named in the result (`kind: "manifest"`), and the caller reads
    it.
"""

import os
import re
from typing import List

from ai_paladin import shell_scan

# Package manager -> the ecosystem name the vulnerability database uses, or
# a system family. System families are resolved to a distribution release
# later, from /etc/os-release (ai_paladin/server/syspkgs.py).
SYSTEM = {"apt": "apt", "apt-get": "apt", "dnf": "dnf", "yum": "dnf",
          "zypper": "zypper", "apk": "apk", "pacman": "pacman",
          "brew": "brew", "snap": "snap", "flatpak": "flatpak"}
SYSTEM_ECOSYSTEMS = set(SYSTEM.values())

MAX_DEPTH = 6
MAX_PACKAGES = 200

# Options that take a value, per manager, so the value is not read as a
# package name.
_VALUE_OPTS = {
    "pip": {"-r", "--requirement", "-c", "--constraint", "-e", "--editable",
            "-i", "--index-url", "--extra-index-url", "-f", "--find-links",
            "-t", "--target", "--prefix", "--root", "--python", "--platform",
            "--python-version", "--implementation", "--abi", "--upgrade-strategy",
            "--src", "--cache-dir", "--proxy", "--trusted-host", "--cert",
            "--client-cert", "--config-settings", "-C", "--progress-bar",
            "--report", "--only-binary", "--no-binary", "--log",
            "--use-feature", "--use-deprecated", "--exists-action",
            "--retries", "--timeout", "--global-option", "--index-strategy",
            "--resolution", "--prerelease", "--exclude-newer", "--group",
            "--extra", "--with", "--without", "--optional", "--source",
            "--pip-args", "--spec", "--suffix", "--with-editable"},
    "npm": {"--registry", "--prefix", "-w", "--workspace", "--tag",
            "--cache", "--userconfig", "--omit", "--include", "--cwd",
            "--filter", "-C", "--dir", "--modules-folder"},
    "cargo": {"--version", "--vers", "--features", "-F", "--git", "--branch",
              "--tag", "--rev", "--path", "--registry", "--index", "--root",
              "--target", "--target-dir", "--manifest-path", "-p",
              "--package", "--rename", "--profile", "-j", "--jobs", "--bin",
              "--example", "--config", "-Z", "--color"},
    "go": {"-tags", "-ldflags", "-gcflags", "-asmflags", "-mod", "-modfile",
           "-o", "-p", "-pkgdir", "-overlay", "-C", "-buildmode",
           "-compiler", "-exec", "-installsuffix", "-toolexec"},
    "gem": {"-v", "--version", "-i", "--install-dir", "-n", "--bindir",
            "-s", "--source", "--clear-sources", "-p", "--http-proxy",
            "-P", "--trust-policy", "--platform", "-g", "--file",
            "--without", "--build-root", "--document"},
    "system": {"-t", "--target-release", "-o", "--option", "-c",
               "--config-file", "--releasever", "--installroot",
               "--enablerepo", "--disablerepo", "--repo", "--repofrompath",
               "--exclude", "-x", "--setopt", "--root", "-r", "-b", "--dbpath",
               "--cachedir", "--arch", "--repository", "-X", "--channel",
               "--revision", "--cohort", "--cask", "--formula"},
}

_PIP_SPEC = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(\[[^\]]*\])?\s*(.*)$")
_GEM_REQ = re.compile(r"^[=\s]*(\d[\w.\-]*)$")
_EXACT = re.compile(r"^v?\d[\w.+!\-~:]*$")


def _pkg(manager, ecosystem, name, version=None, spec=None):
    return {"kind": "package", "manager": manager, "ecosystem": ecosystem,
            "name": name, "version": version or None, "spec": spec or None}


def _manifest(manager, ecosystem, path):
    return {"kind": "manifest", "manager": manager, "ecosystem": ecosystem,
            "path": path}


def _positionals(args: List[str], value_opts: set):
    """(positional arguments, {option: value}) with `--opt=value` split and
    everything after `--` taken as positional."""
    pos, opts, i = [], {}, 0
    while i < len(args):
        a = args[i]
        if a == "--":
            pos += args[i + 1:]
            break
        if a.startswith("-") and len(a) > 1:
            if "=" in a and a.startswith("--"):
                k, v = a.split("=", 1)
                opts[k] = v
            elif a in value_opts and i + 1 < len(args):
                opts[a] = args[i + 1]
                i += 1
            else:
                opts[a] = True
            i += 1
            continue
        pos.append(a)
        i += 1
    return pos, opts


def _is_path_or_url(s: str) -> bool:
    return ("://" in s or s.startswith(("git+", ".", "/", "~", "file:"))
            or s.endswith((".whl", ".tar.gz", ".zip", ".tgz", ".gem",
                           ".deb", ".rpm", ".crate")))


def _other(manager, ecosystem, s):
    """A URL, path or archive: logged as asked, with no package name the
    database could be queried for."""
    return {"kind": "source", "manager": manager, "ecosystem": ecosystem,
            "source": s}


# ---------------------------------------------------------------------------
# per-manager readers. Each takes the words after the manager's name.
# ---------------------------------------------------------------------------

def pip_spec(spec: str):
    """(name, exact version or None, constraint text or None) for a pip
    requirement. Only `==x` and `===x` without a wildcard are exact."""
    spec = spec.split(";", 1)[0].strip()         # environment marker
    m = _PIP_SPEC.match(spec)
    if not m:
        return spec, None, None
    name, rest = m.group(1), m.group(3).strip()
    if not rest:
        return name, None, None
    e = re.match(r"^===?\s*([^\s,*]+)$", rest)
    if e:
        return name, e.group(1), None
    if rest.startswith("@"):                     # name @ url
        return name, None, rest
    return name, None, rest


def _pip(manager, args):
    pos, opts = _positionals(args, _VALUE_OPTS["pip"])
    out = []
    for key in ("-r", "--requirement"):
        if isinstance(opts.get(key), str):
            out.append(_manifest(manager, "PyPI", opts[key]))
    for key in ("-e", "--editable"):
        if isinstance(opts.get(key), str):
            out.append(_other(manager, "PyPI", opts[key]))
    for s in pos:
        if _is_path_or_url(s):
            out.append(_other(manager, "PyPI", s))
            continue
        name, ver, spec = pip_spec(s)
        out.append(_pkg(manager, "PyPI", name, ver, spec))
    return out


def _poetry(args):
    pos, _ = _positionals(args, _VALUE_OPTS["pip"])
    out = []
    for s in pos:
        if _is_path_or_url(s):
            out.append(_other("poetry", "PyPI", s))
            continue
        if "@" in s[1:] and "==" not in s:        # name@^1.2 / name@1.2.3
            name, want = s.split("@", 1)
            name = name.split("[", 1)[0]
            ver = want if _EXACT.match(want) else None
            out.append(_pkg("poetry", "PyPI", name, ver,
                            None if ver else want))
            continue
        name, ver, spec = pip_spec(s)
        out.append(_pkg("poetry", "PyPI", name, ver, spec))
    return out


def npm_spec(spec: str):
    """(name, exact version or None, constraint or None). A leading @ is a
    scope, not a version."""
    at = spec.rfind("@")
    if at <= 0:
        return spec, None, None
    name, want = spec[:at], spec[at + 1:]
    if not want:
        return name, None, None
    if re.match(r"^\d+\.\d+\.\d+[\w.+\-]*$", want):
        return name, want, None
    return name, None, want                      # a range, a tag, latest


def _npm(manager, verb, args):
    pos, _ = _positionals(args, _VALUE_OPTS["npm"])
    if not pos or verb == "ci":
        lock = {"npm": "package-lock.json", "pnpm": "pnpm-lock.yaml",
                "yarn": "yarn.lock"}[manager]
        return [_manifest(manager, "npm", lock)]
    out = []
    for s in pos:
        if _is_path_or_url(s) or s.startswith(("github:", "git:", "npm:")):
            out.append(_other(manager, "npm", s))
            continue
        name, ver, spec = npm_spec(s)
        out.append(_pkg(manager, "npm", name, ver, spec))
    return out


def _cargo(verb, args):
    pos, opts = _positionals(args, _VALUE_OPTS["cargo"])
    for key in ("--git", "--path"):
        if isinstance(opts.get(key), str):
            return [_other("cargo", "crates.io", opts[key])]
    flag = opts.get("--version") or opts.get("--vers")
    out = []
    for s in pos:
        name, _, want = s.partition("@")
        want = want or (flag if isinstance(flag, str) else "")
        want = want.lstrip("=")
        # cargo reads a bare "1.2" as ^1.2, so only x.y.z is exact enough
        ver = want if re.match(r"^\d+\.\d+\.\d+[\w.+\-]*$", want) else None
        out.append(_pkg("cargo", "crates.io", name, ver,
                        None if ver else (want or None)))
    return out


def _go(args):
    pos, _ = _positionals(args, _VALUE_OPTS["go"])
    out = []
    for s in pos:
        if s.startswith((".", "/")):
            continue                              # a local package path
        name, _, want = s.partition("@")
        ver = want if re.match(r"^v\d+\.\d+\.\d+", want) else None
        out.append(_pkg("go", "Go", name, ver, None if ver else (want or None)))
    return out


def _gem(args):
    pos, opts = _positionals(args, _VALUE_OPTS["gem"])
    flag = opts.get("-v") or opts.get("--version")
    out = []
    for s in pos:
        if _is_path_or_url(s):
            out.append(_other("gem", "RubyGems", s))
            continue
        name, _, want = s.partition(":")
        want = want or (flag if isinstance(flag, str) else "")
        m = _GEM_REQ.match(want)
        out.append(_pkg("gem", "RubyGems", name, m.group(1) if m else None,
                        None if m else (want or None)))
    return out


def _system(manager, args):
    eco = SYSTEM[manager]
    pos, _ = _positionals(args, _VALUE_OPTS["system"])
    out = []
    for s in pos:
        if _is_path_or_url(s):
            out.append(_other(manager, eco, s))
            continue
        name, ver = s, None
        if eco in ("apt", "apk") and "=" in s:    # name=version
            name, ver = s.split("=", 1)
            name = name.rstrip("<>~")
        elif eco == "apt" and "/" in s:           # name/release
            name = s.split("/", 1)[0]
        if eco == "apt" and ":" in name:          # name:arch
            name = name.split(":", 1)[0]
        out.append(_pkg(manager, eco, name, ver))
    return out


_SYSTEM_VERBS = {
    "apt": {"install", "reinstall"}, "apt-get": {"install", "reinstall"},
    "dnf": {"install", "reinstall", "localinstall", "upgrade-to"},
    "yum": {"install", "reinstall", "localinstall"},
    "zypper": {"install", "in"}, "apk": {"add"},
    "brew": {"install", "reinstall"}, "snap": {"install"},
    "flatpak": {"install"},
}


def from_words(words: List[str]) -> List[dict]:
    """The packages one simple command asks for. `words` are the command's
    words with wrappers (sudo, env, VAR=...) already removed."""
    if not words:
        return []
    t = [os.path.basename(words[0])] + list(words[1:])
    if re.match(r"^(python|pypy)[\d.]*$", t[0]) and t[1:3] == ["-m", "pip"]:
        t = ["pip"] + t[3:]
    elif re.match(r"^(python|pypy)[\d.]*$", t[0]) and t[1:3] == ["-m", "pipx"]:
        t = ["pipx"] + t[3:]
    head, verb, rest = t[0], (t[1] if len(t) > 1 else ""), t[2:]

    if head in ("pip", "pip3") and verb == "install":
        return _pip("pip", rest)
    if head == "pipx":
        if verb in ("install", "upgrade", "run"):
            return _pip("pipx", rest[:1] if verb == "run" else rest)
        if verb == "inject":                      # pipx inject ENV pkg...
            pos, _ = _positionals(rest, _VALUE_OPTS["pip"])
            return _pip("pipx", pos[1:])
        return []
    if head == "uv":
        if verb == "pip" and rest[:1] == ["install"]:
            return _pip("uv", rest[1:])
        if verb == "add":
            return _pip("uv", rest)
        if verb == "tool" and rest[:1] == ["install"]:
            return _pip("uv", rest[1:])
        if verb == "sync":
            return [_manifest("uv", "PyPI", "uv.lock")]
        return []
    if head == "poetry":
        if verb == "add":
            return _poetry(rest)
        if verb == "install":
            return [_manifest("poetry", "PyPI", "poetry.lock")]
        return []
    if head == "npm" and verb in ("install", "i", "add", "ci"):
        return _npm("npm", verb, rest)
    if head == "pnpm" and verb in ("add", "install", "i"):
        return _npm("pnpm", verb, rest if verb == "add" else [])
    if head == "yarn" and verb in ("add", "install"):
        return _npm("yarn", verb, rest if verb == "add" else [])
    if head == "yarn" and not verb:
        return [_manifest("yarn", "npm", "yarn.lock")]
    if head == "cargo" and verb in ("add", "install"):
        return _cargo(verb, rest)
    if head == "go" and verb in ("get", "install"):
        return _go(rest)
    if head == "gem" and verb == "install":
        return _gem(rest)
    if head == "pacman":
        flags = [a for a in t[1:] if a.startswith("-") and not a.startswith("--")]
        if any("S" in f for f in flags) and not any(
                c in f for f in flags for c in "sQRi"):
            return _system("pacman", t[1:])
        return []
    if head in _SYSTEM_VERBS:
        # options may come before the verb: apt-get -y install x
        pos = [(i, a) for i, a in enumerate(t[1:], 1) if not a.startswith("-")]
        if pos and pos[0][1] in _SYSTEM_VERBS[head]:
            i = pos[0][0]
            return _system(head, t[1:i] + t[i + 1:])
    return []


def find(command: str, env: dict = None, cwd: str = None,
         _depth: int = 0) -> List[dict]:
    """
    Every package install in `command`, nested shells included. Each result
    is one of:

        {"kind": "package",  "manager", "ecosystem", "name", "version",
         "spec", "command"}
        {"kind": "manifest", "manager", "ecosystem", "path", "command"}
        {"kind": "source",   "manager", "ecosystem", "source", "command"}

    `version` is set only when the command pins one exact version. `command`
    is the simple command the package was found in. Never raises on a
    command it cannot read: it returns what it found.
    """
    if _depth > MAX_DEPTH or not command:
        return []
    env = dict(os.environ if env is None else env)
    cwd = cwd or os.getcwd()
    out = []
    try:
        sc = shell_scan.scan(command)
    except Exception:
        return []
    for seg in sc.segments:
        try:
            found = from_words(seg.words)
        except Exception:
            found = []
        text = " ".join(seg.words)[:300]
        for f in found:
            f["command"] = text
        out += found
        for inner in seg.inner:
            out += find(inner, env, cwd, _depth + 1)
        try:
            progs = shell_scan.programs(seg, env, cwd)
        except Exception:
            progs = []
        for lang, source, _from_file in progs:
            if lang == "shell":
                out += find(source, env, cwd, _depth + 1)
                continue
            try:                       # os.system("pip install x") in code
                from ai_paladin import code_scan
                shells = code_scan.effects(source, lang)[1]
            except Exception:
                shells = []
            for inner in shells:
                out += find(inner, env, cwd, _depth + 1)
    for inner in sc.substitutions:
        out += find(inner, env, cwd, _depth + 1)
    seen, unique = set(), []
    for f in out:                      # one shell may be reached two ways
        key = (f["kind"], f["manager"], f.get("name"), f.get("version"),
               f.get("path"), f.get("source"), f["command"])
        if key not in seen:
            seen.add(key)
            unique.append(f)
    return unique[:MAX_PACKAGES]
