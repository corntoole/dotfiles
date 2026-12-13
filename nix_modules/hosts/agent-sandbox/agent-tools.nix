# Agent CLIs inside the VM. One-time setup by the user, for each user:
#   orb -m agent-sandbox -u agent   # then: agent-install-tools, pi, claude login
#   orb -m agent-sandbox -u lead    # then: agent-install-tools, claude login
#   orb -m agent-sandbox -u judge   # then: agent-install-tools, claude login
# agent has no Claude login since C5 (review C4 M2).
# Credentials stay in /home/agent; nothing secret lives in this config.
{ pkgs, ... }:

let
  pins = {
    "@anthropic-ai/claude-code" = "2.1.345";
    "@earendil-works/pi-coding-agent" = "1.9.1";
  };

  pkgLines = pkgs.lib.concatStringsSep "\n"
    (pkgs.lib.mapAttrsToList (n: v: "install_pin ${pkgs.lib.escapeShellArg n} ${pkgs.lib.escapeShellArg v}") pins);

  agent-install-tools = pkgs.writeShellApplication {
    name = "agent-install-tools";
    runtimeInputs = [ pkgs.nodejs_22 pkgs.coreutils pkgs.jq ];
    text = ''
      case "$(id -u)" in
        501) : "''${NPM_CONFIG_PREFIX:=/home/agent/.npm-global}" ;;
        1001) : "''${NPM_CONFIG_PREFIX:=/home/lead/.npm-global}" ;;
        1002) : "''${NPM_CONFIG_PREFIX:=/home/judge/.npm-global}" ;;
        *)
          echo "agent-install-tools: run as agent (501), lead (1001) or judge (1002), not uid $(id -u)" >&2
          exit 1
          ;;
      esac
      export NPM_CONFIG_PREFIX

      installed_version() {
        local f="$NPM_CONFIG_PREFIX/lib/node_modules/$1/package.json"
        if [ -r "$f" ]; then jq -r .version "$f"; fi
      }

      install_pin() {
        local name=$1 want=$2 have
        have=$(installed_version "$name")
        if [ "$have" = "$want" ]; then
          echo "$name@$want already installed, skipping"
        else
          npm install -g --no-fund --no-audit "$name@$want"
        fi
      }

      ${pkgLines}

      echo "Installed versions:"
      for n in ${pkgs.lib.escapeShellArgs (builtins.attrNames pins)}; do
        echo "  $n $(installed_version "$n")"
      done
    '';
  };
in
{
  environment.systemPackages = [ agent-install-tools ];
}
