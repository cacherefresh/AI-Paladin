"""
Reading dependency files: which packages a manifest or lockfile names.

Used in four places, always read-only:

  - the hook, when an install command names a file (`pip install -r
    requirements.txt`, `npm ci`), to log what the file asks for;
  - ai_paladin/nodes/edits.py, to say which dependencies a proposed edit
    adds, changes or removes;
  - ai_paladin/security/installed.py, to read a resolved version back;
  - the vulnerability scan (ai_paladin/server/vulns.py), for the project
    folder.

Known files (by file name):

    requirements*.txt, constraints*.txt      PyPI    exact only with ==
    pyproject.toml                           PyPI    project + poetry tables
    poetry.lock, uv.lock, Pipfile.lock       PyPI    exact
    package.json                             npm     exact only if x.y.z
    package-lock.json, npm-shrinkwrap.json   npm     exact
    Cargo.toml                               crates.io   ranges, so not exact
    Cargo.lock                               crates.io   exact
    go.mod                                   Go      exact (the minimum
                                                     version Go selects from)
    Gemfile.lock                             RubyGems    exact

LIMITS. A manifest states a range; only a lockfile, or an `==` pin, states
the version that is installed, and `version` is None for anything else. A
lockfile describes what WOULD be installed from it, which is what is on disk
only if it was installed since it last changed. yarn.lock and pnpm-lock.yaml
are recognised as lockfiles and not parsed. Nothing here runs a package
manager or reaches the network.
"""

import json
import os
import re
from typing import List, Optional

MAX_BYTES = 8 << 20
MAX_ENTRIES = 20000

_EXACT_SEMVER = re.compile(r"^v?\d+\.\d+\.\d+[\w.+\-]*$")

LOCKFILES = {"poetry.lock", "uv.lock", "Pipfile.lock", "package-lock.json",
             "npm-shrinkwrap.json", "Cargo.lock", "go.mod", "Gemfile.lock"}
UNPARSED_LOCKFILES = {"yarn.lock", "pnpm-lock.yaml"}


def kind_of(path: str) -> Optional[str]:
    """The parser for a file name, or None when it is not a dependency
    file this module reads."""
    name = os.path.basename(str(path or ""))
    low = name.lower()
    if re.match(r"^(requirements|constraints)[\w.\-]*\.(txt|in)$", low):
        return "requirements"
    return {"pyproject.toml": "pyproject", "poetry.lock": "poetry_lock",
            "uv.lock": "uv_lock", "pipfile.lock": "pipfile_lock",
            "package.json": "package_json",
            "package-lock.json": "package_lock",
            "npm-shrinkwrap.json": "package_lock",
            "cargo.toml": "cargo_toml", "cargo.lock": "cargo_lock",
            "go.mod": "go_mod", "gemfile.lock": "gemfile_lock"}.get(low)


def is_dependency_file(path: str) -> bool:
    return kind_of(path) is not None or \
        os.path.basename(str(path or "")) in UNPARSED_LOCKFILES


def _dep(ecosystem, name, version=None, spec=None):
    return {"ecosystem": ecosystem, "name": str(name),
            "version": (str(version) if version else None),
            "spec": (str(spec) if spec else None)}


def _toml(text: str) -> dict:
    import tomllib
    return tomllib.loads(text)


# ---------------------------------------------------------------------------
# PyPI
# ---------------------------------------------------------------------------

def _requirement(line: str):
    from ai_paladin.security.package_commands import pip_spec
    line = line.split(" #", 1)[0].strip()
    if not line or line.startswith(("#", "-", "git+", "http:", "https:",
                                    ".", "/")):
        return None
    line = re.split(r"\s+--hash", line, 1)[0].rstrip("\\ ").strip()
    name, ver, spec = pip_spec(line)
    if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]*$", name or ""):
        return None
    return _dep("PyPI", name, ver, spec)


def _requirements(text: str) -> list:
    out = []
    for line in text.splitlines():
        d = _requirement(line)
        if d:
            out.append(d)
    return out


