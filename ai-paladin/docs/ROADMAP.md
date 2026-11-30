# Roadmap — planned, not built

Design notes for two capabilities we intend to build. **Nothing here is
implemented.** No code in this repository depends on anything on this page.
Recorded now so the architecture we ship today does not foreclose it.

Both items were chosen because they compound: loops are only affordable
because of the subagent tier, and loops are only *useful* with shared memory.
Neither is worth building alone.

---

## 1. Loops — iterate instead of answering once

**Today.** One shot. Prompt in, answer out. If the answer is wrong, the human
notices and re-prompts. The agent never sees the consequence of its own work.

**Goal.** A bounded plan → act → observe → repeat cycle: write the fix, run the
tests, read the failure, correct it, stop when green or when the budget is
spent.

### Why this is affordable here specifically

A naive loop on a 24B model at 4.94 tok/s is unusable — ten iterations of a
300-token answer is ten minutes of silence. The org chart is what makes it
viable: **the loop controller is not the engineer.**

| Loop responsibility | Who does it | Cost |
|---|---|---|
| Decide whether to continue | clerk (0.6B) | ~200 ms |
| Summarise a test failure | clerk (0.6B) | ~300 ms |
| Re-check the gate each turn | sentry (45 MB) | ~50 ms |
| Actually write code | engineer (24B) | ~60 s |

The expensive tier is woken only for the step that genuinely needs generation.
Everything else — control flow, triage, summarisation, gate re-evaluation —
runs on models that answer in milliseconds. A ten-iteration loop that calls the
engineer three times costs three minutes, not ten.

### What it needs

- **Hard budgets**: wall-clock, iteration count, and token ceilings, enforced
  by the router, not requested of the model.
- **An observation channel**: run the test suite, capture stdout/stderr, read
  the files that changed. Each of these is a tool call.
- **Every iteration re-enters the gate.** This is the security consequence and
  the reason this is a design note rather than a weekend project: a loop
  multiplies gate decisions by the iteration count. It is only safe because the
  gate is already cheap (18 ms) and deterministic. A loop must never become a
  path by which content that failed the gate on turn one leaks out on turn six
  in a different wording — so classification runs on *every* turn, over the
  full accumulated context, not just the initial prompt.
- **Anti-thrash state**: what has been tried and what failed, so the loop does
  not oscillate between two wrong answers.
- **A visible stop reason** on the UI: solved / budget exhausted / blocked by a
  gate / human interrupt. A loop that ends silently is worse than no loop.

### Explicit non-goals

Unbounded autonomy. No loop runs without a ceiling, and no loop acquires
permissions its single-shot equivalent would not have had.

---

## 2. Shared on-prem memory of the codebase

**Today.** Each task re-reads files from disk and ranks them lexically (IDF).
Nothing is remembered between tasks. Every task starts from zero.

**Goal.** A persistent, branch-aware, on-prem index of the codebase, shared by
every agent and every node — the `brain/` directory this repository already
scaffolds but does not yet populate.

### Branch awareness is the point

Two indexes, maintained separately:

- **`production`** — what customers are actually running.
- **`development`** — what is in flight.

That distinction is what makes the memory worth having rather than merely
convenient. It lets an agent answer questions no single-shot context window
can: *is this bug present in what shipped, or only on dev?* *Was this
refactor already attempted and reverted?* *What does the diff between these
branches actually change in behaviour?*

### It reuses what is already resident

The embedding model for this is **already loaded**: `all-minilm`, 45 MB,
18 ms per embedding, running on CPU. Indexing a repository is an offline batch
job against a model that is already paid for. No new dependency, no new
hardware, no per-token cost.

Pair it with the two halves the scaffolding already describes:

- `brain/memory/` — machine recall: embeddings, symbol graph, per-branch index.
- `brain/obsidian-vault/` — human-readable decisions and runbooks, git-versioned,
  so the *reasoning* behind a change survives, not only the change.

### The strategic argument — this is the slide that matters

BIG-AI is permitted to see a **285-byte slice**. The on-prem tier is permitted
to see **the entire repository, its history, and the reasoning behind every
decision in it.**

So the local model is not the weaker option that you tolerate for security
reasons. On the axis that actually determines answer quality on a mature
codebase — context — **it is the only option that can ever be well-informed**,
because it is the only one allowed to read everything. That gap widens every
day the system runs. The hosted model gets a keyhole; the local model gets the
building.

### Consequences we must design for

- **The index is protected IP.** An embedding index over proprietary source is
  a lossy but real representation of that source. It must live inside
  `protected_paths` from day one and must never be stageable for egress. This
  is not an afterthought — it is the first line of the design. **Section 6
  refines this**: splitting the store in two makes the protection structural
  rather than a rule someone has to keep keeping.
- **Staleness.** Invalidate on commit via a git hook; re-index incrementally.
  A confidently wrong memory is worse than no memory.
- **Multi-node coherence.** "Shared" means one index, many workers. Whoever
  owns writes owns invalidation.
- **Provenance on every recall.** A retrieved fact carries the file, the
  branch, and the commit it came from, so a human can check it.

---

## Sequencing

Memory first, loops second. A loop without memory repeats its own mistakes
across tasks; memory without loops still improves every single-shot answer.
Neither should start before the boolean/fuzzy rules engine is finished, because
both increase the number of gate evaluations and the gate should be complete
before it is put under that load.

---

## 3. Fleet shape — mesh grid vs. micro datacentre

**Planned, not built. No code here.** The question: for a team of 5 to 500
developers, do you give every developer a node (mesh), or pool
$100k–$300k of GPUs into one on-prem micro datacentre?

The answer is not one or the other, and the reason falls straight out of the
tiering we already measured.

### The physics that decides it: batching

A single inference stream is memory-bandwidth-bound — one token requires
reading every weight. Crucially, **that read is shared across concurrent
requests**. A GPU serving 20 developers at once reads the weights once and
serves all 20 from it. Aggregate throughput therefore scales close to linearly
with concurrency until the card becomes compute-bound.

A mesh node serving exactly one developer can never do this. It pays the full
weight-read for a single stream, every time.

### The economics that follow: utilisation

A developer issues on the order of tens of prompts a day. At ~30 s of compute
each, that is roughly **20–30 minutes of GPU time per 8-hour day — under 6%
utilisation.** In a mesh, you buy 100% of the hardware to use 6% of it. Pooling
converts that idle 94% into either fewer cards or faster answers for everyone.

### Where the crossover sits

Modelled in `bench/fleet.py`, as bands rather than false precision. Inputs:
mesh node $1.5k–$3k (16 GB+ VRAM, per the residency cliff), pooled GPU $8k–$15k,
30–40% cluster overhead, 15–25 developers served per pooled GPU, and a two-GPU
floor for redundancy.

**Crossover: ~14 developers.** Below that you are buying cluster capacity nobody
is using — at 5 desks a two-GPU floor works out to roughly $6.3k per developer
against ~$2.2k for a mesh node. Above it, pooled capex per head falls away and
the gap widens without limit.

| Team | Mesh capex | Pooled capex | GPUs |
|---|---|---|---|
| 5 | $8k–15k | $21k–42k | 2 |
| 25 | $38k–75k | $21k–42k | 2 |
| 100 | $150k–300k | $42k–147k | 4–7 |
| 500 | $750k–1,500k | $208k–714k | 20–34 |

### The honest part about the $100k–$300k envelope

At 500 seats the stated envelope holds **only at the favourable end of the
assumptions**. The unfavourable end is $714k — roughly 2.4× the ceiling.

The entire spread is driven by one parameter: **developers served per pooled
GPU**. It should be the first thing a pilot measures, before anyone signs a
purchase order. We would rather publish the sensitivity than quote the
flattering end of it.

![Cost per developer, mesh vs pooled](../bench/fleet_chart.svg)

*Capex per developer by team size. Shaded bands are the full assumption range;
lines are the midpoint. Generated by `bench/make_fleet_chart.py` from
`bench/fleet.json` — regenerate rather than edit.*

### Two procurement paths

Both are on the table, and they are genuinely different businesses:

- **Client-supplied hardware.** The customer buys their own GPUs; we supply the
  router, rules engine, models and subscriptions. Software margins, no working
  capital, no inventory, and it shortens the cycle with security teams who
  insist on owning the metal.
- **We supply the cluster.** We procure, integrate, certify and ship the micro
  datacentre as one appliance. Much larger deals, and it is what makes the
  hardware-refresh tier and the take-back channel work at all — but it is a
  hardware business, with the working capital and thinner blended margins that
  implies. Price it as such rather than pretending it is software.

### The recommended shape — and it is the org chart again

The tiering we already ship answers this cleanly, because the tiers have
opposite hardware profiles:

- **Mesh the perimeter.** The sentry (45 MB) and clerk (0.6B) run on *every*
  developer machine. They need no GPU at all, they answer in milliseconds, and
  the security decision must be made **before** anything leaves the developer's
  own machine — including before it crosses your own LAN. The gate belongs at
  the edge, on every node, always.
- **Pool the horsepower.** The engineer tier (24B and, later, larger) lives in
  the micro datacentre, batched across the team, upgraded centrally, and
  serving work that has *already* cleared a local gate.

So: **the router is meshed; the compute is centralised.** Nothing reaches the
cluster that a local, deterministic gate has not already cleared.

### The security trade, stated honestly

Pooling is not free from a containment standpoint, and we should say so:

- A mesh keeps each developer's code on their own machine. Smallest blast
  radius per node — but N times the attack surface and N times the patching
  burden.
- A micro datacentre is a **shared multi-tenant system**. Code crosses your own
  LAN to reach it, and a compromise of the cluster exposes many developers'
  work at once rather than one person's. That demands tenant isolation, per-tenant
  audit, and encryption in transit *inside* the perimeter — none of which the
  current single-node design needs.

This is why the gate stays meshed even when the compute centralises. The
cluster is a compute resource, not a trust boundary.

### Ties to the commercial model

The hardware-refresh tier feeds this directly: cards retired from the pooled
cluster are exactly the right specification to seed or refresh mesh nodes, and
the entry-tier appliance for smaller customers. One fleet, three lives.


---

## 4. Multi-site continuity

Full design note: **`security/disaster-recovery.md`**.

Summary: 15-minute RPO, two geographically separated sites (e.g. Baltimore and
Chicago — different power grids, weather systems and FEMA regions), append-only
replicas that a compromised node has no authority to alter.

Two points from that note worth carrying into any customer conversation:

- **Restore order is rules → audit → memory → compute.** A node that comes back
  before its gate does is a node with no perimeter.
- **Replication is egress.** Shipping protected IP between sites every fifteen
  minutes is protected material crossing a network. It is held to the same
  discipline as any other egress: encrypted, private, logged to the same audit
  topics, and restricted to declared destinations.

It is also the recovery half of the ransomware control already specified in
`security/monitors/behavioral_rules.yaml` — detection without recovery is half
a control.

---

## 5. The perimeter widens to the LAN — never to the internet

**Partly built.** The `off-grid` posture (called `sovereign` until v0.4.0)
ships today and is enforced by `ai_paladin/security/egress_guard.py`. Since
v0.5.0 the same guard also has an allowlist scope, used by the new
`sovereign` posture (see "Postures and the trusted network" below). What is
roadmap is the *shape* of the ring, not the existence of it.

### What ships

A posture that does not route around risk but removes the capability.
While it is armed, every non-loopback destination is refused before the
`connect()` syscall — DNS included, because resolving a name is itself a
packet leaving. The three other modes decide *where* work goes; this one
decides *whether a socket opens at all*.

The MVP ring is deliberately the tightest one: **loopback only** —
`127.0.0.0/8`, `::1`, and `AF_UNIX` sockets, none of which can put a frame on
a wire. That is the deny-all-outbound rule applied at the host.

### What is honestly not enforced

It is a **process-level** guard, not a host-level one. It covers every socket
this router opens — `connect`, `connect_ex`, `sendto`, `create_connection`,
`getaddrinfo`, `gethostbyname`, `gethostbyaddr`, which is every path urllib,
http.client and the Ollama adapter take. It does not cover a child process, a
raw `_socket.socket` built to dodge it, or anything else on the machine.

Production containment is a host firewall or a network namespace with no
default route. The guard is what makes the posture **demonstrable and
fail-closed inside the router**: `arm()` refuses unless a boot self-test has
proved that it blocks, so a failed guard makes the posture *unavailable*
rather than *unenforced*. Do not describe it as physical network isolation,
in a deck or anywhere else.

