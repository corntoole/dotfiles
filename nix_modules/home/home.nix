{ config, lib, pkgs, ...}:

let
  dotfiles = "${config.home.homeDirectory}/.dotfiles";
  # Mac side of the signed lead transfer, copied into the store (review C4
  # B1): a lead commit in the checkout changes these tools only after the
  # user reviews it and runs home-manager switch.
  leadTransfer = ../hosts/agent-sandbox/lead-transfer;
  leadTransferMac = pkgs.runCommand "lead-transfer-mac" { } ''
    lib=$out/libexec/lead-transfer
    mkdir -p $lib $out/bin
    cp ${leadTransfer + "/lead_import.py"} $lib/lead_import.py
    cp ${leadTransfer + "/lead_seed.py"} $lib/lead_seed.py
    for t in import seed; do
      printf '#!/bin/sh\nexec /usr/bin/python3 -I %s/lead_%s.py "$@"\n' "$lib" "$t" > $out/bin/lead-$t
      chmod 0555 $out/bin/lead-$t
    done
  '';
in

{
  imports = [ ./private.nix ];

  # this is internal compatibility configuration
  # for home-manager, don't change this!
  home.stateVersion = "23.05";
  # Let home-manager install and manage itself.
  programs.home-manager.enable = true;

  home.packages = with pkgs; [
    pkgs.neovim
    pkgs.blesh
    pkgs.shfmt
    pkgs.gitleaks
    leadTransferMac
  ];
  home.file = {
    ".aliases".source = ../../.aliases;
    ".bashrc_extra".source = ../../.bash_profile;
    ".bash_prompt".source = ../../.bash_prompt;
    ".curlrc".source = ../../.curlrc;
    ".editorconfig".source = ../../.editorconfig;
    ".exports".source = ../../.exports;
    ".extra".source = ../../.extra;
    ".functions".source = ../../.functions;
    ".gdbinit".source = ../../.gdbinit;
    ".gitattributes".source = ../../.gitattributes;
    ".gitconfig".source = ../../.gitconfig;
    ".gitignore".source = ../../.gitignore;
    ".gvimrc".source = ../../.gvimrc;
    ".hgignore".source = ../../.hgignore;
    ".hushlogin".source = ../../.hushlogin;
    ".inputrc".source = ../../.inputrc;
    ".macos".source = ../../.macos;
    ".osx".source = ../../.osx;
    ".screenrc".source = ../../.screenrc;
    ".tmux.conf".source = ../../.tmux.conf;
    ".vimrc".source = ../../.vimrc;
    ".wgetrc".source = ../../.wgetrc;
    ".config/starship.toml".source = ../../dot_config/starship.toml;
    ".config/jj/config.toml".source = ../../dot_config/jj/config.toml;
    ".config/nvim".source = config.lib.file.mkOutOfStoreSymlink "${dotfiles}/dot_config/nvim";
    ".config/lazyvim".source = config.lib.file.mkOutOfStoreSymlink "${dotfiles}/dot_config/lazyvim";
    ".config/claude/lead-sandbox-settings.json".source = config.lib.file.mkOutOfStoreSymlink "${dotfiles}/dot_config/claude/lead-sandbox-settings.json";
    ".local/bin/claude-nosandbox".source = config.lib.file.mkOutOfStoreSymlink "${dotfiles}/dot_config/claude/claude-nosandbox";
    ".local/bin/claude-lead".source = config.lib.file.mkOutOfStoreSymlink "${dotfiles}/dot_config/claude/claude-lead";
    ".local/bin/lead-vm".source = config.lib.file.mkOutOfStoreSymlink "${dotfiles}/dot_config/claude/lead-vm";
    # lead-import and lead-seed come from leadTransferMac (store), not links.
    # The other links here stay out-of-store by the user's choice: review lead
    # commits only in a separate jj workspace, never in this checkout.
    ".config/claude/lead-plugin".source = config.lib.file.mkOutOfStoreSymlink "${dotfiles}/dot_config/claude/lead-plugin";
    # Store copy, not a link into the checkout: a sandboxed pi can write its
    # workdir, and the launcher runs before Seatbelt applies. Edits to
    # bin/pi-sandbox take effect after the next switch.
    # Store copy for the same reason: `jj push` runs it.
    ".local/bin/dotfiles-scan" = {
      source = ../../bin/dotfiles-scan;
      executable = true;
    };
    ".local/bin/jj-ship" = {
      source = ../../bin/jj-ship;
      executable = true;
    };
    ".local/bin/pi-sandbox" = {
      source = ../../bin/pi-sandbox;
      executable = true;
    };
  };

  home.sessionVariables = {
    EDITOR = "nvim";
  };

  programs.bash.enable = true;

  programs.bash = {
    bashrcExtra = lib.mkDefault ''
        [ -n "$PS1" ] && [[ $- == *i* ]] && source -- "$(blesh-share)"/ble.sh --attach=none
        [ -n "$PS1" ] && source ~/.bashrc_extra
        [[ ! ''${BLE_VERSION-} ]] || ble-attach
    '';
  };

  programs.ssh = {
    enable = true;
    matchBlocks = {
      "github.com" = {
        user = "git";
        identityFile = lib.mkDefault [ "~/.ssh/id_ed25519" ];
        identitiesOnly = true;
      };
      # Rex servers in the OrbStack VM agent-sandbox (plan 10.1 C0-4). Values
      # from ~/.orbstack/ssh/config. Use:
      #   rex -S ssh://agent-sandbox-rex/run/rex-judge/login-server.sock ls
      "agent-sandbox-rex" = {
        hostname = "127.0.0.1";
        port = 32222;
        user = "lead@agent-sandbox";
        identityFile = [ "~/.orbstack/ssh/id_ed25519" ];
        identitiesOnly = true;
        proxyCommand = "'/Applications/OrbStack.app/Contents/Frameworks/OrbStack Helper.app/Contents/MacOS/OrbStack Helper' ssh-proxy-fdpass 501 ${config.home.homeDirectory}";
        extraOptions.UserKnownHostsFile = "~/.orbstack/ssh/known_hosts";
      };
    };
  };
}
