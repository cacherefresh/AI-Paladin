<p align="center"><img src="https://raw.githubusercontent.com/cacherefresh/AI-Paladin/v0.5.0/assets/logo/ai-paladin-256-teal.gif" width="200" alt="AI-Paladin - Cache Refresh security"></p>

# AI-Paladin - An AI-Org-Router

> The project folder was formerly `ai-org-router/`; it is now `ai-paladin/`. Older
> links, notes and clones that mention `ai-org-router/` mean the same code.

Security Focused, Alpha protector and token reducer by using a distributed mesh grid of onprem a.i. - the reason gates are hooks and YAML rather than prompt instructions:a prompt is a suggestion; a hook is a guardrail. A manipulated or misbehaving agent can ignore "please don't delete files"; it cannot ignore a PreToolUse script exit 2 - the hook is a hardened guardrail: it resolves what a tool call or shell command would actually touch, but it reads commands rather than running them and shares the agent's user space, so it is not a security boundary a determined agent cannot route around ([limits](ai-paladin/hooks/README.md#limits); making it a real boundary is a [roadmap goal](ai-paladin/docs/ROADMAP.md)). security-focused repo

## YouTube Demo
see it in action here:
  https://www.youtube.com/watch?v=NSmWy5zOFI4

## Install and run

```bash
pip install ai-paladin      # installs the router. Downloads nothing else.
ai-paladin setup            # opens the setup window: checks this machine,
                            # recommends a model for each bot, and installs
                            # Ollama and those models - each only after you
                            # confirm. No sudo.
ai-paladin                  # start -> http://localhost:8722
```

### The setup window

`ai-paladin setup` opens a small **AI-Paladin Setup** window. It also opens
by itself when you run `ai-paladin` and Ollama or a bot's model is missing.

```
 ┌─ AI-Paladin Setup ──────────────────────────────┐
 │ 1 This machine     ✓ 12 cores · 92 GB · 8 GB GPU │
 │ 2 Ollama           [ Install Ollama ]            │
 │ 3 A model per bot  sentry   all-minilm      ✓    │
 │                    clerk    granite4:micro [Download]
 │                    engineer gpt-oss:20b     ✓    │
 │ 4 Done             [ Open the console ]          │
 └──────────────────────────────────────────────────┘
```

