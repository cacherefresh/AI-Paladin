# On-prem models

How the dashboard's model picker is fed, what is in it, and why.
The catalog itself is `models/catalog.yaml`.

## Rules for the catalog

- **Open-weight and OSI-licensed only.** The catalog's `license_allowlist`
  is Apache-2.0 and MIT. Other entries are listed but disabled, with the reason.
- **US vendors only, by default.** `model_origin` in `router/policy.yaml`
  restricts every bot to models whose catalog `origin` is US, and the router
  enforces it when a model is selected, run or downloaded (owner's decision,
  2026-11-29; it supersedes the 2026-11-19 "no models from Chinese labs"
  rule, which it includes). Non-US models stay in the catalog, greyed out
  with the reason. `origin` is a recorded label - the vendor's country - not
  a check of where weights came from. `all-minilm` has a mixed history and
  is counted as US by the owner's decision; its entry says so.
- **A model is never downloaded unasked.** Pulling is egress. A missing
  model has a Download button; the download starts only after a person
  confirms that one model, and never while the off-grid posture is armed
  (sovereign allows it, with the same confirmation).
  `ai-paladin setup` offers the same in a terminal.
- Every entry states which bots may use it (`roles`): `sentry` needs an
  embedding model with a measured `sentry_threshold`; `clerk` wants a small,
  fast one; `engineer` is the on-prem model that answers.
- Labels describe what a model is good for. A model can carry several:
  `better for coding`, `research + computer use`, `research / planning`.

## Picks for this machine class

Ryzen AI 9 HX 370, Radeon 890M iGPU, 96 GB RAM. Decode speed is bound by
memory bandwidth, so the number that matters is **active** parameters.
A dense 24B reads all 24B per token; a mixture-of-experts model with 3-5B
active reads only those.

| Model | Vendor | Active | Labels | Download |
|---|---|---|---|---|
| gpt-oss 120B | OpenAI | 5.1B of 117B | research / planning, coding | 65.4 GB |
| gpt-oss 20B (default) | OpenAI | 3.6B of 21B | research / planning | 13.8 GB |
| Gemma 4 26B | Google | ~4B of 26B | research + computer use, research / planning | 18.7 GB |
| Flint 40B | Recursive | ~2.5B of 40B | coding | 22.9 GB |
| Devstral Small 2 | Mistral AI | 24B dense | coding | 15.2 GB |

Measured on this machine, CPU only:

| Model | Tokens/s |
|---|---|
| Devstral Small 2 | 4.9 |
| gpt-oss 20B | 14-31 |

Gemma 4 is the only allowlisted pick with both vision and tool calling, which
is what computer use needs. AI-Paladin itself drives the web only, through
`ai_paladin/nodes/web_tools.py`; it does not drive a desktop.

gpt-oss 120B takes most of the RAM. Switching models in the dashboard unloads
the previous one first.

Listed but disabled for licence: Poolside Laguna XS 2.1 and NVIDIA Nemotron
3.5 Lightning, both OpenMDW-1.1.

## Pulling from Hugging Face

Ollama pulls GGUF files straight from Hugging Face. Every catalog entry has a
`huggingface` field with the repo:

```bash
ollama pull hf.co/ggml-org/gpt-oss-20b-GGUF
ollama pull hf.co/unsloth/gemma-4-26B-A4B-it-GGUF:UD-Q4_K_M
```

The Ollama library tags are the default because Ollama ships a tested chat
template and tool-call parser with them. A GGUF from Hugging Face uses the
template embedded in the file, and tool calling is less reliable. Either way
the weights run on the same CPU or iGPU backend.

## Using the iGPU

Ollama 0.30 skips integrated GPUs by default. The startup log says
`dropping integrated GPU; to enable, set OLLAMA_IGPU_ENABLE=1`. To try it:

```bash
sudo systemctl edit ollama
# add:
# [Service]
# Environment="OLLAMA_IGPU_ENABLE=1"
sudo systemctl restart ollama
ollama ps    # PROCESSOR column should show GPU
```

The iGPU shares system RAM, so it mainly speeds up prompt processing. Decode
is still bound by the same memory bandwidth. Benchmark with `bench/bench.py`
before and after, and keep whichever is faster.

## Getting Ollama and the models

`ai-paladin setup` does this for you, one yes/no per download, without sudo
(see the root README, "Install and run"). By hand:

- **Ollama.** The official installer (`curl -fsSL
  https://ollama.com/install.sh | sh`) installs system-wide and needs sudo.
  Without sudo, unpack the release archive
  (`ollama-linux-amd64.tar.zst`, or `-arm64`) into a folder of your own and
  run `bin/ollama serve` from it; `ai-paladin setup` puts it in
  `~/.local/share/ai-paladin/ollama`.
- **Models.** `ollama pull <tag>` for each tag in the catalog you want.
  `ai-paladin models` lists them and what is installed.

### Offline machines

Pull on a connected machine, then copy the model store across
(`~/.ollama/models`, or `/usr/share/ollama/.ollama/models` for a system
service). Nothing in AI-Paladin needs the internet once Ollama and the
models are in place, and a node pinned to the off-grid posture downloads
nothing.

## Your own models

Hardware bigger than this list assumes can run models that are not in it.
`ai-paladin models add` (or Settings > Add a model) writes an entry to
`custom_models.yaml` in your settings folder:

```bash
ai-paladin models add --id mymodel:70b --name "My Model 70B" \
    --vendor Acme --origin US --license Apache-2.0 \
    --roles engineer --size-gb 42 --coding
```

The licence allowlist and the origin rule apply to it. The origin is what
you declare; AI-Paladin cannot verify it. To allow another licence, widen
`license_allowlist` in your own copy of `catalog.yaml`, on purpose.

## Not done

- The clerk's default moved from `qwen3:0.6b` (Alibaba) to the first
  installed US clerk model in the catalog. The candidates' triage accuracy
  and speed have **not yet been measured on this hardware**; until `bench/`
  has those numbers, the catalog's order for the clerk is a judgement, not a
  result.
- `granite-embedding:30m` has no measured `sentry_threshold`, so it cannot
  be selected for the sentry yet.
- Digest pinning: a pulled model's digest is not yet checked against the
  catalog.
