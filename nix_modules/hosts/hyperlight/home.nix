# Home settings of the work Mac only.
{ lib, ... }: {
  # ~/.ssh/config has work hosts. It stays unmanaged.
  programs.ssh.enable = lib.mkForce false;

  # PATH for every bash, not only interactive ones: agent tools and scripts
  # need mise, gcloud and Homebrew. mkDefault: the same priority as home.nix,
  # so that both texts stay.
  programs.bash.bashrcExtra = lib.mkDefault (lib.mkBefore ''
    . ${./path.sh}
  '');

  mneme.localCompactor = false;

  programs.autojump.enable = true;
}
