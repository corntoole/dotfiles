{ ... }: {
  homebrew = {
    enable = false;
    prefix = "/opt/homebrew";

    # Command-line tools come from Nix. Only these two stay: mas installs
    # masApps, and mise supplies tools of the escape hatch.
    brews = [
      "mas"
      "mise"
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
}
