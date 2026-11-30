"""
Reading back which version of a package is on disk, without running a
package manager.

An install command usually does not say which version it will install
(`pip install requests`). After it has run, the answer is on disk, and this
module reads it:

    PyPI        the *.dist-info / *.egg-info folder in the environment the
                command ran in ($VIRTUAL_ENV, .venv or venv beside the
                command, a pipx or uv tool environment, then the user and
                system site folders)
    npm         node_modules/<name>/package.json, then package-lock.json
    crates.io   Cargo.lock
    Go          go.mod
    RubyGems    Gemfile.lock
    apt         /var/lib/dpkg/status

LIMITS. It reads files; it does not ask the package manager, so a version
installed somewhere this does not look is not found (None). For PyPI it
reports the first environment in the list above that holds the package,
which is a guess when the command ran in an interpreter other than those.
A package already present before the command reads the same as one the
command installed: this answers "what is there now", not "what changed".
dnf, zypper, apk, pacman, brew, snap and flatpak are not read back here; the
system scan reads those through the package manager's own query.
"""

import glob
import json
import os
import re
from typing import List, Optional

from ai_paladin.security import manifests

DPKG_STATUS = "/var/lib/dpkg/status"


def _home() -> str:
    return os.path.expanduser("~")


def site_dirs(cwd: str, env: dict = None, manager: str = "pip",
              name: str = "") -> List[str]:
    """Site-packages folders to look in, most likely first."""
    env = os.environ if env is None else env
    roots = []
    if manager in ("pipx", "uv") and name:
        safe = manifests.norm("PyPI", name)
        roots += [os.path.join(_home(), ".local", "share", "pipx", "venvs", safe),
                  os.path.join(_home(), ".local", "pipx", "venvs", safe),
                  os.path.join(_home(), ".local", "share", "uv", "tools", safe)]
    if env.get("VIRTUAL_ENV"):
        roots.append(env["VIRTUAL_ENV"])
    for d in (".venv", "venv", "env"):
        roots.append(os.path.join(cwd, d))
    out = []
    for r in roots:
        out += sorted(glob.glob(os.path.join(r, "lib", "python*",
                                             "site-packages")))
    out += sorted(glob.glob(os.path.join(_home(), ".local", "lib", "python*",
                                         "site-packages")), reverse=True)
    out += sorted(glob.glob("/usr/local/lib/python*/dist-packages"),
                  reverse=True)
    out += ["/usr/lib/python3/dist-packages"]
    seen, unique = set(), []
    for d in out:
        if d not in seen and os.path.isdir(d):
            seen.add(d)
            unique.append(d)
    return unique


_DIST = re.compile(r"^(?P<name>.+?)-(?P<ver>\d[^-]*)\.(dist-info|egg-info)$")


def pypi_in(site: str, name: str) -> Optional[str]:
    want = manifests.norm("PyPI", name)
    try:
        entries = os.listdir(site)
    except OSError:
        return None
    for e in entries:
        m = _DIST.match(e)
        if m and manifests.norm("PyPI", m.group("name")) == want:
            return m.group("ver")
    return None


def pypi(name: str, cwd: str, env: dict = None, manager: str = "pip"):
    """(version, where) or (None, None)."""
    for site in site_dirs(cwd, env, manager, name):
        ver = pypi_in(site, name)
        if ver:
            return ver, site
    return None, None


def _upwards(cwd: str, filename: str, limit: int = 6) -> Optional[str]:
    here = os.path.abspath(cwd)
    for _ in range(limit):
        p = os.path.join(here, filename)
        if os.path.isfile(p):
            return p
        parent = os.path.dirname(here)
        if parent == here:
            break
        here = parent
    return None


def _from_lock(cwd: str, filename: str, ecosystem: str, name: str):
    path = _upwards(cwd, filename)
    if not path:
        return None, None
    want = manifests.norm(ecosystem, name)
    for d in manifests.parse_file(path):
        if manifests.norm(ecosystem, d["name"]) == want and d["version"]:
            return d["version"], path
    return None, None


def npm(name: str, cwd: str):
    here = os.path.abspath(cwd)
    for _ in range(6):
        p = os.path.join(here, "node_modules", *name.split("/"), "package.json")
        try:
            with open(p, "r", encoding="utf-8") as fh:
                ver = json.load(fh).get("version")
            if ver:
                return str(ver), p
        except (OSError, ValueError, AttributeError):
            pass
        parent = os.path.dirname(here)
        if parent == here:
            break
        here = parent
    return _from_lock(cwd, "package-lock.json", "npm", name)


def dpkg(name: str, status_path: str = None):
    path = status_path or DPKG_STATUS
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            pkg, ok = None, False
            for line in fh:
                if line.startswith("Package: "):
                    pkg, ok = line[9:].strip(), False
                elif line.startswith("Status: "):
                    ok = line.strip().endswith(" installed")
                elif line.startswith("Version: ") and pkg == name and ok:
                    return line[9:].strip(), path
    except OSError:
        pass
    return None, None


def version_of(ecosystem: str, name: str, cwd: str, env: dict = None,
               manager: str = ""):
    """(version, where it was read) or (None, None)."""
    try:
        if ecosystem == "PyPI":
            return pypi(name, cwd, env, manager or "pip")
        if ecosystem == "npm":
            return npm(name, cwd)
        if ecosystem == "crates.io":
            return _from_lock(cwd, "Cargo.lock", ecosystem, name)
        if ecosystem == "Go":
            return _from_lock(cwd, "go.mod", ecosystem, name)
        if ecosystem == "RubyGems":
            return _from_lock(cwd, "Gemfile.lock", ecosystem, name)
        if ecosystem == "apt":
            return dpkg(name)
    except Exception:
        pass
    return None, None
