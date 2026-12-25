---
tool: hub
state: deprecated
list: 
hosts: both
source: Homebrew formula hub (not in the Nix lists)
licence: 
replaces: 
replaced-by: gh
decided: 2026-12-25
review: 
remove: 2027-01-31
---

## Why

`hub` is a command-line wrapper for Git and GitHub. `gh` is already installed from Nix, and the Homebrew packages will go away.

## Evidence

`.aliases` and `.extra` had `alias git="hub"`, so removal of `hub` would have stopped `git` in interactive shells. The alias was removed on 2026-12-25.

## Notes

`git sync` was a `hub` command, and it does not work without the alias.
