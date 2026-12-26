# Tool lifecycle

This document describes how to evaluate, verify, adopt, and remove command-line tools on `krakoa` (personal Mac) and `hyperlight` (work Mac). Copy [TEMPLATE.md](TEMPLATE.md) to create a record.

## 1. When a record is necessary

Create a record for:
- A new tool that stays longer than a trial.
- A tool with network or credential access (agents, ops tools).
- Each escape-hatch tool.
- Each deprecated tool.

A record is not necessary for small standard tools such as `jq` or `tree`. Tools installed before 2026-12-25 need a record only when their state changes.

## 2. States

| State | Meaning | To enter | What ends it |
| --- | --- | --- | --- |
| `trial` | Tool is under test | Set `review` at most 30 days ahead | Adopt it, or stop: set `state: removed` and write the reason in `Notes` |
| `adopted` | Tool is in a package list | Pass all checks in section 4 | Deprecate the tool |
| `deprecated` | Tool is scheduled for removal | Set `replaced-by` and `remove` | Remove the package |
| `removed` | Tool is not in use | Remove the package, or stop the trial | Nothing. Keep the record |

## 3. Trial

A trial lasts at most 30 days. Try a tool without installation:

- Run `nix run nixpkgs#<tool>`, or open a shell with `nix shell nixpkgs#<tool>`.
- For a tool from this flake's pinned fast input, run `nix shell --inputs-from . nixpkgs-fast#<tool>` in the repo folder.
- For an agent CLI, run `nix run --inputs-from . llm-agents#<tool>`. If Nix asks to use an extra binary cache, answer no. This repo does not use that cache on purpose.
- If no Nix package exists, add an entry in `escapeHatch.entries` in [nix_modules/darwin/escape-hatch.nix](../../nix_modules/darwin/escape-hatch.nix) for at most 90 days. A `brew` entry installs nothing while `homebrew.enable` is false in [nix_modules/darwin/homebrew.nix](../../nix_modules/darwin/homebrew.nix). A `mise` entry needs `mise install` after a switch. The formulae in `homebrew.brews` of that file (`mas`, `mise`) are permanent: they have no expiration date, and `escape-hatch-check` accepts them.

Do not install a trial tool with a package manager directly. Give a trial tool no work credentials and no secrets until the checks in section 4 are done.

## 4. Verify

Check each item before you adopt a tool:

1. Upstream is known and maintained.
2. The licence permits the use on each host, work use included.
3. The source is pinned in `flake.lock`.
4. You know what the tool can read and send (network, credentials, telemetry).
5. The tool does not hide an existing command (`type -a <command>`).
6. No adopted tool already does the job.
7. The smoke test passes.

## 5. Adopt

Choose the list for the tool:

- `base`: add the package to [nix_modules/packages/common.nix](../../nix_modules/packages/common.nix). For one Mac only, use [nix_modules/packages/personal.nix](../../nix_modules/packages/personal.nix) or [nix_modules/packages/work.nix](../../nix_modules/packages/work.nix).
- `fast`: for a tool that needs updates often, add the name in [nix_modules/overlays/fast.nix](../../nix_modules/overlays/fast.nix), then use `pkgs.fast.<tool>` in a package list.
- `ops`: use the same files as `base`, and list the tool in the comment group if there is one.
- `project`: do not install globally; put it in the project's own `devenv.nix`. In a project without one, run `nix flake init -t ~/.dotfiles#devenv`. This repo is an example: `devenv shell` starts the tools, and `devenv test` runs the checks.

Then build, compare, switch, and test:

1. Run `bin/nix-switch build`.
2. Run `nix store diff-closures /run/current-system ./result` and read the change.
3. Run `bin/nix-switch switch`.
4. Run the smoke test in a new terminal.
5. Commit the record together with the package change.

## 6. Update

- Update fast tools: `nix flake update nixpkgs-fast llm-agents`.
- Update the rest: `nix flake update nixpkgs nix-darwin home-manager`.

Update the two groups in different commits. Go back with `sudo darwin-rebuild --rollback`.

## 7. Deprecate and remove

1. Set `state: deprecated`, `replaced-by`, and `remove` (at most 90 days ahead).
2. Look for uses in shell files, aliases, scripts, and Git config before removal. An alias can break a basic command; see [hub.md](hub.md).
3. Remove the package.
4. Set `state: removed`.
5. Keep the record so that nobody evaluates the tool again without a reason.

## 8. Monthly review

Spend about 10 minutes each month and run these three commands:

```sh
escape-hatch-check
grep -H '^state:' docs/tools/*.md
grep -HE '^(review|remove): *[0-9]' docs/tools/*.md
```

Compare the dates with today. If a date is in the past, decide now, or set a new date and write the reason in `Notes`.
