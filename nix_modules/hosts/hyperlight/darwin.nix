# Settings of the work Mac only.
{ lib, ... }: {
  system.primaryUser = "corneliustoole";
  # No upgrade and no cleanup: `brew bundle` only installs what is missing.
  homebrew.enable = lib.mkForce true;
}
