"""
The OSV.dev client: ask a public database what is known about package
versions, and read its records.

WHAT LEAVES THIS MACHINE when query_batch() is called: for each package,
its name, its version and its ecosystem (or distribution release). Nothing
else: no file contents, no paths, no project name. That is still egress, so
this module is only ever called after ai_paladin/server/vulns.py has asked
osv_query_allowed(); nothing in here decides whether a query may be made.
The connection is made by the router's process, so the egress guard applies
to it as to any other socket.

    POST https://api.osv.dev/v1/querybatch    which records match (ids only)
    GET  https://api.osv.dev/v1/vulns/<id>    one record

No API key. The request for a record sends only the record's id.

A record is a description written by the database's sources. "No match"
means no known vulnerability is on record for that version; it does not
mean the version is safe.
"""

import json
import re
import urllib.error
import urllib.parse
import urllib.request

from ai_paladin.server import cvss

HOST = "api.osv.dev"
BATCH_URL = "https://%s/v1/querybatch" % HOST
VULN_URL = "https://%s/v1/vulns/" % HOST
BATCH_SIZE = 500                  # the service accepts up to 1000 per call
MAX_PAGES = 5
TIMEOUT_S = 20.0

_PLAIN_URL = re.compile(r"^https://[A-Za-z0-9.\-]+(:\d+)?(/[A-Za-z0-9._~:/?#\[\]@!$&()*+,;=%\-]*)?$")

# Ecosystems the package log uses that the database has, as it names them.
ECOSYSTEMS = ("PyPI", "npm", "crates.io", "Go", "RubyGems")


class OsvError(Exception):
    """The database could not be asked, or did not answer usably."""


def _agent() -> str:
    from ai_paladin import __version__
    return "ai-paladin/%s" % __version__


def _post(url: str, body: dict, timeout: float):
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={
        "Content-Type": "application/json", "User-Agent": _agent()})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8")), len(data) + len(url)


def _get(url: str, timeout: float):
    req = urllib.request.Request(url, headers={"User-Agent": _agent()})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8")), len(url)


class Client:
    """The two calls, behind one object so tests can stand in for the
    network. `sent` counts what left: requests, queries and bytes."""

    def __init__(self, post=_post, get=_get, timeout: float = TIMEOUT_S):
        self._post, self._get, self.timeout = post, get, timeout
        self.sent = {"requests": 0, "queries": 0, "bytes": 0}

    def query_batch(self, packages: list) -> list:
        """
        `packages`: [{"ecosystem", "name", "version"}]. Returns, in the
        same order, a list of record ids for each. Raises OsvError.
        """
        out = [[] for _ in packages]
        for start in range(0, len(packages), BATCH_SIZE):
            chunk = list(enumerate(packages[start:start + BATCH_SIZE], start))
            for _ in range(MAX_PAGES):
                body = {"queries": [dict(
                    {"package": {"name": p["name"],
                                 "ecosystem": p["ecosystem"]},
                     "version": query_version(p["ecosystem"], p["version"])},
                    **({"page_token": p["_page"]} if p.get("_page") else {}))
                    for _, p in chunk]}
                try:
                    data, sent = self._post(BATCH_URL, body, self.timeout)
                except (urllib.error.URLError, OSError, ValueError) as exc:
                    raise OsvError("OSV.dev could not be asked: %s" % exc)
                self.sent["requests"] += 1
                self.sent["queries"] += len(chunk)
                self.sent["bytes"] += sent
                results = (data or {}).get("results")
                if not isinstance(results, list) or len(results) != len(chunk):
                    raise OsvError("OSV.dev answered %s results for %d "
                                   "queries" % (len(results) if isinstance(
                                       results, list) else "no", len(chunk)))
                more = []
                for (i, p), res in zip(chunk, results):
                    res = res or {}
                    out[i] += [v["id"] for v in res.get("vulns") or []
                               if isinstance(v, dict) and v.get("id")]
                    if res.get("next_page_token"):
                        more.append((i, dict(p, _page=res["next_page_token"])))
                if not more:
                    break
                chunk = more
        return [sorted(set(ids)) for ids in out]

    def record(self, vuln_id: str) -> dict:
        if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._:\-]{0,120}$", vuln_id or ""):
            raise OsvError("%r is not a record id" % vuln_id)
        url = VULN_URL + urllib.parse.quote(vuln_id, safe="")
        try:
            data, sent = self._get(url, self.timeout)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise OsvError("OSV.dev record %s could not be read: %s"
                           % (vuln_id, exc))
        self.sent["requests"] += 1
        self.sent["bytes"] += sent
        if not isinstance(data, dict) or data.get("id") != vuln_id:
            raise OsvError("OSV.dev returned something else for %s" % vuln_id)
        return data


