# Signed transfer between the VM lead and the Mac (plan section 10, slice C2).
#
# VM side (this module), for user `lead` only:
#   lead-signing-setup             one time: jj signs through lead-signer;
#                                  prints the allowed_signers line for the Mac
#   lead-clone --stdin REPO SHA    clone/fetch a seed bundle (from lead-seed)
#   lead-export REPO DIR BOOKMARK  signed bundle to ~/.lead-outbox
#   lead-ssh-keygen                ssh-keygen; -Y sign goes to lead-signer
# Signer: user lead-signer holds the key; socket /run/lead-signer/sign.sock.
# Mac side (home.nix package): lead-seed, lead-import (both use orb run -u lead).
{ pkgs, ... }:

let
  leadUid = 1001;
  src = ./lead-transfer;
  signerDir = "/var/lib/lead-signer";
  signerPub = "${signerDir}/key.pub";
  signerSock = "/run/lead-signer/sign.sock";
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

  lead-ssh-keygen = pkgs.writeShellApplication {
    name = "lead-ssh-keygen";
    runtimeInputs = [ py pkgs.openssh ];
    text = ''
      export LEAD_REAL_SSH_KEYGEN=${pkgs.openssh}/bin/ssh-keygen
      exec ${py}/bin/python3 -I ${src}/lead_ssh_keygen.py "$@"
    '';
  };

  # One time, as lead: jj signs through lead-signer. Prints the Mac
  # allowed_signers line. --force rewrites an existing jj config.
  lead-signing-setup = pkgs.writeShellApplication {
    name = "lead-signing-setup";
    runtimeInputs = tools;
    text = ''
      ${requireLead "lead-signing-setup"}
      umask 077
      pub=${signerPub}
      [ -r "$pub" ] || { echo "lead-signing-setup: $pub missing (lead-signer-keygen.service)" >&2; exit 1; }
      cfg="$HOME/.config/jj/config.toml"
      mkdir -p "$HOME/.config/jj"
      if [ -e "$cfg" ] && [ "''${1:-}" != --force ]; then
        echo "lead-signing-setup: $cfg exists; use --force to rewrite it" >&2
        exit 1
      fi
      cat > "$cfg" <<EOF
      [user]
      name = "lead"
      email = "lead@agent-sandbox"

      [signing]
      behavior = "own"
      backend = "ssh"
      key = "$pub"

      [signing.backends.ssh]
      program = "lead-ssh-keygen"
      allowed-signers = "${signerDir}/allowed_signers"
      EOF
      echo "Put this line in ~/.config/lead-import/allowed_signers on the Mac:"
      cat ${signerDir}/allowed_signers
    '';
  };
in
{
  environment.systemPackages = [ lead-export lead-clone lead-ssh-keygen lead-signing-setup ];

  # Signer (review C4 M1): the key belongs to lead-signer; only members of
  # group lead-sign (the lead) can reach the socket, and the signer checks
  # the peer uid again. One JSON line per request in the journal
  # (journalctl -u 'lead-signer@*').
  users.users.lead-signer = { isSystemUser = true; group = "lead-signer"; };
  users.groups.lead-signer = { };
  users.groups.lead-sign.members = [ "lead" ];

  systemd.services.lead-signer-keygen = {
    description = "Create the lead signing key (once)";
    # No ordering before the socket (sockets.target is before basic.target:
    # a cycle). The signer instances require and follow this unit.
    wantedBy = [ "multi-user.target" ];
    path = [ pkgs.openssh pkgs.coreutils ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      User = "lead-signer";
      Group = "lead-signer";
      StateDirectory = "lead-signer";
      StateDirectoryMode = "0711";
      UMask = "0077";
    };
    script = ''
      cd ${signerDir}
      if [ ! -f key ]; then
        ssh-keygen -q -t ed25519 -N "" -C lead@agent-sandbox -f key
      fi
      printf 'lead@agent-sandbox namespaces="git,lead-bundle" %s\n' "$(cat key.pub)" > allowed_signers.tmp
      mv allowed_signers.tmp allowed_signers
      chmod 0644 key.pub allowed_signers
      chmod 0600 key
    '';
  };

  systemd.sockets.lead-signer = {
    wantedBy = [ "sockets.target" ];
    socketConfig = {
      ListenStream = signerSock;
      SocketUser = "root";
      SocketGroup = "lead-sign";
      SocketMode = "0660";
      DirectoryMode = "0755";
      Accept = true;
      MaxConnections = 8;
    };
  };

  systemd.services."lead-signer@" = {
    description = "Sign one request for the lead";
    requires = [ "lead-signer-keygen.service" ];
    after = [ "lead-signer-keygen.service" ];
    serviceConfig = {
      User = "lead-signer";
      Group = "lead-signer";
      StandardInput = "socket";
      StandardOutput = "socket";
      StandardError = "journal";
      Environment = [ "LEAD_SIGNER_SSH_KEYGEN=${pkgs.openssh}/bin/ssh-keygen" ];
      ExecStart = "${py}/bin/python3 -I ${src}/lead_signer.py";
      RuntimeMaxSec = 60;
      NoNewPrivileges = true;
      PrivateTmp = true;
      PrivateNetwork = true;
      PrivateDevices = true;
      ProtectSystem = "strict";
      ProtectHome = true;
      ReadOnlyPaths = [ signerDir ];
      RestrictAddressFamilies = [ "AF_UNIX" ];
      CapabilityBoundingSet = "";
      SystemCallFilter = [ "@system-service" ];
    };
  };
}
