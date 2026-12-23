{ pkgs, ... }: {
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
    ];
}
