#!/usr/bin/env python3
"""
Measure clerk (triage) models on this machine: accuracy on a labelled set
and time per request. Appends one line per model to clerk_results.jsonl.

    python3 bench/clerk_triage.py                       # the default candidates
    python3 bench/clerk_triage.py qwen3:0.6b granite4:350m
    python3 bench/clerk_triage.py --pull ...             # pull missing tags first

It sends exactly what the clerk sends (Clerk.PROMPT, Clerk.TYPES, the same
options and the same label parsing), so a score here is the score the clerk
would get. It talks only to the local Ollama on 127.0.0.1:11434.

WHAT THIS DOES NOT SHOW. The labelled set is 50 short requests written for
this bench, five per label. It is a comparison between models on the same
questions, not a measure of accuracy on real traffic. The first request per
model includes the load and is reported separately from the median.
"""

import argparse
import json
import os
import statistics
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from ai_paladin.nodes.subagents import Clerk        # noqa: E402
from ai_paladin.nodes import bots                    # noqa: E402

OLLAMA = "http://127.0.0.1:11434"
DEFAULT = ["qwen3:0.6b", "granite4:350m", "granite4:micro", "phi4-mini"]

LABELLED = [
    ("code.generate", "Write a Python function that parses ISO 8601 dates."),
    ("code.generate", "Create a bash script that rotates log files older than 7 days."),
    ("code.generate", "Implement a REST endpoint in Flask that returns the user list."),
    ("code.generate", "Generate a TypeScript interface for this JSON payload."),
    ("code.generate", "Add a new CLI subcommand called export to the tool."),
    ("code.review", "Review this pull request and tell me what could break."),
    ("code.review", "Is this function readable? Give me feedback on style."),
    ("code.review", "Look over my diff and point out anything risky."),
    ("code.review", "Can you critique the error handling in this module?"),
    ("code.review", "Check this code for bad practices before I merge it."),
    ("code.fix", "This test fails with KeyError: 'id'. Fix it."),
    ("code.fix", "The app crashes on startup with a null pointer exception, please fix."),
    ("code.fix", "My loop never terminates, find the bug and correct it."),
    ("code.fix", "Fix the off-by-one error in the pagination code."),
    ("code.fix", "The build is broken after the upgrade; repair the import errors."),
    ("docs.write", "Write a README section explaining how to install the package."),
    ("docs.write", "Draft docstrings for every public function in this file."),
    ("docs.write", "Write user documentation for the new settings page."),
    ("docs.write", "Create a CONTRIBUTING guide for new developers."),
    ("docs.write", "Write release notes for version 2.1."),
    ("docs.summarize", "Summarize this design document in five bullet points."),
    ("docs.summarize", "Give me a short summary of the changes in this changelog."),
    ("docs.summarize", "TL;DR this RFC for me."),
    ("docs.summarize", "Condense these meeting notes into the key decisions."),
    ("docs.summarize", "Summarize what this module does in two sentences."),
    ("data.transform", "Convert this CSV into JSON with one object per row."),
    ("data.transform", "Reshape this table from wide to long format."),
    ("data.transform", "Normalize the phone numbers in this column to E.164."),
    ("data.transform", "Merge these two spreadsheets on the customer id."),
    ("data.transform", "Turn this XML feed into a flat CSV."),
    ("qa.answer", "What is the difference between a process and a thread?"),
    ("qa.answer", "How does Python's garbage collector work?"),
    ("qa.answer", "Why would I use a B-tree index instead of a hash index?"),
    ("qa.answer", "What does HTTP status 409 mean?"),
    ("qa.answer", "Explain what a mutex is."),
    ("security.audit", "Audit this login handler for SQL injection."),
    ("security.audit", "Check our dependencies for known vulnerabilities."),
    ("security.audit", "Are there any hard-coded secrets in this repository?"),
    ("security.audit", "Review this API for authentication and authorization flaws."),
    ("security.audit", "Do a security assessment of the file upload feature."),
    ("ops.task", "Restart the staging web service and check its health."),
    ("ops.task", "Set up a cron job to back up the database nightly."),
    ("ops.task", "Deploy the latest build to the production cluster."),
    ("ops.task", "Increase the disk quota on the build server."),
    ("ops.task", "Configure nginx to redirect HTTP to HTTPS."),
    ("other", "What should I have for lunch today?"),
    ("other", "Tell me a joke about cats."),
    ("other", "Book a meeting room for Thursday afternoon."),
    ("other", "What is the weather like in Paris?"),
    ("other", "Translate 'good morning' into Spanish."),
]


def _post(path, body, timeout=600):
    req = urllib.request.Request(OLLAMA + path, json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def have(tag):
    names = [m["name"] for m in json.loads(
        urllib.request.urlopen(OLLAMA + "/api/tags", timeout=5).read())["models"]]
    return bots.is_installed(tag, names)


def pull(tag):
    print("pulling %s ..." % tag, flush=True)
    _post("/api/pull", {"model": tag, "stream": False}, timeout=3600)


def label(text):
    text = (text or "").strip().lower()
    return next((t for t in sorted(Clerk.TYPES, key=len, reverse=True)
                 if t in text), "other")


def measure(tag):
    entry = bots.entry(tag) or {}
    body = {"model": tag, "stream": False, "keep_alive": "5m",
            "options": {"num_predict": 24, "temperature": 0.0}}
    if isinstance(entry.get("think"), str):
        body["think"] = entry["think"]
    elif "thinking" in (entry.get("capabilities") or []):
        body["think"] = False
    times, right, wrong = [], 0, []
    for want, prompt in LABELLED:
        body["prompt"] = Clerk.PROMPT % ("\n".join(Clerk.TYPES), prompt)
        t0 = time.time()
        got = label(json.loads(_post("/api/generate", body)).get("response"))
        times.append((time.time() - t0) * 1000)
        if got == want:
            right += 1
        else:
            wrong.append({"prompt": prompt, "want": want, "got": got})
    _post("/api/generate", {"model": tag, "keep_alive": 0}, timeout=60)
    return {"model": tag, "origin": entry.get("origin"),
            "n": len(LABELLED), "correct": right,
            "accuracy": round(right / len(LABELLED), 3),
            "first_ms": round(times[0]),
            "median_ms": round(statistics.median(times[1:])),
            "p90_ms": round(sorted(times[1:])[int(0.9 * (len(times) - 1)) - 1]),
            "wrong": wrong,
            "when": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "basis": "measured on this machine, 50-request bench set"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("models", nargs="*", default=DEFAULT)
    ap.add_argument("--pull", action="store_true",
                    help="pull tags that are not installed (downloads)")
    a = ap.parse_args()
    out = os.path.join(HERE, "clerk_results.jsonl")
    for tag in a.models:
        if not have(tag):
            if not a.pull:
                print("%-16s not installed (use --pull)" % tag)
                continue
            pull(tag)
        r = measure(tag)
        with open(out, "a") as fh:
            fh.write(json.dumps(r) + "\n")
        print("%-16s %-3s %2d/%d  %5.1f%%  median %5d ms  first %6d ms"
              % (tag, r["origin"] or "?", r["correct"], r["n"],
                 100 * r["accuracy"], r["median_ms"], r["first_ms"]), flush=True)
    print("results appended to", out)


if __name__ == "__main__":
    main()