### The ring that has to come next

The customer picture is not one machine. It is a developer workstation, a
second node on the same LAN, and — per section 3 — a pooled GPU box in a
micro datacentre. All of those are inside the building. **BIG-AI is not.**

So the real boundary is not "this host", it is **the external firewall**: deny
all inbound and outbound at the edge, while the internal mesh talks freely.
The MVP collapses that to loopback because a one-machine perimeter is the only
one we can enforce and prove today; the target widens the ring to declared
on-prem destinations and nothing else.

That is a change to one function — `_permitted()` in
`ai_paladin/security/egress_guard.py` — plus the policy surface to declare peers:

- **Declared destinations only.** A CIDR list, not "the LAN". `10.0.0.0/8` is
  not a security boundary; `10.20.4.7:11434, the GPU pool` is. Anything not
  named is refused exactly as `api.anthropic.com` is today.
- **The list is not editable by an agent.** It is a protected path, held to the
  same rule as `router/keywords.yaml` — a gate a model can rewrite is not a
  gate.
- **Peer identity, not peer address.** An IP allowlist authorises whoever holds
  the IP. mTLS between nodes is what makes "the pooled GPU box" mean the box
  rather than the address, and it is the reason this is a design note rather
  than a config change.
- **Encryption in transit inside the perimeter.** Section 3 already concedes
  this for the pooled shape: code crossing your own LAN to reach a shared
  multi-tenant cluster is protected material on a network. Same discipline as
  any other egress — encrypted, logged to the same topics, restricted to
  declared destinations.
- **The gate still runs before the LAN hop.** Meshed, per section 3. Nothing
  reaches the cluster that a local deterministic gate has not already cleared.
  Widening the ring must not move the decision point outward with it.

### Client shape — one guarded process, many dumb clients

**Future feature, well past MVP.** The router is already headless: all logic and
the guard live in `ai_paladin/server/app.py`, and `ui/demo/index.html` is a pure HTTP
client with no privileges. A VS Code extension is therefore a *second client of
the same API*, not a second implementation.

That is not only convenient, it is the security-correct shape. **The guard has
to live in the process that opens sockets**, so every piece of logic moved out
into a client is logic outside the perimeter. The thinner the client, the more
of the system is inside the guarded process. This is the argument for a webview
client over a reimplemented native UI, and it is why the near-term extension is
display-only: it reads `GET /api/posture` and shows the seal in the editor's
status bar. It does not decide anything.

Splitting into `ai-paladin-core` / `ai-paladin-client` / `ai-paladin-standalone` /
`ai-paladin-vscode` packages is the right eventual structure for shipping, but it
is **explicitly deferred**: it introduces a build step, and it changes nothing
about where the perimeter sits. Note also that a webview is a renderer in VS
Code's process tree — it speaks only to loopback, but the Python guard has no
visibility into it, and any packaging must not blur that.

### Why this ordering

Loopback-only first is not timidity, it is the only claim we can currently
*prove* on stage: the boot self-test attempts a real outbound connection to
192.0.2.1 (RFC 5737 TEST-NET-1, unroutable by design) and requires the refusal
— and requires loopback to still work, because a guard that blocks everything
would pass the first check while taking the on-prem model offline with it.

A LAN ring cannot be demonstrated that honestly until peer identity exists.
Shipping the wider ring first would mean shipping an IP allowlist and calling
it a perimeter.

---

## 6. Two memories — the employee and the contractor

**Planned, not built.** This refines section 2, which described a single shared
index and left *"never let it egress"* as the only control protecting it. One
control, applied by discipline, over a store that grows more valuable every day.

### The model

The memory splits in two, along the line the org chart already draws. The
roster in `agents/roster.yaml` has T3 as **consultant — BIG-AI**; this gives
that consultant the filing cabinet it is actually cleared for.

| Store | Written by | Read by | Holds |
|---|---|---|---|
| `brain/memory/internal/` | the router, from on-prem work | **dev-mistral-2 only** | the whole repository, its history, and the reasoning behind every decision |
| `brain/memory/external/` | the router, from approved disclosures and the answers they returned | dev-mistral-2 **and** BIG-AI | what has already left the building, and what came back |

Two rules, and the second is the one that matters:

1. **Read down.** The internal employee reads both stores. The external
   contractor reads only its own.
2. **No write ever crosses the boundary.** Internal writes internal. External
   writes external. There is no internal-to-external write path at all.

### Why rule 2 is stated as a removal, not a restriction

The obvious design lets the on-prem model write notes into the contractor's
store, gated by the egress rules. That is a **declassification channel**: an
agent with full read access to protected IP, authoring prose that the
contractor later reads. Material leaks slowly, reworded, past a keyword gate
that never sees a file move — the same hazard section 1 flags for loops,
*"content that failed the gate on turn one leaks out on turn six in a different
wording"*, on a timescale of months instead of iterations.

It is also unnecessary. **Knowledge flows upward for free, by read.** BIG-AI's
answer lands in BIG-AI's own store as a matter of course; the employee reads
down and learns it. Nothing has to be written across for the internal tier to
stay fully informed.

So the channel is not gated. It does not exist. That is the same argument the
`sovereign` posture makes against the other three modes: **removing a
capability beats governing it**, because a capability that is absent cannot be
misconfigured, misjudged, or talked past.

The consequence worth having: with no write path, the boundary is enforceable
with **filesystem permissions** — two directories, two owners — rather than
application logic that has to be correct on every code path. A wall, not a
request.

### Neither model writes across, because neither model writes at all

The writer is the **router**, in both stores. That is not incidental — the
router is already the component that stages payloads and makes gate decisions,
so it is the only component that knows what has been approved for disclosure.
Everything it writes to the external store is, by construction, already
disclosed: the payload that passed the gate, and the answer that came back
from it.

### The problem this does not solve: aggregation

**State it before a customer finds it.** The gate evaluates one task at a time.
The external store does not.

Task 1 discloses slice A. Task 2 discloses slice B. Neither trips the gate
alone — that is the gate working correctly. But the contractor's store now
holds A **and** B, and BIG-AI reads it on task 3. Extend that over months and
BIG-AI's effective context becomes **the union of every slice ever approved**,
which may be materially more sensitive than any single disclosure ever was.

A per-task gate does not bound a cumulative corpus. Section 2's strongest
claim — *"BIG-AI is permitted to see a 285-byte slice"* — is true per task and
becomes less true every day the store grows.

The control follows the metaphor rather than fighting it: **a contractor
engagement has a term.**

- **Retention.** External memory expires. Employee notes persist; contractor
  notes are returned or destroyed at the end of the engagement. Pick a term and
  enforce it as a job, not a policy document.
- **A ceiling.** The store is bounded. Oldest entries age out first, so the
  union never grows without limit.
- **Re-gate the whole store, not the delta.** Periodically classify the
  external store in full. The question is not "is this new entry safe" but "is
  what this store now collectively contains still something we would approve."
- **Scope it.** One external store per corpus or per project, so the union
  never spans everything at once.

### The other problem: the contractor's notes are untrusted input

dev-mistral-2 reading the external store means it ingests **BIG-AI-authored
text as context**. A manipulated or compromised contractor can leave a note
that the employee later reads as an instruction — the memory-channel version of
exactly what `router/keywords.yaml` already refuses to accept from prompts:

> *Gates are data, not prompt instructions: a manipulated agent can ignore
> "please keep this internal"; it cannot ignore a router that never opens the
> socket.*

The same discipline has to hold here. External entries injected into internal
context are **delimited and labelled untrusted**, are never treated as
instructions, and carry provenance — which task, which gate decision, which
commit produced them. A memory entry whose origin cannot be traced is not
auditable, and an unauditable memory is worse than no memory.

### What this changes about section 2

Section 2 says the index *"must live inside `protected_paths` from day one and
must never be stageable for egress."* That is a rule someone has to keep
keeping. Under this split it becomes **structural**: the internal store is not
protected from egress by policy, it is unreadable by the only component that
can egress.

It also removes the reason the escalation leg is context-starved today. The
contractor currently gets a slice and nothing else, every time, forever. Giving
it a memory of its own prior engagements makes the escalated tier genuinely
more useful **without widening what it is allowed to know** — because its
memory contains only what it was already told.

### Interaction with the off-grid and sovereign postures

Under `off-grid` or `sovereign` the external store goes inert on its own:
nothing can read it because nothing can reach the contractor (BIG-AI is
blocked in both). No special handling, no separate
sealing step. Meanwhile the internal tier keeps reading it — a sealed on-prem
model retains everything the contractor ever contributed, and can still use it.
The perimeter closes; the institutional memory does not.

---

## 7. Live-fire branch — the router in front of real work

**Not built. This is a measurement exercise, not a feature.**

Everything demonstrable today is a demo: a scripted session, a seeded corpus, a
number derived from prompts we chose. The purpose of this branch is to run
AI-Paladin continuously, on a separate branch, in front of genuine day-to-day
development on unrelated projects — with short, mundane tasks routed to
dev-mistral-2 and everything else proceeding to Claude Code as usual.

### What it uniquely produces

**A denominator we did not choose.** The ledger already counts everything
required — `tasks_local`, `tasks_escalated`, `tasks_pinned`,
`bytes_withheld_by_gate`, `bytes_withheld_by_posture`, tokens by tier — and
appends every record to `logs/metrics.jsonl`. Run for a month against real
work and that file contains a containment figure, a local-token share, and a
protected-term hit rate measured over prompts nobody staged.

This is the direct fix for the weakest number in the deck. A token-share
statistic taken from one demo session moves with whatever was typed that
afternoon; the same statistic over four weeks of actual use is evidence. If the
real figure is worse than the demo figure, **that is the number that ships** —
a measured result we can defend beats a flattering one we cannot.

### The mechanism already exists

This is triage, and the triage tier is built. The clerk (`qwen3:0.6b`,
~370 ms) already classifies every prompt inside `/api/classify`. "Short and
mundane goes to dev-mistral-2, everything else continues to Claude Code" is
that classifier with a routing rule attached to its output.

The integration seam is the one this repository's own README already argues
for:

> *A prompt is a suggestion; a hook is a guardrail. A manipulated or
> misbehaving agent can ignore "please don't delete files"; it cannot ignore
> a PreToolUse script exit 2.*

(Guardrail, not wall: the hook is a hardened guardrail, not a security
boundary - see section 9.)

A Claude Code hook is therefore the honest place to intercept — no proxy, no
man-in-the-middle, and it is the same deterministic enforcement primitive the
product is built on. An MCP server exposing dev-mistral-2 as a tool is the
alternative, but it makes routing a decision the model participates in, which
is precisely the thing we do not do anywhere else.

### What to measure, and what would change our mind

- **Offload rate.** What share of real tasks does the clerk correctly classify
  as mundane? A low rate means the tier is not earning its place.
- **Correction rate.** How often does a task routed on-prem have to be re-done
  by BIG-AI? This is the number that decides whether offloading is a saving or
  a tax, and it is the one most likely to be unflattering.
- **Wall-clock cost of the guarantee.** Real latency distribution at 4.94 tok/s
  on real prompts, not a benchmark.
- **False positives on the gate.** How often does the keyword invariant pin
  work on-prem that had no business being protected? A gate that over-fires on
  real traffic is a usability problem the seeded corpus cannot reveal.

### Honest notes to carry into it

- **Claude Code is the BIG-AI in this topology.** It runs on the developer's
  own machine under a personal subscription, and it talks to Anthropic. The
  egress framing is unchanged, which is the point: the experiment tests the
  real arrangement rather than a friendly special case.
- `metrics.snapshot()` is process-lifetime. A month of data needs a small
  aggregator over `logs/metrics.jsonl`; the records are already append-only and
  timestamped, so this is arithmetic, not instrumentation.
- This branch is where the **effort and `max_tokens` settings get decided by
  evidence** rather than by demo pacing. 420 tokens is a stage choice; what a
  real working session needs is an open question until measured.
- Nothing here depends on section 6. The two can proceed independently.

---

## 8. Hardware-aware model picker — then TurboQuant

**Mostly built (v0.4.0, 2026-11-29). Linux only. Open-source licences only.**

Built: phases 1 to 5 - the hardware probe (`ai_paladin/server/hwprobe.py`),
the fit calculation and tiers (`ai_paladin/router/fit.py`), the catalog with
roles and origins, a picker and resource sliders for every local bot
(`ai_paladin/nodes/bots.py`), confirmed downloads, custom models, and
`ai-paladin setup`. See the root README and `docs/MODELS.md`. Where the text
below says the server never downloads a model, v0.4.0 changed that to
"never unasked": one model, after a person's confirmation, never while
sealed.

