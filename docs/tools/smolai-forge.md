---
tool: "@smolai/forge"
state: adopted
list: escape-hatch
hosts: krakoa
source: npm package @smolai/forge, version 0.8.0, installed by mise
licence: MIT
replaces: 
replaced-by: 
decided: 2026-12-26
review: 2027-03-25
remove: 
---

## Why

It supplies `sf`, the command-line tool for forge.smol.ai. The credential helper in `.gitconfig` runs its `cli.js`, so `git fetch` and `git push` to forge.smol.ai need it.

## Evidence

- Upstream: `https://forge.smol.ai/swyx/forge`. Licence: MIT (from `package.json`).
- Network and credentials: it signs in to forge.smol.ai and gives Git the credentials for that host.
- Not checked: telemetry, and where it keeps the credentials.
- Commands: `sf`, `smolforge`, `skit`.

## Smoke test

Run `git ls-remote https://forge.smol.ai/corntoole/skills.git`. It must list the branches and not ask for a password.

## Notes

- The version is pinned in `nix_modules/hosts/krakoa/configuration.nix`. A second entry in the user configuration of mise overrides the pin: remove it with `mise unuse -g npm:@smolai/forge`, then run `mise install`.
- `.gitconfig` uses the `latest` folder of the mise install. Test the git login after each version change.
