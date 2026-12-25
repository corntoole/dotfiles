# Gemini Context: Dotfiles

This repository contains personal dotfiles for macOS and Nix environments, forked from Mathias Bynens and maintained by Cornelius Toole. It combines traditional dotfile management with modern declarative configuration via Nix.

## Project Overview

- **Purpose:** Personal development environment configuration for macOS.
- **Main Technologies:** Bash, Nix (nix-darwin, home-manager), Homebrew.
- **Architecture:**
    - **Nix Layer:** Uses `flake.nix` to define system-level configurations (`nix-darwin`) and user-level configurations (`home-manager`).
    - **Classic Dotfiles:** Traditional shell and tool configuration files (e.g., `.bash_profile`, `.vimrc`) located in the root.
    - **Installation Scripts:** `bootstrap.sh` for traditional sync and `.macos` for system defaults.

## Key Files & Directories

- `flake.nix`: Entry point for Nix configurations. Defines hosts: `hyperlight`, `krakoa`.
- `nix_modules/`:
    - `home/home.nix`: User-level configuration via Home-Manager, linking root dotfiles to the home directory.
    - `hosts/`: Host-specific Nix configurations.
- `bootstrap.sh`: Shell script that uses `rsync` to copy/sync dotfiles to `~`.
- `.macos`: Script containing a collection of sensible macOS system defaults.
- `nix_modules/packages/`: Global command-line tools. `nix_modules/darwin/homebrew.nix`: casks, Mac App Store apps, `mas` and `mise`.
- `.bash_profile`: Main shell initialization script, sourcing other modular files (`.aliases`, `.functions`, etc.).
- `dot_config/`: Directory for modern application configurations (e.g., `starship.toml`, `jj/config.toml`).

## Usage & Commands

### Nix-based Configuration (Recommended)
To apply the declarative system and user configuration:
```bash
# Replace <hostname> with one of: hyperlight, krakoa
darwin-rebuild switch --flake .#<hostname>
```

### Traditional Installation
To sync dotfiles to your home directory:
```bash
./bootstrap.sh --force
```

### macOS Defaults
To set system-wide preferences:
```bash
./.macos
```

## Development Conventions

- **Modularity:** Shell configurations are split into `.aliases`, `.exports`, `.functions`, and `.extra` (for local overrides).
- **Nix Integration:** Add global tools to `nix_modules/packages/`, not to Homebrew. See `docs/tools/README.md`.
- **Dotfile Linking:** `home-manager` is used to symlink dotfiles from this repository to the home directory as defined in `nix_modules/home/home.nix`.
