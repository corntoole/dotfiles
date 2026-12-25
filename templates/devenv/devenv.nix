# `devenv shell` starts the project environment, `devenv test` runs the checks.
# Options: https://devenv.sh/reference/options/
{ pkgs, ... }:

{
  # Use only the caches that the system already trusts.
  cachix.enable = false;

  # Tools for this project only. Search: `devenv search <name>`.
  packages = [
    pkgs.just
  ];

  # Languages. Remove the lines that you do not need.
  # languages.go.enable = true;
  # languages.javascript.enable = true;
  # languages.python.enable = true;
  # languages.python.uv.enable = true;

  # Put no secrets here: this file and the Nix store are readable.
  # env.LOG_LEVEL = "debug";

  # The checks for `devenv test`. A command that fails stops the test.
  enterTest = ''
    just --version
  '';
}
