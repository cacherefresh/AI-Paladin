"""
Severity of a vulnerability record: a CVSS base score where the record
carries one that can be calculated, a rating where it carries only that,
and "unscored" otherwise. NOTHING IS GUESSED.

    score   0.0 to 10.0, calculated here from a CVSS v3.0 or v3.1 vector by
            the formula in the CVSS v3.1 specification (section 7.1). It is
            a calculated number: arithmetic on the vector the record gives.
    band    none / low / medium / high / critical, from the score, by the
            specification's ranges.

When a record has no v3 vector:

  - a rating the record states in words (a GitHub advisory's LOW, MODERATE,
    HIGH or CRITICAL; a distribution's priority) gives the band, with no
    number, and `source` says whose rating it is;
  - a CVSS v4 or v2 vector alone gives no score here: their base scores are
    not calculated by this module. The record is "unscored" unless it also
    states a rating.

Bands order findings and colour them. They say how severe the flaw is rated
in general, not whether it can be reached in your project.
"""

import math
import re

BANDS = ("none", "low", "medium", "high", "critical")
RANK = {b: i for i, b in enumerate(BANDS)}
UNSCORED = "unscored"

# The levels of the v0.6.0 install guard's max_allowed setting, most
# protective first: the highest severity an install may carry and go ahead.
GUARD_LEVELS = ("none", "low", "medium", "high", "critical")

_AV = {"N": 0.85, "A": 0.62, "L": 0.55, "P": 0.2}
_AC = {"L": 0.77, "H": 0.44}
_UI = {"N": 0.85, "R": 0.62}
_CIA = {"H": 0.56, "L": 0.22, "N": 0.0}
_PR = {"U": {"N": 0.85, "L": 0.62, "H": 0.27},
       "C": {"N": 0.85, "L": 0.68, "H": 0.5}}

_WORDS = {"low": "low", "moderate": "medium", "medium": "medium",
          "high": "high", "important": "high", "critical": "critical",
          "negligible": "low", "minor": "low", "unimportant": "low",
          "none": "none"}


def band_of(score: float) -> str:
    if score is None:
        return UNSCORED
    if score <= 0:
        return "none"
    if score < 4.0:
        return "low"
    if score < 7.0:
        return "medium"
    if score < 9.0:
        return "high"
    return "critical"


def _roundup(x: float) -> float:
    """CVSS v3.1 Roundup: the smallest number, to one decimal place, that is
    equal to or higher than x (specification, appendix A)."""
    i = int(round(x * 100000))
    if i % 10000 == 0:
        return i / 100000.0
    return (math.floor(i / 10000) + 1) / 10.0


def v3_base_score(vector: str):
    """The base score of a CVSS:3.0 or CVSS:3.1 vector, or None if the
    text is not one or lacks a base metric."""
    if not isinstance(vector, str) or not re.match(r"^CVSS:3\.[01]/", vector):
        return None
    m = {}
    for part in vector.split("/")[1:]:
        if ":" in part:
            k, v = part.split(":", 1)
            m[k] = v
    try:
        scope = m["S"]
        av, ac, ui = _AV[m["AV"]], _AC[m["AC"]], _UI[m["UI"]]
        pr = _PR[scope][m["PR"]]
        c, i, a = _CIA[m["C"]], _CIA[m["I"]], _CIA[m["A"]]
    except KeyError:
        return None
    iss = 1 - (1 - c) * (1 - i) * (1 - a)
    if scope == "U":
        impact = 6.42 * iss
    else:
        impact = 7.52 * (iss - 0.029) - 3.25 * (iss - 0.02) ** 15
    expl = 8.22 * av * ac * pr * ui
    if impact <= 0:
        return 0.0
    if scope == "U":
        return _roundup(min(impact + expl, 10))
    return _roundup(min(1.08 * (impact + expl), 10))


def from_words(text) -> str:
    """A stated rating as a band, or '' when the word is not a known one."""
    return _WORDS.get(str(text or "").strip().lower(), "")


def rate(vectors=(), ratings=()) -> dict:
    """
    The severity of one record.

      vectors   CVSS vector strings from the record, any version
      ratings   [(word, whose)] stated ratings, most specific first, for
                example ("HIGH", "advisory rating") or ("medium", "distro
                rating")

    Returns {"score": float | None, "band": str, "source": str,
             "vector": str}. `source` is "CVSS v3.1 base score, calculated
    from the record's vector", whose rating it is, or why it is unscored.
    """
    best, best_vector = None, ""
    other = ""
    for v in vectors or ():
        s = v3_base_score(v)
        if s is None:
            if isinstance(v, str) and v.startswith("CVSS:"):
                other = v.split("/", 1)[0]
            continue
        if best is None or s > best:
            best, best_vector = s, v
    if best is not None:
        return {"score": best, "band": band_of(best),
                "source": "%s base score, calculated from the record's vector"
                          % best_vector.split("/", 1)[0].replace("CVSS:", "CVSS v"),
                "vector": best_vector}
    for word, whose in ratings or ():
        band = from_words(word)
        if band:
            return {"score": None, "band": band, "source": whose, "vector": ""}
    why = ("the record gives a %s vector, whose base score is not calculated "
           "here, and no rating" % other.replace("CVSS:", "CVSS v")
           if other else "the record gives no score and no rating")
    return {"score": None, "band": UNSCORED, "source": why, "vector": ""}


def sort_key(sev: dict) -> tuple:
    """Worst first: scored findings by score, then rated ones by band, then
    unscored. For sorting only; never shown as a number."""
    if sev.get("score") is not None:
        return (0, -float(sev["score"]))
    if sev.get("band") in RANK:
        return (1, -RANK[sev["band"]])
    return (2, 0)


def worse(a: dict, b: dict) -> dict:
    """The more severe of two severities (either may be None)."""
    if a is None:
        return b
    if b is None:
        return a
    return a if sort_key(a) <= sort_key(b) else b


def would_block_at(sev: dict) -> list:
    """
    The max_allowed levels at which the v0.6.0 install guard would refuse a
    version carrying this severity: every level below its band. `none`
    refuses any version with a known vulnerability, so it is always listed.
    An unscored record is listed under `none` only; what the guard does
    with unscored records at other levels is not decided yet
    (docs/ROADMAP.md, section 10, question 10).

    v0.5.0 blocks nothing. This is written to the package log so the
    v0.6.0 default can be chosen from what actually happened.
    """
    if not sev:
        return []
    band = sev.get("band")
    if band not in RANK or band == "none":
        return ["none"]
    return [lvl for lvl in GUARD_LEVELS if RANK[lvl] < RANK[band]]
