# Tools to work on this repo. `devenv shell` starts them, `devenv test` runs
# the checks. See docs/tools/README.md for global tools.
{ pkgs, ... }:

{
  # Use only the caches that the system already trusts.
  cachix.enable = false;

  packages = [
    pkgs.nixd
    pkgs.nixfmt
    pkgs.python3
    pkgs.shellcheck
    pkgs.shfmt
    # Apple's patch does not delete files that a patch removes.
    pkgs.gnupatch
  ];

  enterTest = ''
    bin/repo-check
  '';
}
