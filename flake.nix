{
  description = "My System Configuration";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixpkgs-26.11";
    # Own pin for the agent-sandbox OrbStack machine, so it matches the NixOS
    # release OrbStack installs and updates without touching the other hosts.
    nixpkgs-sandbox.url = "github:NixOS/nixpkgs/nixos-25.11";
    nix-darwin.url = "github:nix-darwin/nix-darwin/nix-darwin-26.11";
    nix-darwin.inputs.nixpkgs.follows = "nixpkgs";
    home-manager = {
      url = "github:nix-community/home-manager/release-26.11";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    # Rex (prebuilt release) for the agent-sandbox login server; lead-in-VM.
    rex = {
      url = "https://pkgs.superlogical.com/rex/nix/stable.tar.gz";
      inputs.nixpkgs.follows = "nixpkgs-sandbox";
    };
    # These two move fast and can be updated alone with `nix flake update nixpkgs-fast llm-agents`.
    # The numtide binary cache is not used on purpose (user decision), so some tools can build locally.
    nixpkgs-fast.url = "github:NixOS/nixpkgs/nixpkgs-unstable";
    llm-agents = {
      url = "github:numtide/llm-agents.nix";
      inputs.nixpkgs.follows = "nixpkgs-fast";
    };
    # `tangled` CLI, built from source. Used on the personal host only.
    tangled = {
      url = "git+https://tangled.org/tangled.org/core";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    mneme = {
      url = "git+https://tangled.org/corntoole.tngl.sh/mneme";
      flake = false;
    };
    # Identity values that are not public, from a private repo. Without access,
    # use: --override-input private path:./private-stub
    private.url = "git+ssh://git@github.com/corntoole/dotfiles-private";
    # Employer scripts and configs. Their repo is not named here: hyperlight
    # replaces this stub with --override-input (bin/nix-switch).
    work.url = "path:./work-stub";
  };

  outputs = inputs@{ self, nixpkgs, nixpkgs-sandbox, nix-darwin, home-manager, rex, nixpkgs-fast, llm-agents, private, tangled, mneme, work }:
  let
    configuration = { ... }: {
      # Necessary for using flakes on this system.
      nix.settings.experimental-features = "nix-command flakes";

      # Enable alternative shell support in nix-darwin.
      # programs.fish.enable = true;

      # Set Git commit hash for darwin-version.
      system.configurationRevision = self.rev or self.dirtyRev or null;

      # Used for backwards compatibility, please read the changelog before changing.
      # $ darwin-rebuild changelog
      system.stateVersion = 5;

      nix = {
        enable = false;
      };
    };
    homeconfig = {
      imports = [ ./nix_modules/home/home.nix ];
      inherit (private.values) my;
    };
    nixosVmHostname = "nixos-vm";
    fastOverlay = import ./nix_modules/overlays/fast.nix { inherit nixpkgs-fast llm-agents; };
    globalModulesMacosArm = {
      # The platform the configuration will be used on.
      nixpkgs.hostPlatform = "aarch64-darwin";
      nixpkgs.overlays = [ fastOverlay ];
      security.pam.services.sudo_local.touchIdAuth = true;
    };
    globalModulesLinuxAarch64 = {
      # The platform the configuration will be used on.
      nixpkgs.hostPlatform = "aarch64-linux";
    };
  in
  {
    # New project: nix flake init -t ~/.dotfiles#devenv
    templates.devenv = {
      path = ./templates/devenv;
      description = "Project environment with devenv";
    };

    darwinConfigurations = {
      # Build darwin flake using:
      # $ darwin-rebuild build --flake .#hyperlight
      "hyperlight" = nix-darwin.lib.darwinSystem {
        modules = [
          configuration
          ./nix_modules/packages/common.nix
          ./nix_modules/packages/work.nix
          ./nix_modules/darwin/homebrew.nix
          ./nix_modules/darwin/escape-hatch.nix
          ( globalModulesMacosArm // ( import ./nix_modules/hosts/hyperlight/configuration.nix ) )
          ./nix_modules/hosts/hyperlight/darwin.nix
          work.darwinModules.default
          home-manager.darwinModules.home-manager {
            home-manager.useGlobalPkgs = true;
            home-manager.useUserPackages = true;
            home-manager.verbose = true;
            home-manager.extraSpecialArgs.mnemeSource = mneme;
            home-manager.users.corneliustoole.imports = [
              homeconfig
              ./nix_modules/home/mneme.nix
              ./nix_modules/hosts/hyperlight/home.nix
              work.homeModules.default
            ];
            home-manager.backupFileExtension = "backup";
          }
        ];
      };
      # Build darwin flake using:
      # $ darwin-rebuild build --flake .#krakoa
      "krakoa" = nix-darwin.lib.darwinSystem {
        modules = [
          configuration
          ./nix_modules/packages/common.nix
          ./nix_modules/packages/personal.nix
          ./nix_modules/darwin/homebrew.nix
          ./nix_modules/darwin/escape-hatch.nix
          ( globalModulesMacosArm // ( import ./nix_modules/hosts/krakoa/configuration.nix ) )
          home-manager.darwinModules.home-manager {
            # users.users.corntoole.home = /Users/corntoole;
            home-manager.useGlobalPkgs = true;
            home-manager.useUserPackages = true;
            home-manager.verbose = true;
            home-manager.extraSpecialArgs.mnemeSource = mneme;
            home-manager.users.corntoole.imports = [
              homeconfig
              ./nix_modules/home/services.nix
              ./nix_modules/home/mneme.nix
              tangled.homeManagerModules.cli
              { programs.tangled.enable = true; }
            ];
            home-manager.backupFileExtension = "backup";
          }
        ];
      };
    };

    nixosConfigurations = {
      # Build NixOS flake using:
      # $ nixos-rebuild switch --flake .#nixos-vm
      "${nixosVmHostname}" = nixpkgs.lib.nixosSystem {
        system = "aarch64-linux";
        modules = [
          ({ ... }: { networking.hostName = nixosVmHostname; })
          globalModulesLinuxAarch64
          (import ./nix_modules/hosts/nixos-vm/configuration.nix)
          home-manager.nixosModules.home-manager {
            home-manager.useGlobalPkgs = true;
            home-manager.useUserPackages = true;
            home-manager.verbose = true;
            home-manager.users.corneliustoole = homeconfig;
            home-manager.backupFileExtension = "backup";
          }
        ];
      };

      # Isolated OrbStack sandbox (no home-manager, no personal keys).
      "agent-sandbox" = nixpkgs-sandbox.lib.nixosSystem {
        system = "aarch64-linux";
        # devenv only: 25.11 has 1.x, which cannot use the lock files of 2.x.
        specialArgs.devenvRev = nixpkgs.rev;
        modules = [
          globalModulesLinuxAarch64
          rex.nixosModules.default
          (import ./nix_modules/hosts/agent-sandbox/configuration.nix)
        ];
      };
    };
  };
}
