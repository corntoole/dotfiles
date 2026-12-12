# Claude Code sandbox policy (lead sessions)

Launch leads with `claude-lead`. It passes `lead-sandbox-settings.json` via
`--settings`. Under strict mode, `excludedCommands` only count in the user,
managed and `--settings` tiers, so this is the real entry point. The
`atelier/.claude/settings.json` symlink is a backstop without the exclusions.

## Policy

- Sandbox is on and required. Bash is not auto-allowed. A failed command cannot retry outside the sandbox.
- Reads are denied by default (`~`) with an allowlist of work dirs, tool dirs and caches. `.env*` stays denied.
- Writes only to `~/lead-work`, `~/agent-work`, `~/.optmem`, rex-team state, atelier, and the jj/git stores of dotfiles and skills.
- Protected files (settings, `.claude`, `AGENTS.md`, `CLAUDE.md`, `.mcp.json`, git/jj config and hooks, mise, `.envrc`, `~/.local/bin`) are write-denied.
- Network: `github.com`, `codeload.github.com`, `forge.smol.ai` only. github.com is still an exfil path; read denial is the real control.

## Excluded from the sandbox

- `rex` and the three rex-team launch scripts. rex is a FULL bypass: it can run any command in any pane. Each call still needs approval or the auto-mode classifier.
- `lead-vm`: VM only, user `agent`, workdir under `/work`. Usage: `lead-vm [-w DIR] -- CMD [ARGS...]`.

VM rebuilds as root are not possible from a lead session; use `claude-nosandbox`.

## Opt-out

    claude-nosandbox --reason "why" [claude args...]

Needs a non-empty reason (exit 2 otherwise). Appends a JSON line to
`~/.local/state/claude-optout/sandbox-optout.log` (write-protected from lead
sessions) and to the unified log:

    log show --predicate 'process == "logger"' --last 1d

## Known limits

- rex bypass.
- github.com exfil.
- `~/.optmem` is writable (memory poisoning).
- Only Bash is sandboxed. `permissions.deny` covers Read/Edit/WebFetch; MCP tools are not covered.

## Notes from live testing (Claude Code 2.1.345)

- `permissions.deny` `Edit(...)` rules are also applied as sandbox write denies. That is why the dotfiles Edit rules list the working-copy paths one by one and leave out `.jj` and `.git`: the lead's jj commits write there.
- Project settings merge with `--settings`. A stale atelier symlink target adds its own denies.
