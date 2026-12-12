# Claude Code sandbox policy (lead sessions)

`lead-sandbox-settings.json` holds only a `sandbox` object:

- Sandbox is on and required (`failIfUnavailable`); Bash is not auto-allowed, and a failed command cannot retry outside the sandbox (`allowUnsandboxedCommands: false`). Use `claude-nosandbox` instead.
- Writes allowed under `~/lead-work`, `~/agent-work`, `~/Projects`, `~/.optmem`, `~/.local/state/rex-team`.
- Reads denied for credentials (`~/.ssh`, `~/.gnupg`, `~/.aws`, `~/.config/gh`, keychains, `.env*`, ...).
- Writes denied to Claude settings, this config, `~/.dotfiles`, shell rc files and the opt-out wrapper, so the policy cannot be edited from inside the sandbox.
- Network limited to `allowedDomains` (GitHub, nix caches, npm, PyPI, forge.smol.ai).

Home-manager links it to `~/.config/claude/lead-sandbox-settings.json`.
`atelier/.claude/settings.json` is a symlink to that file.

## Opt-out

    claude-nosandbox --reason "why" [claude args...]

Requires a non-empty reason (exit 2 otherwise), appends a JSON line to
`${REX_TEAM_STATE_DIR:-~/.local/state/rex-team}/sandbox-optout.log`, warns on
stderr, then runs `claude` with `sandbox.enabled=false`.

## Known limit

`orb`, `rex` and `nix` are in `excludedCommands` and run outside the sandbox.
`rex send` can type into any pane, so it is a bypass path.