Not built: digest verification of a pulled model, the budget control that
recolours the list at 50 / 75 / 100% of the machine, measured clerk and
sentry numbers for the US replacement models, and TurboQuant itself
(phase 6). In its place v0.4.0 ships Ollama's own K/V cache compression
(`q8_0` / `q4_0`) with the saving shown, and a TurboQuant figure labelled as
an estimate that is not running.

### Feature requests noted for later (2026-11-29)

- **A service-wide hard memory cap.** The per-bot RAM figure is a budget
  the router enforces by refusing models and shortening context; it is not
  an operating-system limit. A hard cap on everything Ollama uses would be
  a real limit. For a system service it is systemd's `MemoryMax=` on
  `ollama.service`, which needs sudo - and v0.4.0's rule is that everything
  works from `pip install` without sudo, so it was left out. The no-sudo
  route to investigate: start the user-level Ollama under
  `systemd-run --user --scope -p MemoryMax=...` (cgroup v2 delegation
  permitting), set from one extra slider. What happens to a model when the
  cap is hit (the kernel kills the process) has to be handled and shown.
- **A real TurboQuant backend.** Needs a llama.cpp build that includes it
  (mainline closed the request in August 2026; community forks carry
  `turbo3` / `turbo4`), run as a second backend beside Ollama, pinned to a
  commit and measured in `bench/` before any claim. A third-party fork
  inside a containment product is a supply-chain decision, not only an
  engineering one.

Today the roster names three fixed models and assumes the machine can hold
them. To let anyone download AI-Paladin and run it, the UI needs to see the
hardware it is on and offer only models that will actually fit, coloured by
how much of the machine each one would take.

### Two constraints that shape everything else

- **Pulling a model is egress.** The server never downloads a model. The UI
  shows the exact `ollama pull <tag>` command for the user to run on purpose,
  outside sealed posture, and then verifies the pulled digest against the
  catalog. A product that sells containment cannot quietly reach the internet
  to fetch its own weights.
- **TurboQuant compresses the KV cache, not the weights.** It lets a model
  that already fits hold a much longer context. It does not make a 70B model
  fit on a 16 GB card. Weight quantization (Q4/Q5/Q8) is what decides whether
  a model fits, and the picker is built around that first.

### Phase 1 — hardware probe (`ai_paladin/server/hwprobe.py`)

Standard library only, like the rest of the server.

- RAM from `/proc/meminfo`.
- GPU from `nvidia-smi --query-gpu=name,memory.total,memory.used
  --format=csv` (NVIDIA) or `rocm-smi` (AMD); otherwise CPU only.
- Free disk where Ollama stores models.
- `GET /api/hardware` returns totals, free amounts and GPU name. Every value
  is marked *detected* or *assumed*; nothing is guessed silently.
- Tests from saved tool output: NVIDIA, AMD, CPU only, two GPUs, and
  `nvidia-smi` present with the driver broken.

### Phase 2 — fit calculation (`ai_paladin/router/fit.py`)

`needed = weights + KV cache at the chosen context + ~1 GB overhead`, placed
into one tier per machine:

| Colour | Tier | Meaning |
|---|---|---|
| Green | GPU, half or less | Fits in VRAM using ≤ 50% of it |
| Blue | GPU, full | Fits in VRAM, uses > 50% |
| Amber | Split | Part VRAM, part system RAM — noticeably slower |
| Purple | RAM only, half or less | CPU only, ≤ 50% of RAM |
| Orange | RAM only, heavy | CPU only, > 50% of RAM |
| Red | Won't fit | Shown disabled, with the reason |
| Grey (dashed) | Fits only with TurboQuant | Reserved for phase 6; hidden until then |

- A budget control — use 50% / 75% / 100% of the machine — recolours the list.
- Speed estimate uses the rule already in `agents/roster.yaml`: tok/s ≈
  memory bandwidth ÷ model bytes. Always labelled **estimate**; replaced by
  measured numbers from `bench/` where they exist.
- Every colour also carries a text label and icon. Colour is never the only
  signal.

### Phase 3 — model catalog (`models/catalog.yaml`)

Data, kept separate from `router/policy.yaml` and `router/keywords.yaml`.
Fields per entry: `ollama_tag`, pinned `digest`, `params`, `quant`,
`weights_gb`, `kv_bytes_per_token`, `roles` (sentry / clerk / engineer),
`license`, `license_url`, `notes`.

**Only OSI-approved licences.** The loader rejects any entry whose `license`
is not on an SPDX allowlist (`Apache-2.0`, `MIT`), and a test proves the
rejection happens. Licences are checked per model, not per family, because
families mix them. Llama and Gemma are excluded. Candidate families, each to be
verified entry by entry:

| Family | Licence | Note |
|---|---|---|
| Qwen3 | Apache-2.0 | Older Qwen2.5 3B / 72B used Qwen's own licence — excluded |
| Mistral / Devstral Small | Apache-2.0 | Confirm devstral-small-2; Devstral 2 (large) uses a modified MIT — excluded |
| gpt-oss | Apache-2.0 | |
| Phi-4 | MIT | |
| DeepSeek-R1 distills | MIT | Qwen-based only; Llama-based distills inherit Llama's licence — excluded |
| IBM Granite | Apache-2.0 | |
| OLMo (AI2) | Apache-2.0 | Data and training code also open — the only "fully open" badge |
| all-minilm, nomic-embed | Apache-2.0 | Embedding models for the sentry slot |

The UI says **open-weight, OSI-licensed**. Most of these do not publish
training data, so "fully open" is reserved for models that do.

### Phase 4 — the picker (`ui/demo/index.html`)

- Header strip: GPU, VRAM (free), RAM, disk.
- One picker per roster role, grouped by colour tier, sorted by best fit,
  showing size, estimated tok/s, licence, and installed / not installed.
- A selection writes `local_models.yaml` in the user's settings folder — per machine —
  which the roster reads as an override. `router/policy.yaml` and the
  committed roster do not change.
- Not installed: show the pull command with a copy button and an egress
  warning; after the pull, a **Verify** button checks the digest.

### Phase 5 — instructions (`docs/MODELS.md`)

- Installing Ollama on Linux (Ubuntu/Debian, Fedora).
- A pick-by-hardware table: 8 / 16 / 24 / 48 GB+ VRAM, and CPU only.
- Per-family notes and licence links; how to verify a pulled model.
- Air-gapped setup: pull on a connected machine, copy `~/.ollama/models`
  across. This matches the containment story better than pulling on site.
- `scripts/provision_models.sh`: an explicit, logged download step run by a
  person, never by the router.

### Phase 6 — TurboQuant (experimental, deferred)

- A `backend:` choice per roster node: the existing Ollama worker, or a new
  `ai_paladin/nodes/llamacpp_worker.py` talking to `llama-server`'s OpenAI-compatible
  `/v1/chat/completions`.
- A pinned commit of a llama.cpp build with TurboQuant, built from source and
  documented. Ollama does not expose it; llama.cpp mainline support is unclear
  as of 2026-11 and should be re-checked before starting.
- Catalog field `kv_cache_type` (`f16 | q8_0 | turbo3`); the fit calculation
  gains a "with TurboQuant" column, which enables the grey tier.
- Measured in `bench/` — sentry and clerk accuracy plus speed — before any
  claim. Until then it is labelled **Experimental** in the UI and does not
  appear in the pitch deck.

### Order

Phases 1 → 2 → 3 → 4 → 5 are the useful core. Phase 6 waits for an explicit
go-ahead.

---

## 9. The hook as a true security boundary

**Decision (Rob, 2026-11-28):** the Claude Code PreToolUse hook
(`ai_paladin/hook.py`) is **advisory for now**: a guardrail and tripwire that
stops careless and manipulated agents on the obvious route. It is not a
security boundary, and no doc, deck or comment should call it a wall. Making it
one is a goal, recorded here as design intent.

### Where it stands

- Stage 1 is done: the 11 bypasses pinned in `tests/test_hook_bypasses.py`
  are closed (branch `bugfix/hook-bypasses`, one commit per root cause) and
  pass as regression tests, with wider coverage in
  `tests/test_hook_hardening.py`. The hook also refuses agent edits to the
  policy files (`tests/test_policy_file_guard.py`).
- The hook now resolves what a call touches - nested shells, quoting,
  variables, `cd`, symlinks, files written by Bash, by interpreter code and
  by agent-written scripts - but it still reads code rather than running it.
  Anything decided at run time (a computed path, a decoded string, an
  imported module, a program that writes files itself) gets through.
- An app-level hook runs in the same user space as the thing it guards, so
  hardening it can shrink the gap but cannot close it.

### The goal, in two stages

1. **Harden the hook.** Close every known bypass on a `bugfix/` branch, one
   commit per root cause, before the distribution branch merges. Resolve where a command actually lands
   rather than how it is spelled, and refuse agent-written scripts that touch
   protected paths. Each fix turns an `expectedFailure` into a passing test, so
   the gap shrinks visibly in CI. Afterwards the hook is described as a
   *hardened guardrail*, not a boundary.
2. **Enforce below the application.** The real boundary is OS-level and
   network-level control (filesystem permissions, a separate user, a host
   firewall), as in `README_ENDEAVORS.md`. That is its own milestone, well
   beyond a distribution release.

Until stage 2 exists, wording must say what is enforced, its scope and its
limit in the same sentence (`AGENTS.md`).

---

## Postures and the trusted network (v0.5.0, v0.6.0)

Decided by Rob, 2026-11-30. Placeholder names and addresses only on this
page (`firewall.example.lan`, `git.example.lan`, `192.0.2.0/24`,
`198.51.100.0/24`): this repository is public, and nothing here depends on
a particular firewall product, or on having a firewall at all. It has to
work for any VS Code user.

### v0.5.0: off-grid and a real sovereign (built)

Built on `feature/v0.5.0-off-grid-posture`. Five postures, most restrictive
first:

| Posture | BIG-AI | On-device model's internet access | Egress guard |
|---|---|---|---|
| `off-grid` | unreachable | forced off | armed process-wide, loopback only, DNS included |
| `sovereign` | blocked (routing, approval, gateway) | as selected: off, read-only, or read/write (POST, PUT, PATCH), only to hosts on `internet_access.allow_domains`; an empty list allows no host | armed process-wide, loopback plus the listed hosts |
| `slow` | only if a person escalates one task | as selected | not armed |
| `fast` | non-protected work | as selected | not armed |
| `superfast` | minimal slice, after disclosure | as selected | not armed |

- `off-grid` is exactly what `sovereign` did up to v0.4.0. The name says
  what it is without claiming more than a process-level guard can deliver.
- `sovereign` is now what the docs always described: no BIG-AI, but the
  on-device model may still use the web through every existing gate (keyword
  gate on outbound text, method classes, per-task budget, audit), and only
  to listed hosts. The list is fixed when the posture is armed and given to
  the guard, which allows a listed name to be resolved and the addresses it
  returned to be connected to, nothing else.
- **Upgrades never loosen.** A policy without `posture_schema: 2` was
  written for the old meaning, so its `sovereign` is read as `off-grid`
  (`ai_paladin/router/postures.py`), audited at every boot. The new
  `sovereign` is only ever an explicit choice.
- **`policy.local.yaml` narrows, never widens.** One machine's stricter
  settings, kept out of git. Enforced in code: a key that would widen stops
  the router from starting.
- **Setup and model downloads under sovereign (decision, Rob, 2026-11-30:
  "The setup should not block things.").** Sovereign does **not** refuse
  `ai-paladin setup`, the setup window's Ollama install, or a confirmed
  model download. Off-grid still refuses all of them (loopback only,
  unchanged). Every such download is still confirmed one at a time,
  audited, written to the package log and scanned (section 10, log-only;
  nothing is blocked for a known vulnerability in v0.5.0).
  **Not built yet:** the code on this branch still refuses them under
  sovereign. That is task S1 in section 10's v0.5.0 todo list. Note for
  whoever builds it: the setup window runs inside the router process, so
  under an armed sovereign the egress guard still limits the router's own
  Ollama archive download to hosts on `internet_access.allow_domains`; a
  model pull is made by the local Ollama, outside that guard. Say so in the
  docs rather than widening the guard. The hook's refusal of an *agent*
  running `ai-paladin setup` or `ollama pull` is a separate rule
  (`AGENTS.md`) and stays.

