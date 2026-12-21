# Agent rules

- Addresses, ASNs and interface names come only from docs/PLAN.md. Never invent them.
- topology/topology.yaml is the single source of truth. Files in topology/generated/ are generated, never hand-edited, and are committed.
- Generated config is produced by topology/generate.py from Jinja2 templates in topology/templates/.
- Tests never need a live LLM or any API key. No external service is called in P0.
- Keep code minimal: the smallest code that passes the gate. No abstraction before a second use.
- Commits: Conventional Commits, one logical change each, real content. Stage files by name. Never use `git add -A`.
- Do not push. Do not open pull requests.
- If anything in these instructions is unclear or conflicts, write docs/notes/conflicts.md and stop. Do not guess.
- Never commit to main after P0 starts. All work happens on phase/p0.
- Do not change the SPEC in docs/PLAN.md to make a test pass.
