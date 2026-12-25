# Tools for the personal Mac only.
{ pkgs, ... }: {
  environment.systemPackages = [
    pkgs.fast.pi
    pkgs.fast.gemini-cli
    pkgs.heroku
    pkgs.goaccess
  ];

  home-manager.sharedModules = [ { programs.autojump.enable = true; } ];
}