Honest limit, unchanged: both scopes are process-level. A listed name is
resolved by the system resolver, so the list bounds which names this
process reaches, not who answers for them.

### Feature request: named commands on target hosts (noted 2026-11-30)

A tool that runs **fixed, named scripts** on declared target hosts, so an
agent can ask for "the status report from `git.example.lan`" without being
given a shell. Design intent:

- **Named, not composed.** Each command is declared in a policy file by a
  person: a name, a target host, the exact script it runs, and typed
  parameters with validation. The model picks a name and fills parameters;
  it never writes a command line. It is not a general shell and must never
  become one.
- **Classes like HTTP methods.** Every command is `read` (reports state),
  `write` (changes state) or `never` (cannot be listed). The posture and
  the internet-access mode decide which classes are offered, the same way
  they decide HTTP methods today.
- **A person confirms every write.** A write runs only after a
  server-issued confirmation for that one run, as model downloads do today.
  No "trust this session" switch.
- **The gates still run.** Parameters pass the keyword gate; output is
  untrusted input to the model; every run is audited with the actor and the
  exact command. The declaration file is a protected path an agent cannot
  edit.
- **No sudo.** AI-Paladin never runs sudo. A command that needs privileges
  is a wrapper the host's administrator installs and owns.
- This conflicts with today's rule in `AGENTS.md` that the model has no way
  to run commands, so it needs Rob's explicit decision before any code.
  Placeholder example: `show-rules` (read) and `reload-rules` (write) on
  `firewall.example.lan`.

### v0.6.0: on-device and on-prem

Two words that stop meaning the same thing:

- **on-device**: an AI running on the developer's own machine, the one
  running VS Code and the router. Today's "on-prem model" is on-device.
- **on-prem**: an AI host on the trusted LAN side of the WAN router or
  firewall, a different machine from the developer's.

What counts as on-prem is a **configurable list of trusted networks**
(subnets, for example `192.0.2.0/24` and `198.51.100.0/24`), not physical
location and not "on the same switch". A device in the same building but on
the WAN side of the router, or on a guest network, is not trusted unless its
subnet is listed. The list is AI-Paladin's own setting, so it works the same
with any firewall product, or none.

Every on-prem AI endpoint needs **its own token and/or TLS** before it is
trusted. Being inside a trusted subnet is necessary, never sufficient.
Ollama has no authentication by default, so anything that can reach its
port can use it; an on-prem Ollama is reached through something that adds a
token or TLS, and AI-Paladin refuses an endpoint configured without either.
This is the "peer identity, not peer address" point from section 5, made a
requirement rather than a later hardening. The trusted-network list and the
endpoint credentials are protected paths an agent cannot edit.

### Future (beyond v0.6.0)

Noted 2026-11-30 at Rob's request. Not scheduled; recorded so v0.5.0 and
v0.6.0 do not foreclose it.

- **Other on-prem AIs on other LAN machines.** More than one on-prem
  endpoint, each named in config, with a per-bot choice of which one to
  use. The model-origin and licence rules apply to each endpoint's models
  exactly as they do on-device, and the keyword gate still runs on the
  developer's machine before any LAN hop.
- **A dedicated, shared large AI server for several developers.** The
  pooled box from section 3: one large machine (for example at
  `198.51.100.10`, placeholder) serving a team. Each developer has their own
  token, so use and audit are per developer, not per address; a fair-share
  queue so one developer cannot starve the rest; and no developer's prompts
  or files are visible to another through the server.
- **The trusted-subnet model, everywhere.** The trusted-networks list from
  v0.6.0 is the single definition of on-prem for every feature that reaches
  another machine, including the named-command tool above. Physical location
  and "same switch" never count.
- **Per-endpoint auth, always.** No endpoint is trusted by address alone:
  each needs its own token and/or TLS, and mutual TLS is the end state
  (section 5, "peer identity, not peer address"). An endpoint that loses its
  credential is refused, not downgraded.

---

## 10. Package log and vulnerability panel

**v0.5.0 is built (2026-11-30): it logs and scans, and blocks nothing.
v0.6.0, which adds blocking, is planned, not built.** Requested by Rob,
2026-11-29. In this section, everything marked v0.6.0, and the install
guard, does not exist yet. What was built differently from the plan is
noted on its todo line below.

