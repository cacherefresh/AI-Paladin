# ai-paladin

A local-first AI router: cheap/routine tasks run on an on-prem Ollama node,
complex work escalates to Claude. Modeled like a company org chart —
use internal staff first, call in the outside specialist only when needed.

**Working demo:** `./run_demo.sh` → http://localhost:8722
See [docs/DEMO.md](docs/DEMO.md) for the runbook.

The routing invariant, enforced before any socket opens:

> **keyword match ⇒ on-prem. Always. Not overridable.**

Five postures govern only the traffic that does *not* match, most
restrictive first: `off-grid` (nothing leaves this process), `sovereign`
(BIG-AI blocked; the on-prem model reaches only the hosts on
`internet_access.allow_domains`), `slow` (prefer on-prem), `fast` (limit
on-prem to Protected Alpha IP), and `superfast` (minimal payload, full
disclosure of every byte that leaves).

Every setting - postures, internet access, HTTP method switches, limits,
models, accounts - is listed in the [main README](../README.md#settings).
See docs/ for architecture, schemas/ for the task & node contracts.
