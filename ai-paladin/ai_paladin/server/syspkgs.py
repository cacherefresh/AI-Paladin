"""
System packages: which distribution this is, and what its package manager
has installed. Read-only, no sudo.

AI-Paladin never installs, upgrades or removes a system package, and never
runs sudo. This module reads two files and, on RPM systems, runs one
read-only query:

    Debian, Ubuntu           /var/lib/dpkg/status
    Alpine                   /lib/apk/db/installed
    Rocky Linux, AlmaLinux   rpm -qa --qf ...   (a query; changes nothing)

and /etc/os-release for the distribution and release, which is part of
every lookup: a version that is vulnerable in one release is patched in
another.

WHICH DISTRIBUTIONS ARE SCANNED. The vulnerability database (OSV.dev) keeps
records per distribution, under names its schema defines. This module maps
a machine to one of those names only where the mapping was checked against
the schema (2026-11-30):

    Debian        "Debian:<major>"            e.g. Debian:12
    Ubuntu        "Ubuntu:<YY.MM>[:LTS]"      e.g. Ubuntu:24.04:LTS
    Alpine        "Alpine:v<major.minor>"     e.g. Alpine:v3.19
    Rocky Linux   "Rocky Linux:<major>"       e.g. Rocky Linux:9
    AlmaLinux     "AlmaLinux:<major>"         e.g. AlmaLinux:9

Everything else is reported as NOT SCANNED ON THIS DISTRIBUTION, with the
reason, rather than asked about under a name that might be wrong: a wrong
name returns "nothing known", which would read as a clean result. That
includes Fedora and Arch (the database has no records for them), and Red
Hat, SUSE and openSUSE (it has records, under release names this version
does not derive; a later release may).

The database files these records under the SOURCE package name, so each
installed package is reported with the source package it was built from.

LIMITS. Snap, Flatpak and AppImage packages, and software installed by hand
(a tarball, `make install`, a vendor script), are invisible to the package
manager and so to this. It reports a package's version, not whether the
vulnerable part is in use.
"""

import platform
import re

from ai_paladin.server.hwprobe import System

DPKG_STATUS = "/var/lib/dpkg/status"
APK_INSTALLED = "/lib/apk/db/installed"
RPM_QUERY = ["rpm", "-qa", "--qf",
             "%{NAME}\\t%{EPOCHNUM}\\t%{VERSION}-%{RELEASE}\\t%{SOURCERPM}\\n"]

SUPPORTED = ("Debian", "Ubuntu", "Alpine", "Rocky Linux", "AlmaLinux")


def os_release(system: System = None) -> dict:
    system = system or System()
    text = system.read("/etc/os-release") or system.read("/usr/lib/os-release") or ""
    out = {}
    for line in text.splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def distribution(system: System = None) -> dict:
    """
    {"id", "name", "version", "family", "ecosystem", "supported", "why"}.
    `ecosystem` is the name the database files this release under, or ''
    when this distribution is not scanned (`why` says so).
    """
    rel = os_release(system)
    did = (rel.get("ID") or "").lower()
    ver = rel.get("VERSION_ID") or ""
    name = rel.get("PRETTY_NAME") or rel.get("NAME") or did or "unknown"
    out = {"id": did, "name": name, "version": ver, "family": "",
           "ecosystem": "", "supported": False, "why": ""}
    major = ver.split(".")[0]
    if did == "debian":
        out["family"] = "dpkg"
        if major.isdigit():
            out["ecosystem"] = "Debian:%s" % major
        else:
            out["why"] = ("this Debian has no numeric release (testing or "
                          "unstable), which is not scanned")
    elif did == "ubuntu":
        out["family"] = "dpkg"
        if re.match(r"^\d\d\.\d\d$", ver):
            lts = "LTS" in (rel.get("VERSION") or "")
            out["ecosystem"] = "Ubuntu:%s%s" % (ver, ":LTS" if lts else "")
        else:
            out["why"] = "the Ubuntu release could not be read"
    elif did == "alpine":
        out["family"] = "apk"
        m = re.match(r"^(\d+\.\d+)", ver)
        if m:
            out["ecosystem"] = "Alpine:v%s" % m.group(1)
        else:
            out["why"] = "this Alpine has no numbered release (edge), which is not scanned"
    elif did == "rocky":
        out["family"] = "rpm"
        out["ecosystem"] = "Rocky Linux:%s" % major if major.isdigit() else ""
    elif did == "almalinux":
        out["family"] = "rpm"
        out["ecosystem"] = "AlmaLinux:%s" % major if major.isdigit() else ""
    elif did in ("fedora", "arch", "archarm", "manjaro", "endeavouros"):
        out["family"] = "rpm" if did == "fedora" else "pacman"
        out["why"] = ("the vulnerability database has no records for %s"
                      % (rel.get("NAME") or did))
    elif did in ("rhel", "centos", "sles", "sled", "opensuse-leap",
                 "opensuse-tumbleweed", "ol", "amzn"):
        out["family"] = "rpm"
        out["why"] = ("this version of AI-Paladin does not map %s to the "
                      "database's release names" % (rel.get("NAME") or did))
    elif not did:
        out["why"] = "/etc/os-release could not be read"
    else:
        out["why"] = ("%s is not a distribution this version scans"
                      % (rel.get("NAME") or did))
    if out["ecosystem"]:
        out["supported"] = True
    elif not out["why"]:
        out["why"] = "the release could not be read"
    return out


