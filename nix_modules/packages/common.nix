{ pkgs, ... }:
let
  # Plain GNU names would hide the macOS tools.
  gnu-prefixed = pkgs.runCommand "gnu-prefixed" { } ''
    mkdir -p "$out/bin"
    ln -s ${pkgs.gnused}/bin/sed "$out/bin/gsed"
    ln -s ${pkgs.findutils}/bin/find "$out/bin/gfind"
    ln -s ${pkgs.findutils}/bin/xargs "$out/bin/gxargs"
    ln -s ${pkgs.gnumake}/bin/make "$out/bin/gmake"
    ln -s ${pkgs.gawk}/bin/gawk "$out/bin/gawk"
    # macOS does not have these, so the plain names hide nothing.
    for c in b2sum base32 basenc factor hostid nproc numfmt pinky ptx shred shuf tac timeout; do
      ln -s ${pkgs.coreutils}/bin/$c "$out/bin/$c"
    done
  '';
in
{
  environment.pathsToLink = [ "/share/bash-completion" ];

  # Login shells that `chsh` accepts. The Homebrew bash stays in the list until
  # no account uses it: remove it together with the Homebrew packages.
  environment.shells = [ pkgs.bashInteractive "/opt/homebrew/bin/bash" ];

  environment.systemPackages =
    [ pkgs.neovim
      pkgs.nixd
      pkgs.tree
      pkgs.starship
      pkgs.bat
      pkgs.eza
      pkgs.fzf
      pkgs.fast.jujutsu
      pkgs.ripgrep
      pkgs.zoxide
      pkgs.fast.jjui
      pkgs.fast.claude-code
      pkgs.fast.antigravity-cli
      pkgs.fast.bun
      pkgs.fast.uv
      pkgs.fast.devenv
      gnu-prefixed
      pkgs.ack
      pkgs.asciinema
      pkgs.atuin
      pkgs.coreutils-prefixed
      pkgs.difftastic
      pkgs.diskus
      pkgs.fd
      pkgs.gh
      pkgs.git
      pkgs.git-absorb
      pkgs.git-branchless
      pkgs.git-lfs
      pkgs.git-secrets
      pkgs.gitui
      pkgs.glow
      pkgs.gnupg
      pkgs.helix
      pkgs.hl-log-viewer
      pkgs.htop
      pkgs.httpie
      pkgs.hunk
      pkgs.jless
      pkgs.jq
      pkgs.jqp
      pkgs.lazydocker
      pkgs.lazygit
      pkgs.lnav
      pkgs.lynx
      pkgs.moreutils
      pkgs.mosh
      pkgs.p7zip
      pkgs.pigz
      pkgs.pinentry_mac
      pkgs.pv
      pkgs.rename
      pkgs.shellcheck
      pkgs.stgit
      pkgs.tealdeer
      pkgs.tmux
      pkgs.universal-ctags
      pkgs.vim
      pkgs.watch
      pkgs.wget
      pkgs.yq-go
      pkgs.yt-dlp
      pkgs.zellij
      pkgs.zmx
      pkgs.step-cli
      pkgs.otel-cli
      pkgs.ollama
      pkgs.qemu
      pkgs.certbot
      pkgs.testssl
      pkgs.dotenvx
      pkgs.grpcurl
      pkgs.grpcui
      # Global defaults for scripts and npx. Projects pin their own in devenv.nix.
      # Rule: the latest LTS version. pkgs.nodejs can be one LTS behind, so name
      # the version; the next LTS is 27 (October 2027). Python has no LTS.
      pkgs.nodejs_26
      pkgs.python3
    ];
}
