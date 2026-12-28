# Options for values that are not in this public repo. The values come from the
# `private` flake input. With no values (private-stub), no file is written.
# The files are in the Nix store: identity data only, never secrets.
{ config, lib, ... }:

let
  cfg = config.my;
  mine = lib.concatMapStringsSep " | " (e: "user(exact:${builtins.toJSON e})") cfg.jj.mineEmails;
  exports =
    lib.optionals (cfg.goPrivate != [ ]) (map
      (name: "export ${name}=${lib.escapeShellArg (lib.concatStringsSep "," cfg.goPrivate)}")
      [ "GOPRIVATE" "GONOPROXY" "GONOSUMDB" ])
    ++ lib.optional (cfg.legacyDotfilesGitDir != null)
      "export DOTFILES_GIT_DIR=${lib.escapeShellArg cfg.legacyDotfilesGitDir}";
in
{
  options.my = {
    jj.mineEmails = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ ];
      description = "All author emails for the jj revset alias mine().";
    };
    goPrivate = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ ];
      description = "Module path patterns for GOPRIVATE, GONOPROXY and GONOSUMDB.";
    };
    legacyDotfilesGitDir = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      description = "Git dir for the `dotfiles` shell function.";
    };
  };

  config.home.file = lib.mkMerge [
    (lib.mkIf (cfg.jj.mineEmails != [ ]) {
      ".config/jj/conf.d/50-private.toml".text = ''
        [revset-aliases]
        'mine()' = ${builtins.toJSON mine}
      '';
    })
    (lib.mkIf (exports != [ ]) {
      ".private_exports".text = lib.concatStringsSep "\n" exports + "\n";
    })
  ];
}
