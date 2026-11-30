## Install the router

The router is the part that enforces: the keyword gate, the model rules and
the egress guard all live in its process. This extension is its window.

**Install** shows the exact command first, then runs it in a terminal:

```
python3 -m venv ~/.local/share/ai-paladin/venv
~/.local/share/ai-paladin/venv/bin/pip install ai-paladin
```

- It runs as you. No sudo.
- It downloads the `ai-paladin` package from PyPI and nothing else. Ollama
  and the models come later, each after its own confirmation.
- Already installed with `pip` or `pipx`? The extension finds `ai-paladin`
  on your `PATH`, or set `aiPaladin.command`.

If Python says the `venv` module is missing, an administrator installs it
(on Ubuntu: `sudo apt install python3-venv`). The extension does not.
