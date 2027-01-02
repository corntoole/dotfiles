# Tools for the personal Mac only.
{ pkgs, ... }: {
  environment.systemPackages = [
    pkgs.fast.pi
    pkgs.fast.gemini-cli
    pkgs.heroku
    pkgs.goaccess
    # Not on the work Mac: its atuin is newer than the one here, and an older
    # version cannot open the database.
    pkgs.atuin
  ];

  home-manager.sharedModules = [ { programs.autojump.enable = true; } ];
}