def query_version(ecosystem: str, version: str) -> str:
    """The version as the database compares it. Go versions are stored
    without the leading v."""
    v = str(version or "")
    if ecosystem == "Go" and re.match(r"^v\d", v):
        return v[1:]
    return v


# ---------------------------------------------------------------------------
# Reading a record
# ---------------------------------------------------------------------------

def _same_package(affected: dict, ecosystem: str, name: str) -> bool:
    from ai_paladin.security import manifests
    pkg = affected.get("package") or {}
    eco = str(pkg.get("ecosystem") or "")
    if ":" in str(ecosystem):
        # a distribution release: a fix in another release is not this one's
        if eco != str(ecosystem):
            return False
    elif eco.split(":", 1)[0] != str(ecosystem):
        return False
    base = eco.split(":", 1)[0]
    return manifests.norm(base, pkg.get("name")) == manifests.norm(base, name)


def _num_key(version: str) -> tuple:
    """A rough ordering for picking the nearest fix. Not a full version
    comparison for any ecosystem; used only to order a short list."""
    parts = re.split(r"[.\-+~:_]", re.sub(r"^v", "", str(version)))
    out = []
    for p in parts:
        m = re.match(r"^(\d+)(.*)$", p)
        out.append((0, int(m.group(1)), m.group(2)) if m else (1, 0, p))
    return tuple(out)


def fixed_versions(record: dict, ecosystem: str, name: str) -> list:
    """Versions the record says fix the flaw for this package, lowest
    first. [] when the record names none (there may be no fix yet)."""
    found = set()
    for a in record.get("affected") or []:
        if not isinstance(a, dict) or not _same_package(a, ecosystem, name):
            continue
        for r in a.get("ranges") or []:
            if (r or {}).get("type") == "GIT":
                continue
            for e in (r or {}).get("events") or []:
                if isinstance(e, dict) and e.get("fixed"):
                    found.add(str(e["fixed"]))
    return sorted(found, key=_num_key)


def nearest_fix(fixes: list, version: str):
    """The lowest listed fix that is above `version`, by the rough ordering
    above; else the highest listed; else None."""
    if not fixes:
        return None
    here = _num_key(query_version("Go", version))
    above = [f for f in fixes if _num_key(f) > here]
    return above[0] if above else fixes[-1]


def severity(record: dict, ecosystem: str = "", name: str = "") -> dict:
    """The record's severity (ai_paladin/server/cvss.py). Vectors come from
    the record and from its entry for this package; stated ratings from the
    advisory and from the distribution."""
    vectors, ratings = [], []

    def take(items):
        for s in items or []:
            if isinstance(s, dict) and s.get("score"):
                if str(s["score"]).startswith("CVSS:"):
                    vectors.append(str(s["score"]))
                elif str(s.get("type", "")).lower().startswith("ubuntu"):
                    ratings.append((s["score"], "distro rating"))
    take(record.get("severity"))
    for a in record.get("affected") or []:
        if not isinstance(a, dict):
            continue
        if name and not _same_package(a, ecosystem, name):
            continue
        take(a.get("severity"))
        for key in ("ecosystem_specific", "database_specific"):
            spec = a.get(key) or {}
            for field in ("severity", "urgency", "priority"):
                if isinstance(spec, dict) and isinstance(spec.get(field), str):
                    ratings.append((spec[field], "distro rating"
                                    if ":" in str(ecosystem) or field != "severity"
                                    else "advisory rating"))
    db = record.get("database_specific") or {}
    if isinstance(db, dict) and isinstance(db.get("severity"), str):
        ratings.append((db["severity"], "advisory rating"))
    return cvss.rate(vectors, ratings)


