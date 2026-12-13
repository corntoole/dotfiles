# Signed transfer between the VM lead and the Mac (plan section 10, slice C2).
#
# VM side (this module), for user `lead` only:
#   lead-keygen                    one time: signing key, jj signing config,
#                                  prints the allowed_signers line for the Mac
#   lead-clone NAME SHA256         clone a seed bundle from /work/.lead-inbox
#   lead-export REPO DIR BOOKMARK  signed bundle to /work/.lead-outbox
# Mac side (home.nix links): lead-seed REPO, lead-import REPO-SEQ.
{ pkgs, ... }:

let
  leadUid = 1001;
  src = ./lead-transfer;
  py = pkgs.python3;
  tools = [ py pkgs.git pkgs.jujutsu pkgs.openssh pkgs.util-linux pkgs.coreutils ];

  requireLead = name: ''
    if [ "$(id -u)" != ${toString leadUid} ]; then
      echo "${name}: run as lead (uid ${toString leadUid}), not uid $(id -u)" >&2
      exit 1
    fi
  '';

  lead-export = pkgs.writeShellApplication {
    name = "lead-export";
    runtimeInputs = tools;
    text = ''
      ${requireLead "lead-export"}
      exec ${py}/bin/python3 -I ${src}/lead_export.py "$@"
    '';
  };

  lead-clone = pkgs.writeShellApplication {
    name = "lead-clone";
    runtimeInputs = tools;
    text = ''
      ${requireLead "lead-clone"}
      exec ${py}/bin/python3 -I ${src}/lead_clone.py "$@"
    '';
  };

  lead-keygen = pkgs.writeShellApplication {
    name = "lead-keygen";
    runtimeInputs = tools;
    text = ''
      ${requireLead "lead-keygen"}
      umask 077
      key="$HOME/.ssh/lead_signing"
      mkdir -p "$HOME/.ssh" "$HOME/.config/jj"
      if [ ! -f "$key" ]; then
        ssh-keygen -q -t ed25519 -N "" -C lead@agent-sandbox -f "$key"
      fi
      pub=$(cat "$key.pub")
      line="lead@agent-sandbox namespaces=\"git,lead-bundle\" $pub"
      printf '%s\n' "$line" > "$HOME/.ssh/allowed_signers"
      cfg="$HOME/.config/jj/config.toml"
      if [ ! -e "$cfg" ]; then
        cat > "$cfg" <<EOF
      [user]
      name = "lead"
      email = "lead@agent-sandbox"

      [signing]
      behavior = "own"
      backend = "ssh"
      key = "$key"

      [signing.backends.ssh]
      allowed-signers = "$HOME/.ssh/allowed_signers"
      EOF
      else
        echo "lead-keygen: $cfg exists; check it has the [signing] block for $key" >&2
      fi
      echo "Put this line in ~/.config/lead-import/allowed_signers on the Mac:"
      printf '%s\n' "$line"
    '';
  };
in
{
  environment.systemPackages = [ lead-export lead-clone lead-keygen ];
}