# ---------------------------------------------------------------------------
# Installed packages: [{"name", "version", "source", "source_version"}]
# ---------------------------------------------------------------------------

def _dpkg(text: str) -> list:
    out = []
    for block in (text or "").split("\n\n"):
        f = {}
        for line in block.splitlines():
            if line[:1] in (" ", "\t") or ":" not in line:
                continue
            k, v = line.split(":", 1)
            f[k] = v.strip()
        if not f.get("Package") or not f.get("Version"):
            continue
        if not f.get("Status", "").endswith(" installed"):
            continue
        src, src_ver = f["Package"], f["Version"]
        if f.get("Source"):
            m = re.match(r"^(\S+)(?:\s+\(([^)]+)\))?", f["Source"])
            if m:
                src = m.group(1)
                src_ver = m.group(2) or f["Version"]
        out.append({"name": f["Package"], "version": f["Version"],
                    "source": src, "source_version": src_ver})
    return out


def _apk(text: str) -> list:
    out = []
    for block in (text or "").split("\n\n"):
        f = {}
        for line in block.splitlines():
            if len(line) > 2 and line[1] == ":":
                f.setdefault(line[0], line[2:].strip())
        if f.get("P") and f.get("V"):
            out.append({"name": f["P"], "version": f["V"],
                        "source": f.get("o") or f["P"],
                        "source_version": f["V"]})
    return out


def _rpm(text: str) -> list:
    out = []
    for line in (text or "").splitlines():
        parts = line.split("\t")
        if len(parts) != 4 or parts[0] == "gpg-pubkey":
            continue
        name, epoch, evr, srpm = parts
        version = evr if epoch in ("0", "", "(none)") else "%s:%s" % (epoch, evr)
        # foo-bar-1.2-3.el9.src.rpm -> foo-bar
        m = re.match(r"^(.+)-[^-]+-[^-]+\.src\.rpm$", srpm)
        out.append({"name": name, "version": version,
                    "source": m.group(1) if m else name,
                    "source_version": version})
    return out


def installed(dist: dict = None, system: System = None) -> list:
    """What the package manager has installed, or [] when it cannot be
    read. Nothing is changed and nothing leaves the machine."""
    system = system or System()
    dist = dist or distribution(system)
    family = dist.get("family")
    if family == "dpkg":
        return _dpkg(system.read(DPKG_STATUS))
    if family == "apk":
        return _apk(system.read(APK_INSTALLED))
    if family == "rpm":
        return _rpm(system.run(RPM_QUERY, timeout=30.0))
    return []


def by_source(pkgs: list) -> list:
    """One entry per (source package, version), with the installed packages
    built from it: what the database is asked about."""
    out = {}
    for p in pkgs:
        key = (p["source"], p["source_version"])
        e = out.setdefault(key, {"name": p["source"],
                                 "version": p["source_version"],
                                 "binaries": []})
        if p["name"] not in e["binaries"]:
            e["binaries"].append(p["name"])
    return sorted(out.values(), key=lambda e: (e["name"], e["version"]))


def _vkey(v: str) -> tuple:
    return tuple(int(x) if x.isdigit() else 0
                 for x in re.split(r"[^0-9]+", v) if x != "")


def kernel_note(pkgs: list, running: str = None) -> str:
    """Say so when the kernel that is running is older than one that is
    installed: the findings are about installed packages, and a fixed
    kernel protects nothing until the machine restarts into it."""
    running = running or platform.release()
    found = set()
    for p in pkgs:
        m = re.match(r"^linux-image-(\d[\w.\-]*?)(?:-unsigned)?$", p["name"])
        if m and re.search(r"\d+\.\d+", m.group(1)):
            found.add(m.group(1))
        elif p["name"] in ("kernel", "kernel-core"):
            found.add(p["version"].split(":", 1)[-1])
    if not found:
        return ""
    newest = max(found, key=_vkey)
    run = re.sub(r"\.(x86_64|aarch64)$", "", running)
    if _vkey(newest) > _vkey(run):
        return ("The kernel that is running (%s) is older than one that is "
                "installed (%s). Findings are for installed packages; the "
                "newer kernel is not in use until the machine restarts."
                % (running, newest))
    return ""