def _pyproject(text: str) -> list:
    data = _toml(text)
    out = []
    project = data.get("project") or {}
    reqs = list(project.get("dependencies") or [])
    for group in (project.get("optional-dependencies") or {}).values():
        reqs += list(group or [])
    for group in (data.get("dependency-groups") or {}).values():
        reqs += [r for r in (group or []) if isinstance(r, str)]
    for r in reqs:
        d = _requirement(str(r))
        if d:
            out.append(d)
    poetry = (data.get("tool") or {}).get("poetry") or {}
    tables = [poetry.get("dependencies") or {},
              poetry.get("dev-dependencies") or {}]
    for g in (poetry.get("group") or {}).values():
        tables.append((g or {}).get("dependencies") or {})
    for table in tables:
        for name, want in table.items():
            if name.lower() == "python":
                continue
            if isinstance(want, dict):
                want = want.get("version")
            want = str(want or "")
            exact = re.match(r"^==?\s*(\d[\w.+!\-]*)$", want)
            ver = exact.group(1) if exact and want.startswith("=") else None
            if not ver and re.match(r"^\d[\w.+!\-]*$", want):
                ver = None                     # poetry reads "1.2" as ^1.2
            out.append(_dep("PyPI", name, ver, None if ver else want or None))
    return out


def _toml_packages(text: str, ecosystem: str) -> list:
    data = _toml(text)
    return [_dep(ecosystem, p["name"], p.get("version"))
            for p in data.get("package") or []
            if isinstance(p, dict) and p.get("name") and p.get("version")]


def _pipfile_lock(text: str) -> list:
    data = json.loads(text)
    out = []
    for section in ("default", "develop"):
        for name, info in (data.get(section) or {}).items():
            want = str((info or {}).get("version") or "")
            ver = want[2:] if want.startswith("==") else None
            out.append(_dep("PyPI", name, ver, None if ver else want or None))
    return out


# ---------------------------------------------------------------------------
# npm
# ---------------------------------------------------------------------------

def _package_json(text: str) -> list:
    data = json.loads(text)
    out = []
    for section in ("dependencies", "devDependencies", "optionalDependencies",
                    "peerDependencies"):
        for name, want in (data.get(section) or {}).items():
            want = str(want or "")
            ver = want if _EXACT_SEMVER.match(want) else None
            out.append(_dep("npm", name, ver, None if ver else want or None))
    return out


def _package_lock(text: str) -> list:
    data = json.loads(text)
    out = []
    packages = data.get("packages")
    if isinstance(packages, dict):                       # lockfile v2 / v3
        for path, info in packages.items():
            if not path or not isinstance(info, dict) or info.get("link"):
                continue
            name = info.get("name") or path.rsplit("node_modules/", 1)[-1]
            if info.get("version"):
                out.append(_dep("npm", name, info["version"]))
        return out

    def walk(deps):                                      # lockfile v1
        for name, info in (deps or {}).items():
            if isinstance(info, dict):
                if info.get("version"):
                    out.append(_dep("npm", name, info["version"]))
                walk(info.get("dependencies"))
    walk(data.get("dependencies"))
    return out


# ---------------------------------------------------------------------------
# crates.io, Go, RubyGems
# ---------------------------------------------------------------------------

def _cargo_toml(text: str) -> list:
    data = _toml(text)
    out = []
    tables = [data.get(k) or {} for k in ("dependencies", "dev-dependencies",
                                           "build-dependencies")]
    tables.append((data.get("workspace") or {}).get("dependencies") or {})
    for target in (data.get("target") or {}).values():
        tables.append((target or {}).get("dependencies") or {})
    for table in tables:
        for name, want in table.items():
            if isinstance(want, dict):
                if want.get("path") or want.get("git"):
                    continue
                name = want.get("package") or name
                want = want.get("version")
            want = str(want or "")
            ver = want[1:].strip() if want.startswith("=") else None
            out.append(_dep("crates.io", name, ver,
                            None if ver else want or None))
    return out


