# Model-login broker (atelier#5, docs/agent-sandbox/credentials.md class 2).
#
# Pi workers (agent) send Radius requests to 127.0.0.1:940 with a dummy key.
# The broker adds the real key and sends them to https://radius.pi.dev through
# its own squid port. agent cannot read the key. egress.nix lets only agent
# connect to the broker, and lets the broker connect only to its squid port.
#
# Set or change the key (as root; asks for it, or reads it from stdin):
#   orb run -m agent-sandbox -u root model-broker-set-key
{ pkgs, ... }:

let
  ports = import ./model-broker-ports.nix;
  keyDir = "/var/lib/model-broker";

  broker = pkgs.buildGoModule {
    pname = "model-broker";
    version = "1";
    src = ./model-broker;
    vendorHash = null;
    env.CGO_ENABLED = 0;
  };

  model-broker-set-key = pkgs.writeShellApplication {
    name = "model-broker-set-key";
    runtimeInputs = [ pkgs.coreutils pkgs.systemd ];
    text = ''
      if [ "$(id -u)" != 0 ]; then
        echo "model-broker-set-key: run as root" >&2
        exit 1
      fi
      if [ -t 0 ]; then
        printf 'Radius API key (not shown): ' >&2
        IFS= read -rs key
        echo >&2
      else
        IFS= read -r key || [ -n "$key" ]
      fi
      case "$key" in
        "" | *[!!-~]*) echo "model-broker-set-key: empty key, or a character that is not permitted" >&2; exit 1 ;;
      esac
      umask 077
      tmp=$(mktemp ${keyDir}/.key.XXXXXX)
      trap 'rm -f "$tmp"' EXIT
      # printf is a shell builtin: the key is not in a process argument.
      printf '%s\n' "$key" > "$tmp"
      chown root:model-broker "$tmp"
      chmod 0640 "$tmp"
      mv "$tmp" ${keyDir}/key
      if [ -e /var/lib/sandbox-providers/off ]; then
        echo "The key is set. The broker stays stopped because personal providers are off."
        exit 0
      fi
      systemctl restart model-broker.service
      # The unit is "active" before the program has read the key.
      sleep 3
      if ! systemctl is-active --quiet model-broker.service; then
        echo "model-broker-set-key: the broker does not run; see: journalctl -u model-broker" >&2
        exit 1
      fi
      echo "The key is set and the broker runs."
    '';
  };

  # No secret: Pi needs a key that is not empty. If agent has a Radius login
  # in auth.json, Pi sends that one in its place, and the broker drops it.
  piModels = pkgs.writeText "pi-models.json" (builtins.toJSON {
    providers.radius = {
      baseUrl = "http://127.0.0.1:${toString ports.listen}/v1";
      apiKey = "dummy-key-the-broker-adds-the-real-one";
    };
  });
in
{
  environment.systemPackages = [ model-broker-set-key ];

  # Fixed uid: the nftables rules in egress.nix use it.
  users.users.model-broker = {
    uid = ports.uid;
    isSystemUser = true;
    group = "model-broker";
  };
  users.groups.model-broker = { };

  # Root owns the folder and the key: the broker can read them, not change them.
  systemd.tmpfiles.rules = [
    "d ${keyDir} 0750 root model-broker -"
  ];

  # As agent, not root: agent owns the path and can put symlinks in it.
  systemd.services.agent-pi-models = {
    description = "Give the Pi of agent the address of the model broker";
    wantedBy = [ "multi-user.target" ];
    path = [ pkgs.coreutils ];
    serviceConfig = {
      Type = "oneshot";
      User = "agent";
      Group = "users";
      NoNewPrivileges = true;
    };
    script = ''
      f=/home/agent/.pi/agent/models.json
      if [ ! -e "$f" ]; then
        mkdir -p /home/agent/.pi/agent
        install -m 0644 ${piModels} "$f"
      fi
    '';
  };

  systemd.services.model-broker = {
    description = "Add the Radius key to the model requests of the workers";
    wantedBy = [ "multi-user.target" ];
    after = [ "squid.service" "nftables.service" ];
    # Without the egress rules, lead and judge could reach the broker.
    requires = [ "nftables.service" ];
    unitConfig.ConditionPathExists = [ "${keyDir}/key" "!/var/lib/sandbox-providers/off" ];
    serviceConfig = {
      User = "model-broker";
      Group = "model-broker";
      ExecStart = toString [
        "${broker}/bin/model-broker"
        "-listen 127.0.0.1:${toString ports.listen}"
        "-upstream https://radius.pi.dev"
        "-proxy http://127.0.0.1:${toString ports.squid}"
        "-key-file ${keyDir}/key"
      ];
      Restart = "on-failure";
      RestartSec = 5;
      TimeoutStopSec = 20;
      MemoryMax = "2G";
      # A core dump would contain the key.
      LimitCORE = 0;
      UMask = "0077";
      NoNewPrivileges = true;
      PrivateTmp = true;
      PrivateDevices = true;
      ProtectSystem = "strict";
      ProtectHome = true;
      ProtectProc = "invisible";
      RestrictAddressFamilies = [ "AF_INET" ];
      RestrictNamespaces = true;
      LockPersonality = true;
      MemoryDenyWriteExecute = true;
      # Only for the port below 1024.
      AmbientCapabilities = [ "CAP_NET_BIND_SERVICE" ];
      CapabilityBoundingSet = [ "CAP_NET_BIND_SERVICE" ];
      SystemCallArchitectures = "native";
      SystemCallFilter = [ "@system-service" ];
    };
  };
}
