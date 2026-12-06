# router/
The dispatcher. Classifies each incoming task (schemas/task.schema.json)
and decides: local | escalated | hybrid.

- classifier.py       - heuristic + local-model confidence scoring
- dispatch.py         - claims a node, sends the task, tracks status
- policy.yaml         - the invariant, the five postures, and defaults.lock_mode
                        (pin the node to one posture; enforced at the API, not
                        just in the UI)
- policy.local.example.yaml - example of the narrow-only override a machine
                        keeps as policy.local.yaml in its settings folder
- ../ai_paladin/router/postures.py - posture order, the v0.5.0 migration of a
                        pre-v0.5.0 'sovereign' to 'off-grid', and the
                        narrow-only check of policy.local.yaml

Clients of this router: `ui/demo/index.html` (browser console) and
`vscode/ai-paladin/` (status bar + panel, read-only). Both are dumb HTTP clients —
all logic and the egress guard live in the router process.

The off-grid posture is the one that is not a routing rule: it arms
ai_paladin/security/egress_guard.py loopback-only, so BIG-AI is not declined, it
is unreachable. The sovereign posture arms the same guard with an allowlist
scope: BIG-AI is refused, and the on-prem model reaches only the hosts on
internet_access.allow_domains (none, when the list is empty).