def _go_mod(text: str) -> list:
    out, block = [], False
    for raw in text.splitlines():
        line = raw.split("//", 1)[0].strip()
        if line.startswith("require ("):
            block = True
            continue
        if block and line == ")":
            block = False
            continue
        if line.startswith("require "):
            line = line[len("require "):].strip()
        elif not block:
            continue
        parts = line.split()
        if len(parts) >= 2 and parts[1].startswith("v"):
            out.append(_dep("Go", parts[0], parts[1]))
    return out


def _gemfile_lock(text: str) -> list:
    out, in_specs = [], False
    for line in text.splitlines():
        if line.strip() == "specs:":
            in_specs = True
            continue
        if in_specs:
            if not line.startswith("    "):
                in_specs = False
                continue
            m = re.match(r"^    ([A-Za-z0-9_.\-]+) \(([^)]+)\)$", line)
            if m:                                # 4 spaces: a resolved gem
                out.append(_dep("RubyGems", m.group(1),
                                m.group(2).split("-", 1)[0]
                                if re.search(r"-[a-z]", m.group(2))
                                else m.group(2)))
    return out


_PARSERS = {
    "requirements": _requirements, "pyproject": _pyproject,
    "poetry_lock": lambda t: _toml_packages(t, "PyPI"),
    "uv_lock": lambda t: _toml_packages(t, "PyPI"),
    "pipfile_lock": _pipfile_lock,
    "package_json": _package_json, "package_lock": _package_lock,
    "cargo_toml": _cargo_toml,
    "cargo_lock": lambda t: _toml_packages(t, "crates.io"),
    "go_mod": _go_mod, "gemfile_lock": _gemfile_lock,
}


def norm(ecosystem: str, name: str) -> str:
    """A package name as its registry compares it."""
    n = str(name or "").strip()
    if ecosystem == "PyPI":
        return re.sub(r"[-_.]+", "-", n.lower())
    if ecosystem in ("npm", "RubyGems", "Go"):
        return n if ecosystem == "Go" else n.lower()
    return n.lower() if ecosystem == "crates.io" else n


def parse_text(path: str, text: str) -> List[dict]:
    """The dependencies in `text`, read as the kind of file `path` names.
    [] for a file this module does not read, or one it cannot parse:
    a malformed manifest is not an error here."""
    kind = kind_of(path)
    if not kind or text is None or len(text) > MAX_BYTES:
        return []
    try:
        deps = _PARSERS[kind](text)
    except Exception:
        return []
    seen, out = set(), []
    for d in deps:
        key = (d["ecosystem"], norm(d["ecosystem"], d["name"]), d["version"],
               d["spec"])
        if key not in seen:
            seen.add(key)
            out.append(d)
    return out[:MAX_ENTRIES]


def parse_file(path: str) -> List[dict]:
    try:
        if os.path.getsize(path) > MAX_BYTES:
            return []
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return parse_text(path, fh.read())
    except OSError:
        return []


def diff(path: str, before: str, after: str) -> List[dict]:
    """
    What changing a dependency file from `before` to `after` does:
    [{"change": "added" | "changed" | "removed", "ecosystem", "name",
      "version", "spec", "was_version", "was_spec"}]. Compared per package
    name. [] when `path` is not a dependency file.
    """
    def index(text):
        out = {}
        for d in parse_text(path, text or ""):
            out.setdefault((d["ecosystem"], norm(d["ecosystem"], d["name"])), d)
        return out
    old, new = index(before), index(after)
    out = []
    for key, d in new.items():
        was = old.get(key)
        if was is None:
            out.append(dict(d, change="added", was_version=None, was_spec=None))
        elif (was["version"], was["spec"]) != (d["version"], d["spec"]):
            out.append(dict(d, change="changed", was_version=was["version"],
                            was_spec=was["spec"]))
    for key, was in old.items():
        if key not in new:
            out.append(dict(was, change="removed", version=None, spec=None,
                            was_version=was["version"], was_spec=was["spec"]))
    return out
