{
  description = "Stand-in for the employer flake, which is not public";

  # Same shape as the employer flake. hyperlight must replace this input:
  # bin/nix-switch does it. The other hosts do not import it.
  outputs = { self }: {
    darwinModules.default = {
      assertions = [
        {
          assertion = false;
          message = "hyperlight needs the employer flake: use bin/nix-switch, or pass --override-input work <URL> --no-write-lock-file.";
        }
      ];
    };
    homeModules.default = { };
  };
}
