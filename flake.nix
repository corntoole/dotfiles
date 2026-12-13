{
  description = "My System Configuration";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixpkgs-unstable";
    # Own pin for the agent-sandbox OrbStack machine, so it matches the NixOS
    # release OrbStack installs and updates without touching the other hosts.
    nixpkgs-sandbox.url = "github:NixOS/nixpkgs/nixos-25.11";
    determinate.url = "https://flakehub.com/f/DeterminateSystems/determinate/0.1";
    nix-darwin.url = "github:LnL7/nix-darwin/master";
    nix-darwin.inputs.nixpkgs.follows = "nixpkgs";
    home-manager = {
      url = "github:nix-community/home-manager";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    # Rex (prebuilt release) for the agent-sandbox login server; lead-in-VM.
    rex = {
      url = "https://pkgs.superlogical.com/rex/nix/stable.tar.gz";
      inputs.nixpkgs.follows = "nixpkgs-sandbox";
    };
  };

  outputs = inputs@{ self, nixpkgs, nixpkgs-sandbox, determinate, nix-darwin, home-manager, rex }:
  let
    configuration = { lib, pkgs, ... }: {
      # List packages installed in system profile. To search by name, run:
      # $ nix-env -qaP | grep wget
      environment.systemPackages =
        [ pkgs.neovim
          pkgs.nixd
          pkgs.tree
          pkgs.starship
          pkgs.bat
          pkgs.eza
          pkgs.fzf
          pkgs.jujutsu
          pkgs.ripgrep
          pkgs.zoxide
        ];

      # Necessary for using flakes on this system.
      nix.settings.experimental-features = "nix-command flakes";

      # Enable alternative shell support in nix-darwin.
      # programs.fish.enable = true;

      # Set Git commit hash for darwin-version.
      system.configurationRevision = self.rev or self.dirtyRev or null;

      # Used for backwards compatibility, please read the changelog before changing.
      # $ darwin-rebuild changelog
      system.stateVersion = 5;

      # The platform the configuration will be used on.
      nixpkgs.hostPlatform = lib.mkDefault "x86_64-darwin";

      nix = {
        enable = false;
      };

      homebrew = {
        enable = false;

        taps = [
          "bufbuild/buf"
          "homebrew/bundle"
          "homebrew/services"
          "jesseduffield/lazydocker"
          #"jorgelbg/tap"
          #"txn2/tap"
          #"withgraphite/tap"
        ];

        brews = [
          "asciinema"
          #"atuin", restart_service: :changed
          "atuin"
          "autojump"
          #"bash"
          #"bash-completion@2"
          #"bat"
          "cargo-binstall"
          "cfssl"
          #"cmake"
          #"coreutils"
          "difftastic"
          "fd"
          "fzf"
          "gawk"
          "gh"
          #"git"
          "git-branchless"
          #"gitui"
          #"glow"
          "gnutls"
          "gnupg"
          #"go"
          #"golangci-lint"
          #"grpc"
          #"helix"
          #"htop"
          #"httpie", link: false
          "hub"
          "jless"
          "jq"
          "k9s"
          "kubectx"
          "kustomize"
          "lazygit"
          #"llvm@17"
          #"make"
          "mas"
          #"node"
          #"mongosh"
          #"tree-sitter"
          #"neovim"
          "pinentry-mac"
          #"protoc-gen-go"
          #"protoc-gen-go-grpc"
          "ripgrep"
          "rust"
          #"stgit"
          #"tree"
          #"wget"
          #"yarn"
          #"yq"
          "zellij"
          #"bradleyjkemp/formulae/grpc-tools"
          "bufbuild/buf/buf"
          #"grpcmd/tap/grpcmd"
          "jesseduffield/lazydocker/lazydocker"
          # "jorgelbg/tap/pinentry-touchid"
          #"withgraphite/tap/graphite"
          "neurosnap/tap/zmx"
        ];

        casks = [
          "1password"
          "1password-cli"
          "alfred"
          "arc"
          "caffeine"
          #"font-hack-nerd-font"
          #"font-monaspace"
          # "gpg-suite-pinentry"
          "httpie"
          "jetbrains-toolbox"
          "kitty"
          #"libreoffice"
          "licecap"
          "logi-options+"
          "logseq"
          "mongodb-compass"
          "orbstack"
          #"rancher"
          "rectangle"
          "viscosity"
          "warp"
          "zed"
          "zoom"
        ];

        masApps = {
         "1Password for Safari" = 1569813296;
         "Boop" = 1518425043;
         "Bumpr" = 1166066070;
         "Dato" = 1470584107;
         "Pastebot" = 1179623856;
         #"Session Pal" = 1515213004;
         "Slack" = 803453959;
         "Soulver 3" = 1508732804;
         "Vinegar" = 1591303229;
        };
      };
    };
    homeconfig = import ./nix_modules/home/home.nix;
    nixosVmHostname = "nixos-vm";
    globalModulesMacos =  {
      # The platform the configuration will be used on.
      nixpkgs.hostPlatform = "x86_64-darwin";
      security.pam.services.sudo_local.touchIdAuth = true;
    };
    globalModulesMacosArm = {
      # The platform the configuration will be used on.
      nixpkgs.hostPlatform = "aarch64-darwin";
      security.pam.services.sudo_local.touchIdAuth = true;
      homebrew.brewPrefix = "/opt/homebrew/bin";
    };
    globalModulesLinuxAarch64 = {
      # The platform the configuration will be used on.
      nixpkgs.hostPlatform = "aarch64-linux";
    };
  in
  {
    darwinConfigurations = {
      # Build darwin flake using:
      # $ darwin-rebuild build --flake .#aus-2226-ml
      "aus-2226-ml" = nix-darwin.lib.darwinSystem {
        modules = [
          # determinate.darwinModules.default
          configuration
          ( globalModulesMacos // ( import ./nix_modules/hosts/aus-2226-ml/configuration.nix ) )
          home-manager.darwinModules.home-manager {
            home-manager.useGlobalPkgs = true;
            home-manager.useUserPackages = true;
            home-manager.verbose = true;
            home-manager.users.ctoole = homeconfig;
            home-manager.backupFileExtension = "backup";
          }
        ];
      };
      # Build darwin flake using:
      # $ darwin-rebuild build --flake .#krakoa
      "hyperlight" = nix-darwin.lib.darwinSystem {
        modules = [
          configuration
          ( globalModulesMacosArm // ( import ./nix_modules/hosts/hyperlight/configuration.nix ) )
          home-manager.darwinModules.home-manager {
            home-manager.useGlobalPkgs = true;
            home-manager.useUserPackages = true;
            home-manager.verbose = true;
            home-manager.users.corneliustoole = homeconfig;
            home-manager.backupFileExtension = "backup";
          }
        ];
      };
      # Build darwin flake using:
      # $ darwin-rebuild build --flake .#krakoa
      "krakoa" = nix-darwin.lib.darwinSystem {
        modules = [
          configuration
          ( globalModulesMacosArm // ( import ./nix_modules/hosts/krakoa/configuration.nix ) )
          home-manager.darwinModules.home-manager {
            # users.users.corntoole.home = /Users/corntoole;
            home-manager.useGlobalPkgs = true;
            home-manager.useUserPackages = true;
            home-manager.verbose = true;
            home-manager.users.corntoole = homeconfig;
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
        modules = [
          globalModulesLinuxAarch64
          rex.nixosModules.default
          (import ./nix_modules/hosts/agent-sandbox/configuration.nix)
        ];
      };
    };
  };
}
