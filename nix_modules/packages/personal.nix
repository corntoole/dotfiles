# Tools for the personal Mac only.
{ pkgs, ... }: {
  environment.systemPackages = [
    pkgs.fast.pi
  ];
}