The window is a page the router serves on 127.0.0.1, shown by a browser
you already have. No particular browser and no GUI toolkit is needed
(Python's Tk needs a system package and sudo on Ubuntu, so it is not used):

| You have | What opens |
|---|---|
| Chrome, Chromium, Edge or Brave | A small app window, no tabs or address bar, with its own profile folder |
| Any other default browser (Firefox, ...) | An ordinary tab in it, on any distribution |
| WSL | A tab in the Windows default browser, at `http://localhost:8722/setup`. This relies on WSL's own localhost forwarding (on by default in WSL 2) |
| No screen (SSH, a server) | Nothing; setup asks its questions in the terminal |

The address is printed in the terminal too, so you can open it yourself.
The terminal version is also `ai-paladin setup --terminal`. `ai-paladin --no-window`
(or `AI_PALADIN_NO_WINDOW=1`) starts the router without it.

Starting from VS Code instead? The extension's side bar shows the same
setup page, and offers to install and start the router first; see
[vscode/ai-paladin/README.md](vscode/ai-paladin/README.md).

The window and the terminal run the same steps on the same code. Every
change goes through the router: the API token, a single-use confirmation
for each download that shows its source and size first, and a refusal
while the off-grid posture is armed.

Setup is the only place anything is fetched, one confirmation per download:

| Step | What it does |
|---|---|
| This machine | Cores, RAM, GPUs, free disk, and how Ollama is installed. Each value is marked *detected* or *assumed*. `ai-paladin doctor` prints just this. |
| Ollama | If it is missing, installs it **for your user only**, under `~/.local/share/ai-paladin/ollama`, from Ollama's official release archive, after checking its SHA-256 against the release's own list. That check shows the download is complete and matches what was published; it is not a signature. A system-wide install is an administrator's command, which setup prints and never runs. |
| Models | Recommends one model per bot that fits this machine and passes the model rules below, and offers to download each. |

In the terminal, `--dry-run` says what it would do and downloads nothing;
`--yes` answers yes to everything. A node pinned to the off-grid posture downloads nothing.

The sovereign posture does not stop setup or a model download: it blocks
BIG-AI and limits the on-device model's web access, and a person may still
fetch Ollama and models, each with its confirmation. One limit: with
sovereign armed, the Ollama archive is downloaded by the router itself, so
the egress guard applies `internet_access.allow_domains` to it and refuses
the download if the archive's host is not listed. Setup says so when that
is the case. Models are fetched by Ollama, outside the router's guard.

When you run `ai-paladin` and Ollama is not answering: if there is no system
service, AI-Paladin starts Ollama itself as your user (loopback only) and
stops it again on exit. If Ollama is a system service, AI-Paladin never
starts or reconfigures it - that takes sudo - and tells you the command. If
Ollama is not installed, the router still starts and says to run
`ai-paladin setup`.

### The demo, from a checkout

```bash
cd ai-paladin
./run_demo.sh            # start (also: stop, restart) -> http://localhost:8722
./run_demo.sh --with-sample-logs   # ...and seed an empty logs/ from logs.example/
./stop_demo.sh           # stop router, unload models, stop ollama
./stop_demo.sh --keep-ollama   # ...but leave ollama running
./stop_demo.sh --router-only   # stop the router only
```

Needs Python 3 with PyYAML and [Ollama](https://ollama.com) serving on
`localhost:11434`. The server binds to `127.0.0.1` only and has **no
authentication** - it is a single-user demo, not a shared service.

The demo keeps everything in the repo: settings in `ai-paladin/config/`
(including the demo's keyword overlay), logs in `ai-paladin/logs/`.

### The `ai-paladin` command

```bash
pip install -e .            # from the repo root: puts `ai-paladin` on your PATH
ai-paladin                  # start, with your own settings and logs (below)
ai-paladin --demo           # start the way run_demo.sh does
ai-paladin --where          # show which files are in force, and exit
python3 -m ai_paladin       # the same, without installing (from ai-paladin/)
```

A wheel install works (`pip install ai-paladin` once the package is on
PyPI, or `pip install` a built `.whl`). From a checkout, `pip install -e .`
puts the commands on your PATH. How to publish a release is in
[docs/RELEASING.md](docs/RELEASING.md).

## Settings

The full configuration manual, with every default and how to change it, is
[ai-paladin/HUMAN_C_SUITE_DOCUMENTATION/USER_CONFIG/latest/USER_CONFIG_MANUAL.pdf](ai-paladin/HUMAN_C_SUITE_DOCUMENTATION/USER_CONFIG/latest/USER_CONFIG_MANUAL.pdf).

Every setting below is a file or a dashboard control. Files under `router/`
are **enforcement, not documentation** - edit them to change policy, never to
make a test pass or a demo read better.

### Where settings live

| | Default | Demo (`run_demo.sh`, `--demo`) | Override |
|---|---|---|---|
| Shipped defaults (read-only) | `ai-paladin/router/`, `agents/`, `models/` | same | - |
| Your settings | `~/.config/ai-paladin/` | `ai-paladin/config/` | `AI_PALADIN_CONFIG_DIR` |
| Audit logs | `~/.local/state/ai-paladin/logs/` | `ai-paladin/logs/` | `AI_PALADIN_LOG_DIR` |

Never edit the shipped files to configure your own install - put your
version in your settings folder:

| File in your settings folder | How it combines with the shipped default |
|---|---|
| `keywords.yaml` | **Overlay.** Lists changes: `groups`, `add_terms`, `remove_terms`, `remove_groups`, `add_paths`, `remove_paths`. Leaving a term out removes nothing; only naming it under `remove_*` does. Updated defaults still reach you. |
| `policy.yaml`, `roster.yaml`, `catalog.yaml` | **Replaces** the shipped file whole, if present. |
| `local_models.yaml` | Written by the dashboard: each bot's model, cores, GPU share, RAM budget and context; the GPU switch; the K/V cache type; and, if you switched it off, the model-origin rule. |
| `custom_models.yaml` | Models you added (Settings > Add a model, or `ai-paladin models add`). They join the shipped catalog. |
| `web_accounts.yaml` | Sign-in secrets. Yours to write; keep it `chmod 600`. |

Every boot prints each file in force, where it came from and its checksum.
Every protection a user overlay removes is printed as **WEAKENED** and
written to the audit log. A malformed overlay stops the router from starting
rather than running with rules you did not intend.

### Environment

| Variable | Default | What it does |
|---|---|---|
| `PALADIN_PORT` | `8722` | Port the router listens on |
| `PALADIN_PYTHON` | first `python3` that can import PyYAML | Interpreter `run_demo.sh` uses |
| `OLLAMA_HOST` | `http://localhost:11434` | Ollama endpoint for `bench/bench.py` only; the router reads `nodes.onprem.endpoint` in `router/policy.yaml` |

### The invariant - not a setting

`router/keywords.yaml` lists protected terms and protected paths, and your
`keywords.yaml` overlay adds to or removes from them. A prompt, or a file it
would carry, that matches one runs **on-prem, in every posture, before any
socket opens**. No dashboard control, mode or model can override it. The
files change *what* is protected, not *whether*.

The shipped defaults are deliberately small and generic: government
classification markings (classified, top secret, noforn, controlled
unclassified), credentials, customer data / PII, and internal
infrastructure. The demo's own terms (nightjar, pricing engine, unreleased
earnings, ...) live in the demo overlay, `ai-paladin/config/keywords.yaml`.

### Routing posture (dashboard: the five mode cards)

Decides where work that does **not** match the keyword gate goes. Most
restrictive first: `off-grid` > `sovereign` > `slow` > `fast` > `superfast`.

| Posture | Non-matching work goes to | On-prem model's internet access | Before anything leaves |
|---|---|---|---|
| `off-grid` | on-prem - nowhere else is reachable | forced off | Nothing can leave: the egress guard refuses every non-loopback connection, DNS included |
| `sovereign` | on-prem - BIG-AI is blocked | as selected (off, read-only, read/write), only to hosts on `internet_access.allow_domains`; an empty list allows no host | BIG-AI is refused at routing, at approval and at the gateway; the egress guard allows loopback plus the listed hosts |
| `slow` (default) | on-prem; escalation is an opt-in | as selected | A human confirms |
| `fast` | BIG-AI | as selected | A human confirms |
| `superfast` | BIG-AI, minimal payload | as selected | A human confirms, after a disclosure window itemises every byte |

In `router/policy.yaml`: `defaults.mode` sets the starting posture, and
`defaults.lock_mode: off-grid` (or any mode id) pins it - the mode bar greys
out and the API refuses every other posture. Every posture change is
audited; lifting `off-grid` or `sovereign` is logged as critical. The egress
guard is **process-level**: it covers every socket the router opens, not the
rest of the machine. It is not a host firewall and not physical network
isolation.

**Upgrading from v0.4.0 or earlier.** Until v0.4.0, `sovereign` meant what
`off-grid` means now. A `policy.yaml` in your settings folder without
`posture_schema: 2` is read the old way: its `sovereign` mode, and
`lock_mode: sovereign` or `mode: sovereign`, become `off-grid`, so an
upgrade never loosens a posture. The file is not rewritten; every boot logs
the migration (topic `posture.migrated`) until you update it. The new
`sovereign` is only ever an explicit choice: a `posture_schema: 2` file, or
a click in the mode bar, both audited.

**`policy.local.yaml`: one machine's stricter settings.** A file of that
name in your settings folder (`ai-paladin --where` prints it) may narrow
`policy.yaml`, never widen it: pin a stricter posture, start stricter,
lower internet access, filter `allow_domains` further, or lower a limit.
Anything that would widen, or an unknown key, stops the router from
starting. It is gitignored, so real host names stay out of a public
repository; `router/policy.local.example.yaml` is a commented example with
placeholder names only. Nothing about it depends on a particular firewall,
or on having one.

### Dashboard layout

Two menus fold away so the chat has the room while you work:

| Menu | Where | What is in it |
|---|---|---|
| **Settings** | drops down from the top | Posture, internet access, the model rules, a row per bot, the model list, add a model, this machine's hardware |
| **Vulnerabilities** | drops down from the top | Known vulnerabilities in what was installed, worst first, in two groups (project and AI-installed, system), with links to each record; Scan now; the recent package log |
| **Metrics** | the right-hand bar; folds to a strip | Node states, latency, the session ledger, K/V cache saving, each bot's resources, and the full path of every audit file |

Any of them can be open or closed, and the browser remembers. The current
posture and the vulnerability chip stay visible in the header.
`/?open=settings,metrics` opens menus from a link
(`/?open=vulnerabilities` for the new one).

### Bots and their models (Settings > Bots)

The router is a small org chart of **bots**, each running one local model:

| Bot | Job | Default model |
|---|---|---|
| `sentry` | Semantic gate: catches a protected term that was reworded | `all-minilm` |
| `clerk` | Triage: labels each task | the first installed US clerk model in the catalog (`granite4:micro`, the most accurate of those measured)  |
| `engineer` | The on-prem model that answers | `gpt-oss:20b` |

Each bot has its own row of controls. What each one really does:

| Control | Effect |
|---|---|
| Model | Any catalog model listed for that bot that passes the model rules and is downloaded. |
| Cores | Ollama's `num_thread` for that bot's requests. Exact. |
| GPU share | Share of the model's layers placed on the GPU (`num_gpu`). 0 is CPU only. |
| RAM budget | **A budget the router enforces, not an operating-system limit.** A model whose need (weights + K/V cache + overhead) exceeds it is refused, and the context length is shortened to fit. Ollama's real usage is shown next to it under Metrics. |
| Context | The context length asked for (`num_ctx`). |

**The same model for several bots.** Two bots may use one model; Ollama then
keeps a single copy in memory. Because Ollama reloads a model whenever its
load-time options differ, bots sharing a model share cores, GPU share and
context (the row shows "shared with ..."), and keep their own per-request
settings. This is how a small machine runs the clerk and the on-prem bot on
one 2 GB model.

A bot with no model that passes the rules is **stopped**. It never falls
back to a model a rule refuses. A stopped sentry or clerk only removes
advice: the keyword gate runs without them.

### Model rules (Settings > Model rules and hardware switches)

| Rule | Default | Enforced |
|---|---|---|
| **Only US models** (`model_origin` in `router/policy.yaml`) | **On** | By the router, for every bot, in four places: when a model is selected, at boot, in the worker just before a request, and when a download is asked for. |
| Licence allowlist (`license_allowlist` in `models/catalog.yaml`) | Apache-2.0, MIT | Same four places. A model with another licence is listed and cannot be used. |

What "US" means, and its limit, in one sentence: the rule checks the
`origin` recorded for the model in the catalog - the country of the vendor
that released it - and does not verify where a file of weights came from.
For a model you add yourself, the origin is what you declared.

Switching the US-only rule off is a person's decision: it takes a
confirmation the router issues for that exact change, is written to the
audit log, and is printed at every boot as **WEAKENED** for as long as it
stays off. Set `model_origin.lock: true` to make the dashboard unable to
switch it off. A `policy.yaml` that does not mention the rule still
restricts to US.

On a machine upgraded from v0.3 this stops the old clerk model
(`qwen3:0.6b`, Alibaba) until a US clerk model is installed;
`ai-paladin setup` offers one.

### GPU switch and the best model for coding

**Use the GPU** applies to every bot; off forces CPU. With it on, the fit
calculation plans on the largest discrete card's VRAM, each model in the
list is placed in a tier (shown as a colour **and** a text label), and the
model the catalog ranks best for coding that fits this machine is marked
**best for coding here**.

| Tier | Meaning |
|---|---|
| GPU, room to spare / GPU, fills it | Fits in VRAM |
| split between GPU and RAM | Part VRAM, and no more than half the RAM for the rest |
| CPU, room to spare | CPU only, half the RAM or less |
| heavy | Takes more than half the RAM |
| will not fit | Shown disabled, with the reason |

Speeds shown are **estimates** (memory bandwidth divided by the bytes read
per token) and say so.

### Downloading models and adding your own

A model that is not downloaded is greyed out, with a **Download** button.
Models are never downloaded unasked:

- The download starts only after you confirm that one model; the dialog
  states its size and that it comes from the Ollama registry.
- It is refused while the off-grid posture is armed, and for any model the
  licence or origin rule refuses. Sovereign allows it, with the same
  confirmation.
- Start, finish, failure and every refusal are written to the audit log and
  to `metrics.jsonl`.

The outbound connection is made by Ollama, not by the router, so the
router's process-level egress guard does not cover it - which is why the
posture is checked in code before Ollama is asked.

The built-in list is a starting guess for modest hardware. **Add a model**
(Settings > Models, or `ai-paladin models add`) writes it to
`custom_models.yaml`; the licence and origin rules apply to it like any
other. `ai-paladin models` lists everything and why anything is blocked.

### K/V cache compression, and TurboQuant

Each loaded model keeps a cache that grows with its context length.
**K/V cache compression** (Settings) shrinks it: `q8_0` to about half,
`q4_0` to about a quarter. It is a setting of the Ollama process, so it
applies to every model and takes effect when Ollama restarts:

| Ollama is | Changing the type |
|---|---|
| started by AI-Paladin | Applied for you: AI-Paladin restarts the Ollama it started. No sudo. |
| a system service | Not applied. The dashboard shows the command for an administrator. |

Settings never shows the type you chose as if it were in force; Metrics
shows what the running Ollama was actually started with, and three kinds of
figure, kept apart:

| Figure | Where it comes from |
|---|---|
| **Measured** | Ollama's own memory figure for the loaded model, recorded under each cache type. A saving is called measured only once the same model at the same context has been seen under both `f16` and the compressed type. |
| **Calculated** | The cache size from the model's own dimensions, times the context, times the bytes per value of each type. |
| **TurboQuant estimate** | What a 3-bit TurboQuant cache would save. **It is not running:** no Ollama or mainline llama.cpp build includes TurboQuant (the llama.cpp request was closed in August 2026; its rotation step was merged, and is what `q8_0` / `q4_0` use). The row is arithmetic, labelled as an estimate. |

### Running several models at once

Ollama is the service; a model is the file it loads into memory to answer.
**One Ollama service can keep several models loaded at once**, as long as
they fit in memory. AI-Paladin already does: while the on-prem model
answers, the sentry's embedding model and the clerk's small model are
loaded too.

**How Ollama handles it**

- **Loading** - a model loads the first time a request names it and stays
  loaded until its keep-alive runs out. AI-Paladin asks for 60 minutes, so a
  demo never waits on a cold load.
- **Memory full** - if a new model does not fit, Ollama unloads the least
  recently used idle model to make room.

**Settings on the Ollama service** (environment variables):

| Variable | What it controls |
|---|---|
| `OLLAMA_MAX_LOADED_MODELS` | How many models can be loaded at once. Default: 3 per GPU, or 3 on CPU. |
| `OLLAMA_NUM_PARALLEL` | How many requests each model handles at the same time. |
| `OLLAMA_MAX_QUEUE` | How many requests can wait before new ones are rejected. |

To change one where Ollama runs as a system service (this needs sudo; the
Ollama AI-Paladin starts itself takes them from your shell environment
instead), add it to the service, then restart Ollama:

```bash
sudo systemctl edit ollama
# add:
# [Service]
# Environment="OLLAMA_MAX_LOADED_MODELS=4"
sudo systemctl restart ollama
ollama ps        # what is loaded, and how much memory each takes
```

**What fits - example: 91 GiB RAM, CPU only**

| Model | Download | Role |
|---|---|---|
| `all-minilm` | 0.05 GB | sentry |
| `granite4:micro` | 2.1 GB | clerk |
| `gpt-oss:20b` | 13.8 GB | default on-prem model |
| `devstral-small-2` | 15.2 GB | picker option (Mistral, France: not selectable while the US-only rule is on) |
| `gemma4:26b` | 18.7 GB | picker option |
| `gpt-oss:120b` | 65.4 GB | picker option |

Loaded, a model takes its download size plus a few GB for context;
`ollama ps` shows the real figure. On this example machine, `gpt-oss:20b`,
`gemma4:26b` and `devstral-small-2` fit together with the two small ones,
with room to spare. `gpt-oss:120b` fits only with the small ones.

> **CPU only: loaded is not fast.** With no GPU, every model shares the same
> CPU threads, so two models generating at the same moment each run slower.
> A loaded, idle model costs memory, not speed.

### Internet access for the on-prem model (dashboard: three buttons)

| Setting | In plain terms | HTTP methods (defaults) |
|---|---|---|
| `no-external-network-io` | **LLM** - what it was trained on plus your files. No web. | none - all 41 blocked |
| `READ-ONLY` (default) | **RAG** - looks things up on the web; cannot write to it | GET, QUERY |
| `READ/WRITE` | **Bot** - a RAG that can also act: forms, write APIs, sign-in | GET, QUERY, POST, PUT, PATCH, DELETE |

Most restrictive wins: `off-grid` forces no-external-network-io; `sovereign`
keeps the selected setting but only to hosts on `internet_access.allow_domains`
(an empty list means off); a task that
matched the keyword gate is lowered from read/write to read-only; and
`internet_access.lock` pins the setting. Read/write needs a confirmation to
switch on. The setting is **not persisted** - every restart begins at
`internet_access.default`. Everything the model sends out (a search, a URL, a
form field, a header) passes the same keyword gate as a prompt.

### HTTP method switches (dashboard: chips under the internet buttons)

Every method in the IANA HTTP Method Registry, plus PURGE, is classed in
`ai_paladin/nodes/web_tools.py`. Anything else is refused.

| Class | Methods |
|---|---|
| read (7) | GET, HEAD, OPTIONS, QUERY, PROPFIND, REPORT, SEARCH |
| write (31) | POST, PUT, PATCH, DELETE, the 24 WebDAV writes (COPY, MOVE, LOCK, MKCOL, PROPPATCH, ...), LINK, UNLINK, PURGE |
| never (4) | TRACE, CONNECT, PRI, `*` - cannot be enabled anywhere |

Three switches widen or narrow a setting, from
`internet_access.method_toggles`:

| Switch | Adds | Default | In read-only |
|---|---|---|---|
| **Header checks** | HEAD, OPTIONS - check a URL without downloading it | off | applies |
| **WebDAV** | file shares, calendars, versioning: PROPFIND, REPORT, SEARCH + 24 writes | off | reads only |
| **DELETE** | DELETE - switch off for a bot that can create but not destroy | on | no effect |

A switch can never give read-only a write. Switching on WebDAV or DELETE
needs a confirmation, every switch change is audited, switches reset to their
defaults on restart, and `internet_access.lock` holds them there. LINK,
UNLINK and PURGE have no switch: list one under read/write's `methods` in
`router/policy.yaml` if you need it. The dashboard shows exactly what is
allowed; hover "BLOCKED" for the full list. Detail:
[ai-paladin/ai_paladin/nodes/README.md](ai-paladin/ai_paladin/nodes/README.md).

### Web limits (`internet_access.limits`)

| Limit | Default | |
|---|---|---|
| `max_calls_per_task` | 6 | Web requests one task may make |
| `max_response_bytes` | 600000 | Bytes read from one response |
| `max_result_chars` | 5000 | Text handed back to the model per call |
| `max_query_chars` | 300 | Length of a search query |
| `max_body_chars` | 4000 | Length of a request body the model writes |
| `timeout_s` | 15 | Per-request timeout |

`internet_access.search.endpoint` sets the search engine (DuckDuckGo Lite by
default). Web tools reach public addresses on ports 80 and 443 only - never
loopback, the LAN or link-local.

### Domain allowlist (`internet_access.allow_domains`)

| `allow_domains` | Which websites the on-prem model may reach |
|---|---|
| **empty `[]` - the default** | **Any public website** (ports 80/443). Nothing is restricted by domain. |
| a list, e.g. `[python.org, lite.duckduckgo.com]` | **Only** those domains and their subdomains (`python.org` also allows `docs.python.org`). Anything else is refused and logged as `unknown-egress`. |

If you set a list, include your search engine's host
(`lite.duckduckgo.com` by default), or web search stops working. Every other
web rule - the internet-access setting, HTTP methods, public addresses only,
the protected-term check, the per-task budget - applies either way.

Repeated refusals are also caught: when more than 3 web requests in one task
are refused (`fence-probing`), that task's web tools stop and a critical
notification asks a person to look. The model still finishes its answer,
without the web.

### Web sign-in accounts (`web_accounts.yaml` in your settings folder)

```yaml
accounts:
  github:
    domains: [github.com]
    fields: {login: "...", password: "..."}
```

Read/write only. The model names an account; it never sees the field values,
and an account is only ever sent to a host on its own `domains` list.

### Security policies (`security/policies/`, `security/monitors/`)

These rules are for a **coding agent** such as Claude Code: shell commands,
file writes, package installs. The router's own on-prem model cannot run
commands or write files, so most of them are enforced by the Claude Code
PreToolUse hook - **only once you install it**
([ai-paladin/hooks/README.md](ai-paladin/hooks/README.md)).

| File | Enforced by | What |
|---|---|---|
| `commands.yaml` | hook | Blocked shell commands, including `ai-paladin setup` and `ollama pull` (a download is a person's decision); where file-writing tools may write |
| `packages.yaml` | hook | Package installs: allowlist, pinned versions, nothing from URLs or files. Checksums and the approval queue: **not yet**. Since v0.5.0 the hook also writes what was asked for to the package log (below); that is a record, and changes no decision |
| `behavioral_rules.yaml` | hook and router | credential-path-access (router: credential files are never given to the on-prem model; hook: refused), fence-probing (both), unknown-egress (router, with an allowlist), mass-file-touch, out-of-scope-path and backup-tamper (hook). extension-rewrite-spread: **not yet** |

**Turning the hook on and off** is a person's job, and it does not depend on
the router running: `ai-paladin-hook --install` adds it to this project's
Claude Code settings (`--user` for every project), `--uninstall` removes it,
`--status` shows where it is. Stopping the router does **not** switch the
hook off - otherwise stopping the router would be the way past every rule.
Remove AI-Paladin by running `ai-paladin uninstall` first, then `pip
uninstall ai-paladin` (see "Uninstalling"); a plain `pip uninstall` leaves the
hook behind, and Claude Code then refuses every tool call until the entry is
removed.

Each rule in `behavioral_rules.yaml` says, on its own `enforced:` line,
exactly where and how it is enforced - or that it is not. The hook is a
tripwire, not a sandbox: it reads tool calls, not what a command does once
it runs.

### Package log (`packages.jsonl`)

*Which packages came onto this machine through AI work?* The package log
answers that, as far as AI-Paladin can see. It is an append-only file,
`packages.jsonl`, in the log folder beside `events.jsonl`, shown in the
**Vulnerabilities** menu and at `GET /api/packages`.

| Source | How it is seen |
|---|---|
| A Claude Code agent | The hook, when installed, reads every Bash command and logs each package an install command asks for (`pip`, `pipx`, `uv`, `poetry`, `npm`, `pnpm`, `yarn`, `cargo`, `go get`, `gem`, `apt`, `dnf`, `yum`, `zypper`, `apk`, `pacman`, `brew`, `snap`, `flatpak`), with the hook's own verdict: `allowed` or `blocked` |
| The on-prem model | It cannot run commands. A reviewed edit that changes a dependency file (`requirements.txt`, `pyproject.toml`, `package.json`, a lockfile, ...) is logged when proposed and again when you accept or reject it |
| Setup | Ollama and the models you confirmed |

What it does **not** cover: a person typing `pip install` in a terminal, a
package a program fetches for itself, and anything on another machine. A
logged command is a **request**, not proof of what was installed: when a
command gives no exact version, the version is read back from disk
afterwards (no package manager is run) and written as a `resolved` line,
where it can be found. The log does not change what the hook decides, and
the hook is a guardrail, not a security boundary.

### Vulnerability scan (`vulnerability_scan` in `router/policy.yaml`)

*How exposed are we right now, and what do we do about the worst one?* The
scan looks up the package versions on this machine in OSV.dev, a public
vulnerability database, and shows what is known.

**v0.5.0 does not stop a vulnerable install; it records it and tells you.**
An install an AI agent asks for that carries a known vulnerability is
logged with its score and raises a warning; it still happens. Blocking is
planned for v0.6.0.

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

That promise covers what the router sends. An AI agent's own `pip install`
reaches the internet from outside the router's process; under off-grid and
sovereign, stopping that is the host firewall's job.

| Scope | Setting | Default | What is read |
|---|---|---|---|
| Package log | `scopes.package_log` | on | Entries in `packages.jsonl` that have a version |
| Project | `scopes.project` | on | Manifests and lockfiles in the registered project folder |
| Own environment | `scopes.own_environment` | on | AI-Paladin's own Python packages and the running Ollama's version |
| System packages | `system_packages.scan` | on | What the distribution's package manager has installed |

A scope that is off is not read, and nothing about it is sent. `lock: true`
removes the dashboard controls. A dashboard change is saved for this
machine in `vulnerability_scan.yaml` in your settings folder and written to
the audit log.

**When it runs.** A full scan runs when the router starts, when the
package list has changed, and when you press **Scan now**; by itself never
more than once an hour (system packages: once a day).

**New arrivals are looked up at once.** While you code with an AI,
packages arrive all the time. Within a few seconds of a new line in the
package log, or of a dependency file in the project changing (a
`package-lock.json` that grew), the router asks about the versions it has
not seen before, and only those. That is not held to the hourly limit,
because it sends just the new names; the posture rule still comes first.
You are told when it makes things worse:

- when the project's worst known score **rises**: "Vulnerabilities just
  got worse: 9.8 critical, was 6.1 medium", naming the package that did
  it and its fixed version;
- for any other new high or critical finding.

It appears as a card in the chat, the chip in the top bar pulses, it goes
in the notifications, and VS Code shows a warning. New low and medium
findings just appear in the list. Under off-grid, or sovereign without
`api.osv.dev` allowed, new arrivals wait as "not checked".

**The score.** Each finding carries the CVSS base score (0.0 to 10.0)
calculated from the vector in the record, and its band (low, medium, high,
critical). A record that only states a rating gets the band and no number,
labelled with whose rating it is. A record with neither is "unscored".
Nothing is guessed. The top bar shows the highest score among open
project findings (`CVE 9.1 critical`); the system summary is beside it
when the Vulnerabilities panel is open (`system 7.8 high`). Every colour
comes with its word.

**Accepting a finding.** A finding stops counting when a rescan no longer
matches (you upgraded or removed the package), or when a person marks it
*accepted* or *not applicable* with a written reason. That is audited,
stays in the list with who and why, and is reported at every start.

**Explore solutions and Suggest hardening.** *Explore* shows the database
record word for word, then, only if you ask, a plain-language explanation
from the on-prem model. *Suggest hardening* asks the on-prem model for a way
to close the finding; where the record names a fixed version and the
package is pinned in a project manifest, the suggestion includes the change
as a reviewed edit you accept or reject. Both are advice: nothing is
installed, upgraded or run, and the dependency list is never sent to
BIG-AI.

**System packages** are a separate group with their own switches
(`vulnerability_scan.system_packages`): `log`, `scan`, `fixable_only` (on:
a finding counts only when the distribution has published a fix; the rest
are listed, not counted) and `lock`. The chip never hides the worst thing
known: when a finding with no fix outranks every fixable one it leads,
labelled, as in `system 10.0 critical, no fix yet · 1 fixable`. Scanned: Debian, Ubuntu, Alpine, Rocky
Linux and AlmaLinux. Any other distribution is shown as "not scanned on
this distribution", never as clean. Reading is read-only and needs no sudo;
AI-Paladin never installs, upgrades or removes a system package. The
hardening suggestion for one is a command for an administrator, shown as
text. Switching `scan` off from the dashboard takes a confirmation and is
reported as WEAKENED at every start.

Limits, in one place:

- No match means "no known vulnerability on record", not "safe". The scan
  does not find flaws in your own code.
- It reports a package's version, not whether the vulnerable part is used
  or reachable.
- Snap, Flatpak and AppImage packages, and software installed by hand, are
  not scanned.
- There is no offline copy of the database in this release: an off-grid
  node shows only results it already has.

### BIG-AI (`nodes.bigai` in `router/policy.yaml`)

`backend: simulated` today - the escalation leg streams a stub, badged
`SIMULATED` on screen, with latency labelled *(modelled)*. The real Claude
adapter is not built yet: `ai_paladin/bigai/simulated.py:call_claude` is the seam, and
it will need `ANTHROPIC_API_KEY`.

### Token pricing (`pricing` in `router/policy.yaml`)

`price_per_mtok_in` and `price_per_mtok_out` are deliberately `null`. Set your
own contracted rates and the session ledger shows spend; leave them null and
it reports tokens only, never a guessed dollar figure.

### Subagents (`agents/roster.yaml`)

Each subagent - `sentry` (semantic gate), `clerk` (triage), `engineer`
(on-prem execution), `consultant` (BIG-AI escalation) - has an `enabled` flag
and a default model; the local ones also have a `budget_ms`. The model a
local bot really runs on is the dashboard's choice for it, subject to the
model rules above. A sentry model needs a measured `sentry_threshold` in the
catalog before it can be selected, because a match threshold belongs to the
embedding model it was measured for. `sentry`'s `threshold`
sets how close a paraphrase must be to a protected term to count as a match;
if it is unavailable the router falls back to the exact keyword gate alone,
never weaker. `typo_gate` (`enabled`, `min_similarity: 0.85`) catches
misspelled protected terms such as "pricng engnie" - arithmetic, no model.

## VS Code extension

[`vscode/ai-paladin/`](vscode/ai-paladin/) puts AI-Paladin in the VS Code
side bar, so you can work with your on-prem model where you would otherwise
open a cloud assistant.

- **Chat** in the side bar, with Settings and Metrics folded away.
- **Your project folder** is registered with the router, which reads it
  through the same gates as everything else.
- **Reviewed edits.** Ask for a change and the on-prem model proposes it.
  The router checks where each edit would land (inside the project, not a
  credential file, not a file that decides what AI-Paladin enforces), VS
  Code shows the diff, and the file changes only when you press **Accept**.
  The router never writes to your project.
- **Posture** in the status bar, and beside it the highest known
  vulnerability score in the project (the system's is in the tooltip). The extension has no command
  that changes the posture or the scan.

The on-prem model answers and proposes edits; it does not run commands or
tests. The router and VS Code must be on the same machine. Details and
limits are in the [extension README](vscode/ai-paladin/README.md).

## Uninstalling

Two commands, in this order:

```bash
ai-paladin uninstall        # 1. removes what AI-Paladin added outside Python
pip uninstall ai-paladin    # 2. removes the package (pipx uninstall ai-paladin, if you used pipx)
```

**Run `ai-paladin uninstall` first, and do not skip it.** pip cannot run any
code from a package while it removes it, so a plain `pip uninstall` can neither
remove the Claude Code hook entries AI-Paladin added to your settings files nor
warn you about them.

What it does, step by step:

1. **Reads the install manifest.** Every `ai-paladin-hook --install` records,
   in `install_manifest.json` in the config folder (`~/.config/ai-paladin/`, or
   `$AI_PALADIN_CONFIG_DIR`), exactly what it added: the settings file, the
   hook entry, and a SHA-256 fingerprint of the entry as written. It also
   records any equivalent entry that was already in the file before install.
2. **Lists each hook it would remove** (file and entry), then asks, with Yes as
   the default:

   ```text
   Do you want me to remove the hooks I added outside of python?(Y/n)
   ```

3. **Removes only what it recorded adding.** This is not a snapshot revert:
   - a hook that existed before you installed AI-Paladin stays (listed as
     "was already present before install, keeping");
   - a hook another tool or you added after install stays;
   - settings and other hook events in those files are left exactly as they
     were.
4. **Flags edits.** If an entry of ours no longer matches its recorded
   fingerprint, you changed it after install. It is marked MODIFIED in the
   list and kept; after the main question you are asked about each one
   ("Remove it anyway?(y/N)", default No).
5. **Tells you to run `pip uninstall ai-paladin`.** It never runs pip itself.

Answering `n` changes nothing; the hooks stay, and you can run it again later.
Do not run pip uninstall after declining: Claude Code would then refuse every
tool call until the entries are removed.

| Option | What it does |
|---|---|
| `--yes`, `-y` | Do not ask. Modified entries are still kept. |
| `--dry-run` | List what would be removed and what would stay; change nothing. |
| `--remove-modified` | With `--yes`: also remove entries flagged as modified. |

If a settings file cannot be read, or the manifest is damaged, it stops
without removing anything and says which file to fix. Each settings file it
edits is first saved as `settings*.json.bak` beside it. Installs made by an
earlier AI-Paladin version (before the manifest existed) are recognised from
the older record and removed the same way; run `ai-paladin-hook --install`
again to give them a fingerprint.

Only a person runs this. The Claude Code hook refuses an agent that tries to
run `ai-paladin uninstall` or to edit the manifest.

To turn the hook off but keep AI-Paladin: `ai-paladin-hook --uninstall --all`
(or `--uninstall` in one project). It follows the same rule: it removes only
entries the manifest says it added.

Why the order matters: the hook is built to refuse a tool call whenever it
cannot run, so a broken install never lets an agent through unchecked. If
AI-Paladin is removed first, Claude Code refuses every tool call. It tells
you why and which settings file to fix; in an ordinary terminal, delete the
`pre_tool_use.py` entry under `hooks.PreToolUse` in that file, and new
sessions work normally.

Your settings (`~/.config/ai-paladin/`) and audit logs
(`~/.local/state/ai-paladin/`) are kept. Delete those folders yourself if
you want them gone.

## Dedication

I, ℝobert l ℂoffman aka DJ YuVi (UV) UltraViolet aka ℂacheℝefresh am dedicating this to **Jensen Huang** of NVIDIA, who remember's his rooots as do I, stood by (We The People)gamers and the free and open source society FOSS such as when the cards
were scarce, ensuring gamers got some when crypto bankers wanted them. I'm TEAM AMD / ATI for life, but you connected me with my fellow gamer/hackers The full dedication and the ℂacheℝefresh statement of principles. Know that I am broke losing my house as AI took my job among other things. But SECURITY should never be gate kept for those with money. I do accept job offers and donations tho haha.

You bought hugging face and supported open weight models. it's like the digital version of the SECOND AMENDMENT in case of a tyrannical Big Tech. 
I'll join you. From the bottom and the underground... See you at the top.

more at the top of [LICENSE](LICENSE). AI-Paladin is not affiliated with or
endorsed by NVIDIA. (╯°□°)╯︵ ┻━┻ ..............┬─┬ノ( º _ ºノ) 

We are ℂomplex people but have all ℝeal lives... Peace On Earth 🕊🐦‍⬛ 

## License

Source available under the **Functional Source License 1.1, Apache 2.0
future licence** (`FSL-1.1-ALv2`), with a non-binding dedication and
statement of principles added as a preamble. The license terms themselves are
the FSL 1.1 as published at [fsl.software](https://fsl.software/), unaltered.

In short (the license text governs):

- **You may** use, copy, change and redistribute AI-Paladin, including
  running it in your organisation's internal systems, for education and
  research, and in professional services you provide to someone who uses it.
- **You may not** offer it, or something substantially like it, to others as
  a commercial product or service that competes with it.
- **Two years after each version is released**, that version is also
  available under the Apache License 2.0.
- Versions released before 0.4.0 were licensed under the Apache License 2.0
  and remain so.

Commercial licences are available from ℂacheℝefresh. See
[LICENSE](LICENSE) and [NOTICE](NOTICE).
