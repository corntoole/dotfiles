## Agent skills

### Issue tracker

Issues are tracked in GitHub Issues for this repository. See `docs/agents/issue-tracker.md`.

### Domain docs

This repo is configured as single-context: look for a root `CONTEXT.md` and `docs/adr/`. See `docs/agents/domain.md`.

### jj agent workspaces

When working in `jj`-backed repos with parallel agents, follow the workspace rules in `docs/agents/jj-megamerge.md` ("Agent rules" section). The `jj mega-*` commands (`mega-new`, `mega-sync`, `mega-status`, `mega-fix`, `mega-prune`) are defined in `dot_config/jj/config.toml`.

### Rules
- Never land the private change "lua dev" on `main`.
- Do not switch `hyperlight` from `main` until the port (atelier#6) is done.