**Part of v0.5.0 (decision, Rob, 2026-11-30).** The plan from
`feature/package-log-and-cve-panel` is merged into
`feature/v0.5.0-off-grid-posture` (PR #26), and the v0.5.0 todo list below
is built on that branch, beside the off-grid and sovereign postures. The
v0.6.0 install guard stays out of it.

**Posture names.** This section was first written on 2026-11-29, when
`sovereign` still meant the sealed posture. Since v0.5.0 that posture is
`off-grid`, and `sovereign` means BIG-AI blocked with the web limited to
`internet_access.allow_domains` (see "Postures and the trusted network"
above). The text below uses the v0.5.0 names. What the scan may send in
each posture was decided again by Rob on 2026-11-30: see "What the scan
sends, by posture".

### Split across two releases

Decision (Rob, 2026-11-29): in v0.5.0 the hook **only logs** installs; it
does not block them. Blocking - the install guard - is planned for v0.6.0,
built to the guidance already given for it.

| | v0.5.0 | v0.6.0 |
|---|---|---|
| Package log (`packages.jsonl`) | yes | |
| Sovereign stops refusing `ai-paladin setup` and model downloads (task S1) | yes | |
| Scan, with a switch per scope; nothing sent when off-grid, nor when sovereign unless `api.osv.dev` is allowed | yes | |
| System packages logged and scanned | yes | |
| Top-bar chip, Vulnerabilities panel, links | yes | |
| Explore solutions, Suggest hardening | yes | |
| An AI agent's install of a known-vulnerable version | **logged with its score; a warning notification at high or critical; never blocked** | blocked by default |
| Install guard: block / log-only toggle (default block), maximum-level drop-down, red / blue borders | | yes |
| System install guard (checks the package manager's simulation first) | | yes |
| A reviewed edit adding a known-vulnerable dependency | shown, with a warning on the diff | refused in block mode |

Why this order: v0.5.0 produces the data (what gets installed, what is
known about it, how often a block would have fired) on real work before
v0.6.0 starts refusing things. The v0.5.0 log records, for each install,
whether the v0.6.0 guard *would* have blocked it at each level, so the
default level for v0.6.0 can be chosen from evidence.

Wherever v0.5.0 describes this, it must say so: **v0.5.0 does not stop a
vulnerable install; it records it and tells you.**

### What it is for

Two questions a team should be able to answer from the dashboard:

1. *Which packages came onto this machine through AI work?*
2. *How exposed are we right now, and what do we do about the worst one?*

### What it will and will not cover

Stated first, because this feature is easy to overstate:

- **The package log records what AI-Paladin can see**: package-install
  commands a Claude Code agent asks to run (through the hook), dependency
  changes the on-prem model proposes as reviewed edits, and AI-Paladin's own
  downloads (Ollama, models). It does **not** see a person typing `pip
  install` in a terminal, a package a program fetches for itself, or
  anything done on another machine.
- **A logged command is a request, not proof of what was installed.** The
  hook sees `pip install requests`; it does not see which version or which
  extra packages the package manager chose. Resolved versions come from
  reading lockfiles and the environment afterwards (step 3 below).
- **The vulnerability scan reports what a public database knows** about the
  package versions it is given. No match means "no known vulnerability on
  record", not "safe". It does not find flaws in your own code.
- **Scanning sends package names and versions to an outside service**
  (OSV.dev). That is egress, so nothing is sent in the off-grid posture,
  and in sovereign only when `api.osv.dev` is on
  `internet_access.allow_domains`. Names matching a protected keyword are
  never sent in any posture.
- **In v0.5.0 nothing is blocked.** An install of a known-vulnerable
  version is logged and raises a warning; it still happens.
- **From v0.6.0 the install guard blocks on the route AI-Paladin controls,
  and only there.** It refuses an AI agent's install command, or an on-prem edit
  that adds a dependency, when the named version has a known vulnerability
  above the allowed level. It does not stop a person in a terminal, and it
  rides on the hook, which is a guardrail and not a security boundary
  (section 9). A command with no version pinned cannot be judged before it
  runs; see "Install guard" below.
- **"Suggest hardening" is advice from the on-prem model.** It proposes; a
  person reviews and applies. It never installs, upgrades or removes
  anything itself.

### Design

**Package log.** A new append-only file, `packages.jsonl`, in the log
folder beside `events.jsonl`. One line per package event:

    {"ts": "...", "source": "big-ai" | "on-prem" | "setup",
     "via": "hook:Bash" | "edit:requirements.txt" | "setup:ollama",
     "ecosystem": "PyPI" | "npm" | "crates.io" | "Go" | "apt" | ...,
     "name": "requests", "version": "2.32.3" | null,
     "resolved": true | false, "command": "pip install requests",
     "task_id": "...", "outcome": "asked" | "allowed" | "blocked" | "accepted"}

Where the lines come from:

| Source | How it is seen | Limit |
|---|---|---|
| BIG-AI (a Claude Code agent) | The PreToolUse hook already reads every Bash command. A parser recognises `pip`, `pipx`, `uv`, `poetry`, `npm`, `pnpm`, `yarn`, `cargo`, `go get`, `gem`, `apt`, `dnf`, `brew`. | Request only; no resolved version. Advisory, like the rest of the hook (section 9). |
| On-prem bot | It cannot run commands. A reviewed edit that touches a manifest or lockfile (`requirements.txt`, `pyproject.toml`, `package.json`, `Cargo.toml`, `go.mod`, ...) is diffed for added or changed dependencies; logged when proposed and again when accepted. | Only edits made through AI-Paladin. |
| Setup | Ollama, models and the router package itself, already confirmed and audited. | |

**Vulnerability scan.** `server/vulns.py` asks OSV.dev (`/v1/querybatch`,
no key needed) about each distinct (ecosystem, name, version), and stores
the answer in `vulns.json` in the log folder. It runs when the router
starts, when the package list changes, and on a **Scan now** button; never
more than once an hour by itself. Not a live feed.

What is scanned. Each scope is its own switch under
`vulnerability_scan.scopes`, on the dashboard beside the main scan toggle,
and all are on by default (decision, Rob, 2026-11-29):

| Scope | Setting | Default |
|---|---|---|
| Packages in the package log that have a resolved version | `package_log` | on |
| Manifests and lockfiles in the registered project folder | `project` | on |
| AI-Paladin's own Python environment, and the installed Ollama version | `own_environment` | on |
| System packages (below) | `system_packages.scan` | on |

A scope that is switched off is not read and nothing about it is sent.
Switching a scope off is audited; it reduces what is known rather than
what is protected, so it needs no confirmation, but the panel and the
start-up report say which scopes are off.

**What the scan sends, by posture (decision, Rob, 2026-11-30).** Rob's
words: "Nothing should go to osv in off-grid mode." This replaces the
2026-11-29 rule "nothing is sent when sovereign", which was written when
`sovereign` meant what `off-grid` means now.

| Posture | OSV.dev query | What is shown |
|---|---|---|
| `off-grid` | **never**, for every scope | stored results, marked "off-grid: not refreshed" |
| `sovereign`, `api.osv.dev` **not** on `internet_access.allow_domains` | **never** (same as off-grid) | stored results, marked "sovereign: not refreshed; add api.osv.dev to allow_domains to refresh" |
| `sovereign`, `api.osv.dev` on `internet_access.allow_domains` | yes, as in the postures below | fresh results |
| `slow`, `fast`, `superfast` | yes (when the scan and the scope are on) | fresh results |

The allowlist test uses the same host matching as the egress guard
(`postures.host_on`, so a listed parent domain such as `osv.dev` counts),
and the list after `policy.local.yaml` has narrowed it. Under an armed
sovereign the egress guard would refuse an unlisted host anyway; the check
in code comes first so that no query is even built.

**One switch point (build it this way).** The rule lives in a single,
clearly named function, for example `osv_query_allowed(mode, allow_domains)
-> (bool, reason)` in `server/vulns.py`, with the table above as its
docstring. Every OSV call (scan, the hook's log-only lookup, Scan now, the
system scan) asks it first, and nothing else decides it. If Rob changes the
rule later, that one function and its tests change. Tests: off-grid sends
nothing; sovereign without `api.osv.dev` sends nothing; sovereign with it
queries (OSV mocked); slow, fast and superfast query; in every "nothing"
case no request object is built and the stored results are served marked
stale.

When no query is allowed:

- the panel shows the last results it has, with their date, and says
  which posture stopped the refresh;
- the top-bar chip shows the last known score marked as stale, or
  `CVE not scanned` if there has never been a scan;
- the hook's log-only check (todo 8a) answers from what is already stored
  and never looks anything up; a version with no record is logged as
  `not checked`;
- "Explore solutions" and "Suggest hardening" still work, from stored
  records and the on-prem model, which is on this machine.

The scope of that promise, to be stated wherever it is described: it
covers what AI-Paladin's router sends. An AI agent's own `pip install` or
`apt install` reaches the internet from outside the router's process; in
the off-grid and sovereign postures that is the host firewall's job
(section 5).

A team that never wants names sent, in any posture, switches the scan off
(`vulnerability_scan.enabled: false`, lockable in `policy.yaml`).

**Offline vulnerability database: deferred.** Importing an OSV export by
hand, so an off-grid node still gets results, is **not in v0.5.0**. The
working answer is a later release; Rob has not confirmed it yet
(question 4).

**README note (required, lands with the feature in todo step 14).** The
README section on the scan must carry this, in these or equivalent words:

> **What the vulnerability scan sends, and when it sends nothing.** To
> look up known vulnerabilities, AI-Paladin sends package names, versions
> and the ecosystem or distribution release to OSV.dev. It sends nothing
> else: no file contents, no paths, no project name, and no package whose
> name matches a protected keyword. It is on by default and each scope
> (package log, project folder, AI-Paladin's own environment, system
> packages) has its own switch. **In the off-grid posture it sends
> nothing to anyone. In the sovereign posture it sends nothing unless
> `api.osv.dev` is on `internet_access.allow_domains`.** When it sends
> nothing, it shows the last results it has, marked as not refreshed. To
> never send anything, switch the scan off in Settings or set
> `vulnerability_scan.enabled: false` in `policy.yaml`.

**The switch.** `vulnerability_scan` in `router/policy.yaml`: `enabled:
true` by default, `source: osv`, `lock: false`. A dashboard toggle changes
it for this machine. It is not a protection gate (switching it off loses
information, it does not let data out), so no confirmation; the change is
audited. When the posture allows no query (off-grid, or sovereign without
`api.osv.dev` listed), the panel shows the last result with its date and
says why it is not fresh.

**Install guard - v0.6.0 (decision, Rob, 2026-11-29: a toggle, default
block; not in v0.5.0, which logs only).**
Two settings under `vulnerability_scan.install_guard` in
`router/policy.yaml`, both on the dashboard:

| Setting | Values | Default |
|---|---|---|
| `mode` | `block` or `log-only` | `block` |
| `max_allowed` | the highest severity an install may carry and still go ahead: `none`, `low`, `medium`, `high`, `critical` | to be confirmed (question 8) |

How it decides, for each package in an install command or a proposed
dependency change:

1. The package and its outcome are always written to `packages.jsonl`,
   whatever the mode.
2. The hook asks the router (loopback) what is known about that name and
   version. The router answers from `vulns.json`, querying OSV.dev for a
   version it has not seen (short timeout; no query when `osv_query_allowed()`
   says no).
3. The highest score found is compared with `max_allowed`. At or below it:
   allowed, logged with the score. Above it: in `block` mode the command
   is refused with the CVE, the score and the fixed version in the reason;
   in `log-only` mode it goes ahead and is logged as `over-limit`, with a
   warning notification.

So `max_allowed: medium` lets through anything scoring up to 6.9 (still
logged) and blocks 7.0 and above. `none` blocks any version with a known
vulnerability. `critical` blocks nothing, and is treated as a weakening
like `log-only`.

What it cannot judge beforehand, said plainly in the panel:

- **No version pinned** (`pip install requests`): the version is chosen by
  the package manager at run time. The command is allowed and logged as
  `unresolved`; once the resolved version is read back (todo step 3) it is
  scanned, and an over-limit result raises a critical notification and
  appears in the panel. It is already installed by then.
- **Packages pulled in by other packages**: same, found after the fact.
- **No answer** (sealed, offline, the router not running, a timeout):
  question 9 below.

Changing `mode` to `log-only`, or raising `max_allowed`, reduces
protection: it needs the server-issued confirmation, is audited, and is
reported at start-up as WEAKENED, like switching off the model-origin
rule. `lock: true` in `policy.yaml` removes the dashboard controls.
Tightening needs no confirmation.

**Colours of the controls.** One legend across the dashboard, and each
colour always comes with words, never alone:

| Colour | Means | Used for |
|---|---|---|
| Green | active, working | a scan that ran, a bot that is running |
| Blue | protected, the shield | the guard toggle when it is on (`block`): blue border, "Blocking" |
| Red | vulnerable | the guard toggle when it is off (`log-only`): red border, "Log only - installs are not blocked" |

The `max_allowed` drop-down colours each choice by what it lets in, worst
first: `critical` red, `high` orange, `medium` amber, `low` yellow, `none`
blue (nothing known is allowed: the most protected). The closed drop-down
takes the border colour of the selected level, and the score bands in the
panel and on the top-bar chip use the same red / orange / amber / yellow.

**System packages (decision, Rob, 2026-11-29: the same treatment, with
their own controls).** Packages installed by the operating system's
package manager are logged, scanned and guarded like project packages, as
a separate scope with separate settings, because they behave differently:
there are thousands of them, most were not installed by AI, and fixing one
takes an administrator.

Settings, under `vulnerability_scan.system_packages` in
`router/policy.yaml`, each with a dashboard control:

| Setting | Values | Default |
|---|---|---|
| `log` | on / off: write system-package installs an AI agent asks for to `packages.jsonl` | on |
| `scan` | on / off: scan the system packages installed on this machine | on |
| `install_guard.mode` (v0.6.0) | `block` or `log-only` | `block` |
| `install_guard.max_allowed` (v0.6.0) | `none`, `low`, `medium`, `high`, `critical` | the same default as the project guard |
| `fixable_only` | on / off: count a finding only when the distribution has published a fixed version | on (decided) |
| `lock` | removes the dashboard controls | off |

The toggle and the drop-down look and behave like the project guard's:
blue border and "Blocking" when on, red border and "Log only" when off,
levels coloured red, orange, amber, yellow, blue. Switching to `log-only`,
raising `max_allowed`, or switching `scan` off is a weakening: confirmed,
audited, reported WEAKENED at start-up.

What is read, and how, without sudo:

| Family | Installed packages | What an install would bring in |
|---|---|---|
| Debian, Ubuntu | `dpkg-query` | `apt-get -s install ...` (a simulation: lists every package and version, dependencies included) |
| Fedora, RHEL, Rocky, Alma | `rpm -qa` | `dnf install --assumeno ...` |
| openSUSE | `rpm -qa` | `zypper --non-interactive install --dry-run ...` |
| Alpine | `apk info -v` | `apk add --simulate ...` |
| Arch | `pacman -Q` | `pacman -S --print ...` |

The release (for example Ubuntu 24.04) comes from `/etc/os-release`, and
is part of the query, since a version that is vulnerable in one release is
patched in another.

**System install guard - v0.6.0.** A system package manager can say in advance
exactly what it would install, which a language package manager often
cannot. So for `apt install`, `dnf install` and the like, the guard runs
the simulation, checks every package and version in the result (the one
asked for and everything it pulls in), and decides before anything is
installed. Over the limit in `block` mode: refused, naming the package,
the CVE, the score and the fixed version if there is one. All of it is
logged either way.

AI-Paladin runs the simulation and the read-only queries only. It never
runs sudo, and never installs, upgrades or removes a system package.

**Scanning the installed system.** At start, at most once a day by
itself, and on **Scan now**. A typical desktop has two to three thousand
packages; they are sent in batches. Results are kept apart from project
findings in `vulns.json`.

**In the panel and the top bar.** The Vulnerabilities panel has two
groups, **Project and AI-installed** and **System**, each sorted worst
first, each with its own count. The top-bar chip shows both, so a
long-standing system finding cannot hide a new project one:
`CVE 9.1 critical · system 7.8 high` (decided).

**Ratings.** A distribution often rates a CVE itself (Ubuntu's priority:
negligible, low, medium, high, critical) and not every record has a CVSS
score. The score is used where the record has one; otherwise the
distribution's rating is mapped to the same band and labelled "distro
rating". Nothing is guessed.

**Explore solutions and Suggest hardening for a system package.** The
explanation is the same dialog. The hardening suggestion is a command for
an administrator, shown as text with a Copy button, for example
`sudo apt install --only-upgrade openssl`, plus where it applies a note
that the fix needs a reboot or a subscription (Ubuntu Pro / ESM).
AI-Paladin does not run it.

Limits, stated in the panel:

- **Coverage depends on the distribution.** OSV.dev carries Debian,
  Ubuntu, Alpine, Rocky, AlmaLinux, Red Hat and SUSE records. On a
  distribution it does not cover (Fedora and Arch at the time of writing;
  to be re-checked when built), system packages are logged and the panel
  says "not scanned on this distribution". The guard then follows the
  "no answer" rule (question 9).
- **Snap, Flatpak and AppImage** are logged when an agent asks for them,
  and not scanned.
- **Software installed by hand** (a tarball, `make install`, a vendor
  script) is invisible to the package manager and so to this scan.
- **The kernel that is running** may be older than the one installed; the
  panel says so when they differ.
- **It reports the package version**, not whether the vulnerable feature
  is in use or reachable.

**Severity.** Each finding carries its CVSS base score (0.0 to 10.0) and
band (low / medium / high / critical) from the database record. Where a
record has no score, it is shown as "unscored", sorted after scored ones,
and never guessed.

**Top bar.** A chip beside the posture chip: `CVE 9.1 critical`, the
highest score among open findings; `CVE none known` when there are none;
`CVE not scanned` when the scan is off or has never run. Colour plus text,
never colour alone.

**"Addressed".** A finding stops counting when either:

- a rescan no longer matches (the package was upgraded or removed), or
- a person marks it *accepted* or *not applicable* with a written reason.
  That is audited, shown in the panel with who and why, counted on the chip
  (`CVE 6.5 medium, 1 accepted`), and reported at start-up like other
  reductions in protection.

So with scores 3, 6, 5, 6, 9: fix the 9 and the chip shows 6.

**The panel.** A third fold-away menu, **Vulnerabilities**, beside Settings
and Metrics: findings sorted worst first, each with the package, the
version found, the fixed version if one exists, where it was seen (which
log line or file), and a link to the CVE record (osv.dev, with the NVD and
GitHub advisory links the record carries). Also the path of
`packages.jsonl` and `vulns.json`, the time of the last scan, and the
**Scan now** button.

**Explore solutions.** Opens a dialog for the highest open finding (and any
others at the same score): what the flaw is, which versions are affected,
what fixes it, taken from the database record word for word and labelled
as such. Below it, optionally, a plain-language explanation from the
on-prem model, labelled as the model's reading. On-prem only: the
dependency list is not sent to BIG-AI.

**Suggest hardening.** Asks the on-prem model for a way to close the
finding, given the record and the manifest. Where the record names a fixed
version, the suggestion includes the exact manifest change as a **reviewed
edit** (the v0.4.0 flow: a diff, Accept or Reject). Other suggestions
(a configuration change, removing the dependency, a compensating control)
are text. Nothing is run. Labelled as advice.

### Todo list - v0.5.0: log, scan, show

Built on `feature/v0.5.0` (base `development`, label `v0.5.0 release
target`), as feature branches merged into it: `-sovereign-allows-setup`
(S1), `-package-log` (1 to 5), `-cve-scan` (6 to 9), `-system-packages`
(13a to 13c), `-vulnerabilities-panel` (10 to 13, 13e, 13f) and
`-docs-version` (14, 15).
Steps marked **(gate)** change a gate file or the hook and need Rob's
review. Nothing in this list blocks an install.

Rules for whoever builds it (from `AGENTS.md`): new settings in
`router/policy.yaml` are added as features, never by weakening an existing
gate, and never edited to make a test pass; `security/policies/` is not
loosened. Tests never reach the real network: OSV.dev, package managers and
Ollama are stood in for. No real hosts, addresses or machine names in code,
tests, docs or commit messages: placeholders only (RFC 5737 addresses,
`.example.lan`, `example.com`). Run the full test suite before each push.

- [x] 0. Question 4 (offline database) asked again when v0.5.0 started:
      still **deferred to a later release**, and **not yet confirmed by
      Rob** (2026-11-30). Not built in v0.5.0; do not treat the working
      answer as his decision.
- [x] S1. **Sovereign stops refusing setup and model downloads (decision,
      Rob, 2026-11-30, "The setup should not block things.").** Today the
      code on this branch refuses them under sovereign as under off-grid:
      `server/downloads.py` (`request`, the `egress_guard.is_armed()`
      check), `server/setup_flow.py` (`sealed()`), and
      `setup_cmd.sealed_by_policy()` (uses `postures.blocks_bigai`).
      Change them so that only off-grid (sealed, armed or pinned) refuses;
      sovereign allows, with the same per-download confirmation, audit and
      package-log line (step 5). Update the docstrings, the tests in
      `tests/test_downloads.py`, `tests/test_setup_ollama.py`,
      `tests/test_setup_window.py` and `tests/test_postures.py` (add: a
      sovereign-pinned and a sovereign-armed node may download; off-grid
      still may not), `AGENTS.md` ("never while the off-grid or sovereign
      posture is armed" becomes off-grid only), README, CHANGELOG and the
      dashboard / setup-window text. State the limit: under an armed
      sovereign the router's own Ollama archive download still passes the
      egress guard's allowlist; do not widen the guard. Keep the hook's
      refusal of an agent running `ai-paladin setup` or `ollama pull`.
      Do not touch the named-command tool roadmap item.
- [x] 1. `bus/packages.py`: the `packages.jsonl` writer and reader, the
      record format above. No rotation, in line with the other logs in the
      folder (none of them rotate); the reader looks at the last 8 MB.
      `/api/metrics` lists the file.
- [x] 2. **(gate)** Package-command parser (`security/package_commands.py`)
      and its call from the hook: recognise install commands for the
      package managers listed above, log each package as `asked` plus the
      hook's verdict. The hook's decisions do not change. Fixtures for
      every manager, including several packages per command, version pins,
      `-r requirements.txt`, and commands inside `bash -c`.
- [x] 3. Resolved versions: after an allowed install, read the lockfile or
      environment the command names (`*.dist-info` folders,
      `node_modules`, `package-lock.json`, `Cargo.lock`, `go.mod`,
      `Gemfile.lock`, the dpkg status file) and write `resolved` lines
      (`security/installed.py`). **(gate)** Built without a PostToolUse
      entry: an allowed install with no version is noted in
      `packages-pending.json`, and the version is read back at the hook's
      next call, or by the router when it scans. That leaves the installer
      and its uninstall manifest unchanged, and works on an existing
      install without running `--install` again. Limit: it reports what is
      on disk when it looks, in the places it looks; dnf, zypper, apk,
      pacman, brew, snap and flatpak are not read back here.
- [x] 4. Manifest diffing in `nodes/edits.py`: dependency changes in a
      proposed edit are logged at proposal and at acceptance.
- [x] 5. Setup downloads (Ollama, models) written to the package log as
      well as the audit log, in every posture that allows them (after S1,
      sovereign included). The log line carries no version (Ollama is
      fetched as `latest`; a model tag is not a version): the scan reads
      the installed Ollama's version from the running program (step 7).
      Models have no records in the vulnerability database and are logged
      only.
- [x] 6. **(gate)** `vulnerability_scan` in `router/policy.yaml` and the
      notification topic `vulns`; the per-machine override in its own
      settings file, `vulnerability_scan.yaml` in the settings folder
      (`local_models.yaml` is rewritten by the model settings, which would
      drop it).
- [x] 7. `server/vulns.py` (with `server/osv.py`, the client, and
      `server/cvss.py`, the score): inventory (log, project manifests, own
      environment), the OSV batch query, `vulns.json`, the hourly limit,
      the posture rule in one function, `osv_query_allowed()` (see "What
      the scan sends, by posture"), protected-keyword names withheld, CVSS
      score and band, "unscored". Tests stand in for the network. The score
      is calculated from a CVSS v3.0 / v3.1 vector; a record with only a
      stated rating gets its band and no number; a record with only a
      CVSS v4 or v2 vector is "unscored" (their scores are not calculated
      here). What is sent is counted as egress in the metrics.
- [x] 7a. Scope switches (`scopes.package_log`, `scopes.project`,
      `scopes.own_environment`): an off scope is not read and not sent;
      the panel and start-up report list which are off. Posture tests:
      with off-grid armed, and with sovereign armed and `api.osv.dev` not
      on `allow_domains`, no query is built for any scope and the stored
      results are served marked stale; with sovereign and `api.osv.dev`
      listed, and in slow, fast and superfast, the (mocked) query is made.
- [x] 8. Accepting a finding: `POST /api/vulns/accept` with a reason,
      audited, reported at start-up; undo.
- [x] 8a. **(gate)** Log-only check in the hook: for each package in an
      install command, ask the router what is known about that version and
      write the highest score to `packages.jsonl`, with `would_block_at`
      (the lowest `max_allowed` level at which the v0.6.0 guard would have
      refused it). A warning notification at high or critical. **The
      hook's allow / refuse decision does not change in v0.5.0.** A test
      that a known-critical pinned install is allowed and logged.
      `would_block_at` is written as the list of `max_allowed` levels at
      which the guard would refuse it (a critical one:
      `[none, low, medium, high]`), so each candidate default can be
      counted directly. The hook has no API token, so the router writes a
      single-purpose token for `POST /api/vulns/check` to
      `hook-endpoint.json` in the log folder (readable by this user only).
- [x] 8c. High or critical versions found after the fact (unpinned
      installs, packages pulled in by others, once the resolved version is
      read back): a critical notification and a marked row in the panel.
- [x] 9. API: `GET /api/vulns`, `POST /api/vulns/scan`,
      `GET /api/packages`; also `POST /api/vulns/settings`,
      `/api/vulns/accept` and `/api/vulns/check`.
- [x] 10. Dashboard: the top-bar chip; the Vulnerabilities fold-away panel
      with links; the scan toggle and the per-scope switches in Settings; state remembered like the
      other two menus. VS Code side bar: the chip only.
- [x] 11. **Explore solutions** dialog: the record, then the optional
      on-prem explanation.
- [x] 12. **Suggest hardening**: the on-prem prompt, the reviewed edit for
      a fixed version, text for anything else.
- [x] 13. Status-bar item in the extension shows the highest score beside
      the posture.
- [x] 13a. **(gate)** `system_packages` settings in `policy.yaml` for
      v0.5.0: `log`, `scan`, `fixable_only`, `lock`, and their per-machine
      overrides. (The guard settings come in v0.6.0.)
- [x] 13b. `server/syspkgs.py`: the distribution and release from
      `/etc/os-release`; the installed-package reader for each family
      (injectable, like `hwprobe.System`, so tests need no real package
      manager); source-package names for Debian and Ubuntu. Built for the
      distributions whose release names were checked against the OSV
      schema on 2026-11-30: Debian, Ubuntu, Alpine, Rocky Linux and
      AlmaLinux (all filed under source-package names). dpkg and apk are
      read from their database files, rpm through `rpm -qa`. **Not yet
      scanned, and reported as such, never as clean:** Red Hat, SUSE and
      openSUSE (the database has records, under release names this
      version does not derive), Fedora and Arch (no records). openSUSE,
      zypper and pacman readers are a later release.
- [x] 13c. System scan: batched OSV queries by release, the once-a-day
      limit, `fixable_only`, the distribution-rating mapping, the
      "not scanned on this distribution" state, the running-kernel note.
- [x] 13e. Dashboard: the System group in the panel, its scan switch, and
      the two-part top-bar chip.
- [x] 13f. Suggest hardening for system packages: the administrator's
      command as text with Copy; reboot and subscription notes.
- [x] 14. Docs: README (including the required note on what the scan
      sends, that it sends nothing in the off-grid posture, and nothing in
      sovereign unless `api.osv.dev` is allowed), AGENTS.md (what the log covers and does not; scan
      is egress; advice is advice), manual slides, CHANGELOG, HANDOFF.
      The docs say that v0.5.0 logs vulnerable installs and does not
      block them.
- [x] 15. Live check on a project with a known-vulnerable pinned
      dependency: the chip shows it, the install is logged with its score
      and not blocked, the upgrade edit clears it, the chip drops to the
      next one. Version 0.5.0. Done 2026-11-30 as a script against the
      live database, with two public package names in a throwaway project
      and the own-environment and system scopes off: `CVE 9.8 critical`,
      then `CVE 7.5 high` after the worst package was moved to its fixed
      version; a pinned version the shipped allowlist permits came back
      "known, medium" with `would_block_at: [none, low]`. It also showed
      that the database holds two records for many flaws, which are now
      merged into one finding. Not done live: the same in a browser, the
      on-prem model's advice, the reviewed edit in VS Code, and a real
      system scan. Those are in `HANDOFF.md`, item (j).

### Scan depth: mod-scan and full-sys-scan (v0.5.0, planned, not built)

**Planned 2026-11-30, after the first real scan. To be built on
`feature/v0.5.0` before v0.5.0 is released.** Nothing in this subsection
exists yet. It came from what that scan showed: a full system scan sends
the names of a few thousand packages, matches about twelve thousand
records and takes minutes, which is too much to do by default.

**Decided (Rob, 2026-11-30)**

1. **A preference with two values, `mod-scan` (the default) and
   `full-sys-scan`.** "mod" is for *modified*: what a developer changed or
   brought in by using AI to code and ask questions, whether through BIG-AI
   or the on-device or on-prem AI.
2. **mod-scan looks up** the project folder's manifests and lockfiles,
   everything in the package log, and AI-Paladin's own pip-installed
   packages. **No installed system packages.** This replaces the
   2026-11-29 decision that the system scan is on by default.
3. **full-sys-scan also looks up every installed system package**, by
   itself **once a week** (it was once a day), reading every matched record
   in the background.
4. **Four scan buttons** in the Vulnerabilities panel, each running one
   scan now:

   | Button | Looks up | Sends |
   |---|---|---|
   | Scan mod | Project, package log, AI-Paladin's own packages | Those names and versions |
   | Scan AI-installed system packages | Only the system packages an AI agent asked to install (the apt, dnf and similar lines in the package log) | Those names and versions, with the release |
   | Scan fixable system | Every installed system package; shows findings with a published fix | The whole system package list |
   | Scan full system | Every installed system package; shows everything | The whole system package list |

5. **In mod-scan the three system buttons ask first.** The confirmation
   says how many package names and versions will be sent to OSV.dev and
   that it can take several minutes. It runs once and does not change the
   preference. The results stay on screen with their date.
6. **A "Suggest fixable" button** that prepares every fix at once: for
   project packages, one reviewed edit per dependency file, moving each
   package to its fixed version, to accept or reject as a diff; for system
   packages, one upgrade command for an administrator, with Copy.
   **It prepares; it applies nothing.** AI-Paladin installs and upgrades
   nothing and runs no sudo, as now.
7. **How that button looks:** glowing green with a heartbeat animation;
   while it is preparing the fixes, a purple circle around it.
8. **For v0.7.0:** when the router can write project files (section 11),
   Suggest fixable applies the project fixes itself, **after** preparing
   them and **after a confirmation dialog** that lists what will change.
   System packages still get a command to copy.
9. **This goes in v0.5.0.**

**Words (Rob, 2026-11-30).** *On-device* is the AI on this machine.
*On-prem* may be another AI server at the same site, a topology slated for
a later release (see "v0.6.0: on-device and on-prem" above). Neither is
BIG-AI. New text for this feature says "on-device" where it means this
machine.

**Design (a proposal, for Rob's review)**

- **The setting.** `vulnerability_scan.depth: mod-scan | full-sys-scan` in
  `router/policy.yaml` (a gate file), default `mod-scan`, with the
  per-machine choice in `vulnerability_scan.yaml` and `lock` as for the
  other scan settings. Changing it to `full-sys-scan` sends more, so it
  takes a confirmation that says what will be sent, and is audited.
  Changing back needs none.
- **What depth changes, and what it does not.** Depth decides what runs by
  itself. The posture rule is unchanged and comes first for every button
  and every automatic scan: nothing under off-grid, nothing under
  sovereign unless `api.osv.dev` is allowed. Names matching a protected
  keyword are never sent.
- **The existing system switches.** `system_packages.scan` stays as
  "system scanning is permitted at all" (an organisation can lock it
  off, and then the three system buttons are refused); `fixable_only`
  stays as the counting rule; `log` is unchanged. See question 1.
- **Scan AI-installed system packages.** The package log gives the names
  an agent asked for; the installed version and its source package are
  read from the package manager's database, as the system scan reads
  them. Only those are asked about. A name that is not installed is
  listed as "asked for, not installed".
- **Scan fixable system** costs the same as the full scan. Whether a fix
  exists is only in the record, so every matched record still has to be
  read, and the whole package list is still sent. What differs is what is
  shown. That is said on the button's confirmation. See question 2.
- **In mod-scan the System group** shows the last one-off result, if
  there is one, marked with its date and "not kept up to date", or "not
  scanned (mod-scan)". The chip's system half says the same. Never
  "none known" for something that was not looked up.
- **Suggest fixable, project packages.** No model is needed for the
  version change itself: where a package is pinned in a dependency file
  and the record names a fixed version, the edit is the pin moved to the
  lowest version that clears every known finding for that package. It
  goes through `nodes/edits.py` like any proposal, so it is a diff a
  person accepts in the editor; in a browser without the editor it is
  shown with Copy, as today. A package that is not pinned in a file a
  person edits (only in a lockfile, or unpinned) gets text, not an edit.
  Each edit says that a newer version may change behaviour and should be
  tested.
- **Suggest fixable, system packages.** One command for the distribution's
  package manager covering every package with a published fix, built by
  `server/advice.py` with the same name checks as the single-package
  command, plus the restart and subscription notes.
- **The button.** It shows the count in words ("Suggest fixable (12)") and
  is disabled, without the glow, when nothing is fixable. Green and the
  heartbeat mean there is something to do; the purple ring and the word
  "Preparing" mean it is working; both colours are already in the
  dashboard's legend (green: active; purple: planning). The animation
  stops for anyone whose system asks for reduced motion, and the state is
  always also in words.

**Todo list** (continues the v0.5.0 list; each step one commit with tests)

- [ ] 16. **Before any code: ask Rob the questions below.**
- [ ] 17. **(gate)** `vulnerability_scan.depth` in `policy.yaml`, default
      `mod-scan`; the per-machine choice; the confirmation for
      `full-sys-scan`; the start-up line. The system scan by itself only in
      `full-sys-scan`, once a week.
- [ ] 18. `vulns.scan()` takes what to scan: `mod`, `system-ai`,
      `system-fixable`, `system-full`. One-off system scans in mod-scan,
      behind a server-issued confirmation that states the count. The
      posture rule first, for each.
- [ ] 19. The AI-installed system scan: names from the package log,
      versions and source packages from the package manager's database,
      "asked for, not installed".
- [ ] 20. The System group and the chip in mod-scan: the dated one-off
      result or "not scanned (mod-scan)".
- [ ] 21. `advice.py`: every fixable project package as reviewed edits
      per dependency file (the lowest version that clears every known
      finding), and one administrator's command for every fixable system
      package. Nothing is run.
- [ ] 22. Dashboard: the depth toggle in Settings, the four scan buttons
      with their confirmations, Suggest fixable with the green heartbeat
      and the purple ring while preparing, reduced motion respected, every
      state in words.
- [ ] 23. Docs: README (the note on what is sent now starts from
      mod-scan), `AGENTS.md`, the manual slides 23 and 24 and their PDF,
      CHANGELOG, HANDOFF.
- [ ] 24. Live check on Rob's machine: mod-scan sends no system package;
      each system button asks, then runs once; full-sys-scan reads to the
      end; Suggest fixable prepares edits and a command and changes
      nothing.

**Open questions (to ask Rob before step 17)**

1. **`system_packages.scan` beside `depth`**: keep it as "permitted at
   all" (the proposal), or drop it and let `depth` and the buttons be the
   whole control?
2. **Scan fixable system** sends and reads exactly what the full scan
   does, and only shows less. Keep it as its own button, as decided, or
   make it a view of the full scan?
3. **Suggest fixable without VS Code**: in a browser the project edits can
   only be copied until v0.7.0. Acceptable for v0.5.0?
4. **Which fixed version**: the lowest that clears every known finding
   (the proposal), or the newest the record names?
5. **Should mod-scan include AI-Paladin's own packages when they were not
   brought in by AI work?** They are in it as decided; on a pip install
   that is about twenty packages.

### Todo list - v0.6.0: the install guard

Built on v0.5.0, to the decisions recorded under "Install guard" and
"System install guard" above: a block / log-only toggle that defaults to
block, a maximum-level drop-down, blue border when blocking and red when
not, and the same again for system packages.

- [ ] 0. **Before any code: ask Rob the tabled v0.6.0 questions again**
      (questions 8, 9 and 10; see the end of this section), bringing the
      v0.5.0 log's `would_block_at` figures for the default level. Rob
      tabled them on 2026-11-29. Do not treat the working answers as his
      decisions.
- [ ] 1. **(gate)** Install guard: `install_guard` (`mode`,
      `max_allowed`, `lock`) in `policy.yaml`; `POST /api/vulns/check` on
      the router; the hook asks it for each package in an install command
      and refuses over-limit versions in `block` mode; the same check for
      a dependency added by a reviewed edit (`edits#vulnerable-dependency`).
      Every decision logged. Tests: each `max_allowed` level against scores
      on both sides of the line, `log-only`, unpinned, unscored, no answer.
- [ ] 2. Weakening the guard (to `log-only`, or a higher `max_allowed`)
      needs the confirmation challenge, is audited, and is reported
      WEAKENED at start-up; `lock` removes the controls.
- [ ] 3. **(gate)** System install guard: the parser recognises system
      package commands (with and without `sudo`); the router runs the
      package manager's simulation, checks every package in the result,
      and the hook refuses over-limit installs in `block` mode. Fixtures
      for each family's simulation output.
- [ ] 4. **(gate)** System guard settings in `policy.yaml`:
      `system_packages.install_guard` (`mode`, `max_allowed`), with the
      same weakening rules.
- [ ] 5. Dashboard, install guard (project and system, one set of controls each): the block / log-only toggle with a
      blue border and "Blocking" when on, a red border and "Log only" when
      off; the `max_allowed` drop-down with its choices coloured red,
      orange, amber, yellow, blue; the colour legend; every colour paired
      with text and checked for contrast.
- [ ] 6. A reviewed edit that adds an over-limit dependency is refused in
      block mode (`edits#vulnerable-dependency`), and shown with a warning
      in log-only mode.
- [ ] 7. Docs, manual slides, CHANGELOG, HANDOFF: what the guard blocks,
      what it cannot judge beforehand, how to turn it down and what that
      reports. Version 0.6.0.
- [ ] 8. Live check: a pinned known-critical install is refused with the
      CVE and the fixed version in the reason; log-only lets it through
      and shows the red border; raising the level asks for a confirmation
      and the start-up report says WEAKENED; a system install whose
      simulation includes an over-limit package is refused.

### Open questions for Rob

**Tabled (Rob, 2026-11-29).** The undecided questions below (4, and 8 to
10; 4 was raised again on 2026-11-30 and is still deferred) are set aside until work on each release begins, so v0.4.0 can be
finished first. They are to be **asked again at that point**: question 4
when v0.5.0 starts, questions 8 to 10 when v0.6.0 starts. That is step 0
of each todo list. The working answers are recommendations to bring to
that conversation, not decisions.

**For v0.5.0.** All decided. Question 4 was raised again on 2026-11-30
and stays deferred to a later release, not yet confirmed by Rob.

1. **What to scan by default. Decided (Rob, 2026-11-29):** all three
   project scopes - the package log, the registered project folder, and
   AI-Paladin's own environment - each on by default and each with its
   own switch. System packages are a fourth scope with its own switch.
2. **Sending names to OSV.dev. Decided (Rob, 2026-11-29), posture rule
   decided again (Rob, 2026-11-30):** on by default, switchable off.
   Off-grid sends nothing; sovereign sends only when `api.osv.dev` is on
   `internet_access.allow_domains`; slow, fast and superfast query
   normally. See "What the scan sends, by posture" above.
3. **Blocking installs. Decided (Rob, 2026-11-29):** log only in v0.5.0;
   the install guard is v0.6.0.
4. **Offline database** for off-grid nodes (import an OSV export by
   hand). **Deferred to a later release; not in v0.5.0** (raised again
   2026-11-30; the deferral is the working answer and Rob has not
   confirmed it yet).
5. **`fixable_only` for system packages. Decided (Rob, 2026-11-29):** on. Most
   machines carry dozens of system CVEs the distribution has not fixed or
   has judged minor; counting them would leave the chip red with nothing
   the team can do. Off shows everything.
6. **The top-bar chip with two scopes. Decided (Rob, 2026-11-29):** both
   (`CVE 9.1 critical · system 7.8 high`).
7. **Sending the whole system package list to OSV.dev. Decided (Rob,
   2026-11-29):** on by default as with project packages, under the same posture rule as question 2, with its
   own switch so a team can scan projects but not the system.

**For v0.6.0 (the install guard).** Decided: a toggle, default block, a
maximum-level drop-down, the colour rules, and the same for system
packages. The rest are **tabled; re-ask when v0.6.0 starts**, with what
the v0.5.0 log shows:

8. **The default for `max_allowed`.** Working answer: `medium` (blocks
   high and critical, 7.0 and up). `high` blocks only critical and
   interrupts less; `none` blocks any known vulnerability and will stop a
   lot of ordinary installs.
9. **When the guard cannot get an answer** (sealed, offline, router not
   running, a timeout), in `block` mode. Working answer: allow and log as
   `not checked` with a warning, with a setting (`on_unknown: block`) for
   teams that want it strict. Refusing by default would stop every install
   whenever OSV.dev is slow.
10. **Unscored findings** (a record with no CVSS score). Working answer:
    over the limit unless `max_allowed` is `critical`, since an unscored
    record is still a known vulnerability.

---

## 11. The on-prem coding agent: writing inside a workspace

**Planned, not built (requested by Rob, 2026-11-30). v0.7.0 lets the
on-prem model read, search and edit files inside a workspace, in steps;
v0.8.0 adds running commands.** Nothing below exists yet. Nothing here is
for BIG-AI: this is the on-prem model working on this machine.

### What it is for

Today the on-prem model proposes one answer's worth of edits to files the
router picked for it, and every edit needs a click in VS Code (v0.4.0,
`nodes/edits.py`). The aim is the way of working people know from a
coding assistant in the editor: ask for a change, and the assistant looks
around the project, edits the files it needs to, checks its work and
carries on, inside limits a person set.

### Where it starts from (v0.5.0)

| | Today | v0.7.0 |
|---|---|---|
| Which files the model sees | A few the router ranks against the prompt | It lists, reads and searches the workspace itself |
| How many turns | One answer | A loop, with a step budget and a Stop button |
| Where an edit may land | Anywhere in the project folder, minus a deny list | Only in directories a person listed, and the scratch folder |
| How an edit is applied | A click per edit, in VS Code only | By mode: Ask, Accept edits, Plan |
| Who writes the file | The VS Code extension | The router (so it works with pip install alone) |
| Commands | None | None (v0.8.0) |

### Decided (Rob, 2026-11-30)

1. **Three modes, like a coding assistant's.** *Ask*: a diff and a click
   for every edit; the default. *Accept edits*: edits inside the writable
   directories are applied without a click, each one logged and undoable.
   *Plan*: read only; the model proposes a plan and writes nothing.
2. **v0.7.0 is read, search, edit and loop.** Running commands is v0.8.0.
3. **The allowed directories live in `ai-paladin.code-workspace`**, a VS
   Code workspace file at the project root, and it must work without VS
   Code: someone who only ran `pip install` gets the same thing in the
   browser console.
4. **The router writes accepted edits itself**, only inside the listed
   directories and the scratch folder, after its checks. VS Code becomes
   an optional front end.
5. **No workspace file yet: scratch only.** Nothing in the project is
   writable until a person creates the file.
6. **Writable directories are inside the project folder only.** Listing a
   directory outside it (a sibling repository, a shared folder) is a
   multi-repository feature for a release after v0.8.0.
7. **The scratch folder is inside the project and gitignored, always.** A
   toggle says who looks after it: the VS Code extension (the default) or,
   when the toggle is off, the router itself, which is what a pip-only
   install uses. Its path can be changed in the console's Settings.

### Two rules this changes

Both are in `AGENTS.md` today, and both are replaced, not dropped. They are
rewritten when the code is, not before.

| Rule today | From v0.7.0 |
|---|---|
| "The router never writes a project file." | The router writes a project file only through one module, only inside a writable directory or the scratch folder of an approved workspace file, and never unasked: after a person's Accept, or in Accept-edits mode a person switched on. |
| "Do not add an auto-accept." | Accept-edits mode is the only one. A person switches it on, with a confirmation; it is audited, shown in the header the whole time, and off again at every start. It never covers a file outside the writable directories, the workspace file, or the exceptions below. |

Unchanged: the model cannot run commands (v0.7.0), cannot change the
posture, and never works through BIG-AI here.

### Design (a proposal, for Rob's review)

**The workspace file.** `ai-paladin.code-workspace` at the project root.
VS Code opens it as a workspace; the router reads the same file. It is JSON
with comments, as VS Code writes it.

    {
      "folders": [{ "path": "." }],
      "settings": {
        "aiPaladin.workspace": {
          "writable": ["src", "tests", "docs"],   // relative to this file
          "readOnly": ["vendor"],                 // readable, never written
          "hidden":   ["secrets", "*.pem"],       // not read at all
          "scratch":  { "path": ".ai-paladin/scratch",
                        "managedByExtension": true }
        }
      }
    }

- Paths are relative to the file, and after links are resolved each must
  be inside the project folder. Anything else is refused when the file is
  read, with the reason.
- Never writable, whatever the file says: the workspace file itself,
  `.git` internals, credential paths, Claude Code's settings, AI-Paladin's
  own settings, logs, policy files and hook code. `commands.yaml`
  `write_scope.deny` still applies on top.
- **The mode is not in the file.** A repository could otherwise switch on
  Accept edits for whoever cloned it.

**A workspace file is trusted per machine, not because it is in the
folder.** The file travels with the repository, so a cloned project could
list everything as writable. The router therefore uses a workspace file
only after a person on this machine has approved it: the console shows
the writable list, the person confirms (a server-issued confirmation),
and the router records the file's checksum in the user's settings folder.
If the file changes, it is not in force until approved again; until then
the last approved list is used, narrowed to what both allow. Approval is
audited.

**Creating the file.** Three ways to the same result, each showing the
list before anything is saved: `ai-paladin workspace init` in a terminal,
a button in the console, and a command in the extension. The proposal is
the project's source folders it can recognise, never the whole tree by
default, and never a hidden or credential path.

**Enforcement, in code.** A new `ai_paladin/router/workspace.py` reads and
checks the file and answers one question: may this path be written? Every
write asks it. A new `ai_paladin/nodes/apply.py` is the **only** module
that writes a project file (a test holds every other module to that, as
one holds `edits.py` today). Before a write it re-checks the path, that
the file is still the one the edit was made against (checksum), and the
mode; it writes to a temporary file and renames; it keeps the previous
content so the edit can be undone; and it records the write.

**The model's tools.** Offered through Ollama's tool calling, to a model
whose catalog entry has the `tools` capability:

| Tool | Does | Limits |
|---|---|---|
| `list_files` | Names under a folder | Inside the workspace; hidden paths left out |
| `read_file` | A file's text, or a range of lines | Text files of a bounded size; credential files and hidden paths refused |
| `search` | Lines matching a pattern | The same files `read_file` may read; a bounded number of results |
| `edit_file` | Replace exact text in a file | The file must be writable; the text must match once; goes through `apply.py` by mode |
| `write_file` | Create a file | The same |

No tool deletes, moves or renames a file in v0.7.0, and none runs a
command. A model without the `tools` capability keeps today's one-answer
edit blocks. Everything a tool returns goes through the gates files
already go through (protected paths, credential withholding); the work
stays on this machine, so the keyword gate has nothing to stop from
leaving, but reads are still logged.

**The loop.** The router runs the model, carries out its tool calls, hands
back the results, and repeats until the model answers without a tool call
or a budget is reached: a maximum number of steps, of files read, of
files changed, and of bytes written, per task, set in policy and lowered
per machine. A Stop button ends it between steps. Each step is on the
event stream, so the console shows what is being read and changed as it
happens.

**Modes.**

| Mode | Read tools | An edit inside a writable directory | The scratch folder |
|---|---|---|---|
| Ask (default) | yes | Shown as a diff; applied on Accept | Written without a click |
| Accept edits | yes | Applied, logged, undoable; shown as it happens | Written without a click |
| Plan | yes | Not offered; the model writes a plan as text | Not written |

Accept edits never applies without a click: an edit to a dependency file
(it goes through the package log, and from v0.6.0 the install guard), an
edit that creates a file outside a directory that already has files, or
more than the per-task budget. Those fall back to Ask. Switching the mode
on is a lowering of protection: confirmed, audited, shown in the header
with a colour and a word, and reset to Ask when the router starts.

**Undo.** Every applied edit can be undone from the console, one at a
time or all of a task's at once, as long as the file has not changed
since. The previous contents are kept in the log folder, not in the
project.

**The scratch folder.** `.ai-paladin/scratch/` by default, inside the
project, with a `.gitignore` entry for it. With `managedByExtension` on
(the default) the VS Code extension creates the folder and the ignore
entry; off, the router does, which is the pip-only path. It is the one
place the model may write without a click in Ask mode. It has a size
budget and a Clear button. Changing its path is a console setting, saved
in the workspace file, and the new path must still be inside the project.

**With and without VS Code.** The same checks and the same writer either
way. With the extension, the diff opens in the editor and Accept there
tells the router to apply it. Without it, the diff, Accept, Reject and
Undo are in the browser console.

### What it will and will not do

Stated first wherever this is described:

- **The directory list is enforced by the router, for the router's own
  writes.** It is not an operating-system sandbox. It does not limit a
  person, another program, or a Claude Code agent (that is the hook's
  job).
- **A wrong edit is still a wrong edit.** The checks are about where an
  edit lands, not whether it is correct. In Accept-edits mode nobody has
  looked at it yet; undo and version control are what you fall back on.
- **Smaller models are worse at this.** How well the loop works depends on
  the on-prem model; that has to be measured, not assumed (todo 14).
- **The Accept click proves a client asked, not that a person did.** Any
  program running as this user can reach the router on loopback
  (`api_guard`). A router that can write files makes that limit matter
  more; see question 1.

### Todo list - v0.7.0

Each step is one commit with its tests, on feature branches merged into
`feature/v0.7.0`. Steps marked **(gate)** change a gate file or a rule in
`AGENTS.md` and need Rob's review. Tests never touch a real project: they
work in temporary folders.

- [ ] 0. **Before any code: ask Rob the open questions below again.** The
      answers in this section marked "proposal" are recommendations, not
      his decisions.
- [ ] 1. `router/workspace.py`: read `ai-paladin.code-workspace` (JSON with
      comments), check every path, the never-writable list, and "may this
      path be written / read". Fixtures for links out of the project,
      `..`, absolute paths, the file listing itself.
- [ ] 2. Per-machine approval of a workspace file: the checksum record in
      the settings folder, the confirmation, re-approval when the file
      changes, the audit lines. No file, or an unapproved one: scratch
      only.
- [ ] 3. `ai-paladin workspace init | show | approve` in the terminal, and
      the same in the console: a proposed writable list, shown before it
      is saved.
- [ ] 4. **(gate)** `nodes/apply.py`, the only writer: path, checksum and
      mode re-checked; temporary file and rename; the previous content
      kept for undo; `edits.jsonl` in the log folder. A test that no other
      module writes a project file. `AGENTS.md`: the two rules rewritten
      as in "Two rules this changes".
- [ ] 5. `nodes/edits.py`: an edit must land in a writable directory or
      the scratch folder; today's checks stay.
- [ ] 6. Accept and Reject through the router (`POST /api/edits/apply`),
      so the browser console can apply an edit; the extension calls the
      same thing. Undo, per edit and per task.
- [ ] 7. The read tools (`list_files`, `read_file`, `search`) behind the
      same gates as corpus reads, with `hidden` and `readOnly`.
- [ ] 8. The write tools (`edit_file`, `write_file`) through `apply.py`.
- [ ] 9. The loop in `nodes/ollama_worker.py`: tool rounds, the per-task
      budgets, Stop, the events for each step; one-answer edit blocks kept
      for models without tools.
- [ ] 10. **(gate)** Modes: Ask, Accept edits, Plan. `policy.yaml`: the
      default mode, the budgets, a `lock` that pins Ask. Switching Accept
      edits on is confirmed, audited, reported at start as having been
      on, and reset to Ask. The exceptions that always ask.
- [ ] 11. The scratch folder: created and gitignored by the extension or
      by the router according to the toggle; the size budget; Clear; the
      path setting in the console.
- [ ] 12. Console: the mode switch in the header (colour and word), the
      workspace card in Settings (writable, read only, hidden, scratch,
      approve), a step list for a running task, diffs with Accept, Reject
      and Undo, Stop.
- [ ] 13. Extension: open or create the workspace file, the mode in the
      status bar, the diff and Accept in the editor calling the router,
      the scratch toggle. The extension still has no command that changes
      the posture.
- [ ] 13a. **Suggest fixable applies project fixes (decision, Rob,
      2026-11-30).** In v0.5.0 the Suggest fixable button (section 10,
      "Scan depth") prepares every dependency fix as reviewed edits and
      applies nothing. From v0.7.0 it applies the project fixes itself,
      through `apply.py`, **after** preparing them and **after a
      confirmation dialog** that lists each file and each version change.
      Inside the writable directories only; undoable; system packages
      still get a command to copy.
- [ ] 14. A bench for the loop (`bench/`): a small set of change requests
      on a sample project, scored by whether the result is right, per
      model. Reported as measured, on one machine.
- [ ] 15. Docs: README, `AGENTS.md`, the manual, CHANGELOG, HANDOFF; the
      limits above, in the same words. Version 0.7.0.
- [ ] 16. Live check on a scratch project, with and without VS Code: Plan
      writes nothing; Ask applies only on Accept; Accept edits stays
      inside the list; an edit outside it is refused; Undo restores; a
      changed workspace file is not in force until approved.

### v0.8.0: running commands (slated, not designed)

Decision (Rob, 2026-11-30): the on-prem model running commands, such as
tests, comes after file editing, in v0.8.0. To be designed then. Starting
points: commands a person named in the workspace file rather than a free
shell (see "Feature request: named commands on target hosts" above); each
run approved, or allowed by name in a mode; the working directory inside
the workspace; no network unless the posture allows it; the package log
and, from v0.6.0, the install guard applied to anything it installs; and
the same honest statement that this is not a sandbox.

### Later: more than one repository (after v0.8.0)

Decision (Rob, 2026-11-30): a writable directory outside the project
folder (a sibling repository, a shared docs folder) is a multi-repository
feature for a release after v0.8.0. Until then every writable directory is
inside the project folder that holds the workspace file.

### Open questions (to ask Rob when v0.7.0 work begins)

1. **Should a write need more than the API token?** Today any program
   running as this user can call the router. Options: nothing more;
   Accept-edits mode needs the console to be open and re-confirmed every
   so often; or a per-session code shown in the terminal. Proposal: the
   mode expires after a set time and at every start.
2. **With VS Code open, who writes?** The router (one writer everywhere,
   but an unsaved buffer in the editor can then disagree with the file),
   or the extension when it is connected (keeps the editor's own undo and
   unsaved changes right; two writers to keep to the same rules).
   Proposal: the router writes, and the extension refuses to send an
   Accept for a file with unsaved changes.
3. **Deleting, moving and renaming files**: not in v0.7.0 as proposed.
   Wanted, and if so always behind a click?
4. **Plan mode and the scratch folder**: may Plan write its plan to the
   scratch folder, or nothing at all (the proposal)?
5. **Default writable list when the file is created**: recognised source
   folders only (the proposal), or the whole project minus the
   never-writable list.
6. **Should Accept edits be available in every posture?** It is all
   on-prem, so the proposal is yes; an organisation can pin Ask with
   `lock`.
7. **Budgets**: the default number of steps, files and bytes per task.
   To be set from the bench (todo 14), not guessed.

## Scope note

Sections 1–4, 6–9 and 11 are **roadmap, not product**; section 10 is built for v0.5.0 and planned for v0.6.0, and section 5 is half of each: the off-grid posture ships and is enforced; the LAN-scoped ring inside it does not. Section 7 is the one item here that produces evidence rather than capability, and it is the only one that can start today. They do appear in the investor deck,
but only as a clearly-badged *Future endeavour* block placed **after** "The
honest inventory" — never interleaved with the proof slides.

That ordering is the point. The deck establishes what is built and measured,
states plainly what is simulated, and only then shows where it goes. Forward-
looking material presented before that line reads as a claim; presented after
it, it reads as a plan. These notes carry the full detail the slides compress.
