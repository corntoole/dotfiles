{ pkgs, ... }: {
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
}