def links(record: dict) -> list:
    """Where to read about it: the OSV page, then NVD and GitHub advisory
    pages for the ids the record carries, then the record's own references."""
    vid = str(record.get("id") or "")
    out = [{"label": "OSV " + vid,
            "url": "https://osv.dev/vulnerability/" + urllib.parse.quote(vid)}]
    ids = [vid] + [str(a) for a in record.get("aliases") or []]
    for i in ids:
        if re.match(r"^CVE-\d{4}-\d+$", i):
            out.append({"label": "NVD " + i,
                        "url": "https://nvd.nist.gov/vuln/detail/" + i})
        elif re.match(r"^GHSA(-[a-z0-9]{4}){3}$", i):
            out.append({"label": "GitHub " + i,
                        "url": "https://github.com/advisories/" + i})
    seen = {l["url"] for l in out}
    for ref in (record.get("references") or [])[:12]:
        url = str((ref or {}).get("url") or "")
        # A record is outside data that ends up as a link on the dashboard:
        # only a plain https address, with nothing that could leave an
        # attribute or start a script.
        if not _PLAIN_URL.match(url):
            continue
        if url not in seen:
            seen.add(url)
            out.append({"label": str(ref.get("type") or "reference").lower(),
                        "url": url})
    return out


def cve_id(record: dict) -> str:
    """The CVE number when the record carries one, else its own id."""
    ids = [str(record.get("id") or "")] + [str(a) for a in
                                           record.get("aliases") or []]
    return next((i for i in ids if i.startswith("CVE-")), ids[0])


def trim(record: dict, keep=None) -> dict:
    """Drop a stored record's entries for distribution releases other than
    this machine's. A distribution record lists every release it covers,
    and a machine has thousands of them. `keep(ecosystem)` says which
    entries stay; entries that are not a distribution release always do."""
    if keep is None:
        return record
    record["affected"] = [a for a in record.get("affected") or []
                          if keep(str((a.get("package") or {})
                                      .get("ecosystem") or ""))]
    return record


def brief(record: dict, keep=None) -> dict:
    """The parts of a record kept in vulns.json, word for word."""
    return trim(_brief(record), keep)


def _brief(record: dict) -> dict:
    return {"id": record.get("id"),
            "aliases": list(record.get("aliases") or [])[:20],
            "summary": str(record.get("summary") or "")[:500],
            "details": str(record.get("details") or "")[:6000],
            "published": record.get("published"),
            "modified": record.get("modified"),
            "withdrawn": record.get("withdrawn"),
            "severity": record.get("severity") or [],
            "database_specific": {"severity": (record.get("database_specific")
                                               or {}).get("severity")},
            "affected": [
                {"package": a.get("package"),
                 "ranges": a.get("ranges"),
                 "severity": a.get("severity"),
                 "ecosystem_specific": {k: v for k, v in
                                        (a.get("ecosystem_specific") or {}).items()
                                        if k in ("severity", "urgency", "priority")},
                 "database_specific": {k: v for k, v in
                                       (a.get("database_specific") or {}).items()
                                       if k in ("severity", "urgency", "priority")}}
                for a in (record.get("affected") or [])[:60]
                if isinstance(a, dict)],
            "references": [r for r in (record.get("references") or [])[:12]
                           if isinstance(r, dict)]}
