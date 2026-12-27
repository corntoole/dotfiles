# Agent CLIs inside the VM. One-time setup by the user, for each user:
#   orb -m agent-sandbox -u agent   # then: agent-install-tools, pi, claude login
#   orb -m agent-sandbox -u lead    # then: agent-install-tools, claude login
#   orb -m agent-sandbox -u judge   # then: agent-install-tools, claude login
# agent has no Claude login since C5 (review C4 M2).
# Credentials stay in /home/agent; nothing secret lives in this config.
{ pkgs, ... }:

let
  pins = {
    "@anthropic-ai/claude-code" = "2.1.352";
    "@earendil-works/pi-coding-agent" = "1.12.0";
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
  # Root-owned Claude Code for lead-claude and judge panes (review C5 M2):
  # neither lead nor judge can change /opt/claude-code. Run as root, once and
  # after a pin change:  orb run -m agent-sandbox -u root sandbox-install-claude
  # Root egress is not limited by the per-uid rules; npm checks the tarball
  # integrity from the registry metadata.
  claudePin = pins."@anthropic-ai/claude-code";
  sandbox-install-claude = pkgs.writeShellApplication {
    name = "sandbox-install-claude";
    runtimeInputs = [ pkgs.nodejs_22 pkgs.coreutils pkgs.findutils ];
    text = ''
      if [ "$(id -u)" != 0 ]; then
        echo "sandbox-install-claude: run as root" >&2
        exit 1
      fi
      umask 022
      prefix=/opt/claude-code
      tmp=$(mktemp -d /opt/.claude-code-new.XXXXXX)
      npm install -g --no-fund --no-audit --cache /root/.npm --prefix "$tmp" \
        "@anthropic-ai/claude-code@${claudePin}"
      chown -R root:root "$tmp"
      chmod -R go-w "$tmp"
      chmod 0755 "$tmp"
      rm -rf "$prefix.old"
      if [ -e "$prefix" ]; then mv "$prefix" "$prefix.old"; fi
      mv "$tmp" "$prefix"
      rm -rf "$prefix.old"
      "$prefix/bin/claude" --version
    '';
  };
in
{
  environment.systemPackages = [ agent-install-tools sandbox-install-claude ];
}
