# Root command that turns the personal model providers (Radius, OpenRouter) off
# for employer work (atelier#5, docs/agent-sandbox/runbooks/provider-switch.md).
# egress.nix and model-broker.nix read the marker at each service start, so the
# mode survives a restart and a rebuild.
{ pkgs, ... }:

{
  environment.systemPackages = [
    (pkgs.writeShellApplication {
      name = "sandbox-providers";
      runtimeInputs = [ pkgs.coreutils pkgs.diffutils pkgs.systemd ];
      inheritPath = false;
      text = ''
        dir=/var/lib/sandbox-providers
        marker=$dir/off
        include=/run/squid-providers/mode.conf
        key=/var/lib/model-broker/key
        rc=0

        fail() {
          echo "sandbox-providers: $*" >&2
          rc=1
        }

        status() {
          local mode=on rule='# Personal providers on' broker expected=active
          if [ -e "$marker" ]; then
            mode=off
            rule='http_access deny personal_providers'
            expected=inactive
          fi
          echo "Personal providers: $mode"
          systemctl is-active --quiet squid.service || fail 'Squid is not active'
          cmp -s "$include" <(printf '%s\n' "$rule") || fail "Squid include does not match mode $mode"
          broker=$(systemctl show --property=ActiveState --value model-broker.service) || fail 'cannot read broker state'
          # A failed broker does not run either.
          if [ "$mode" = off ] && [ "$broker" = failed ]; then broker=inactive; fi
          if [ "$mode" = on ]; then
            if [ "$EUID" != 0 ]; then
              echo 'Broker key: unknown (run status as root to check it)'
              if [ "$broker" = inactive ]; then
                fail 'cannot verify an inactive broker without checking its key'
                return
              fi
            elif [ ! -e "$key" ]; then
              echo 'No broker key is set.'
              expected=inactive
            fi
          fi
          [ "$broker" = "$expected" ] || fail "broker state is ''${broker:-unknown}; expected $expected"
        }

        usage() { echo 'Usage: sandbox-providers off|on|status' >&2; exit 2; }
        [ "$#" = 1 ] || usage
        case "$1" in
          status) status; exit "$rc" ;;
          off|on) ;;
          *) usage ;;
        esac
        [ "$EUID" = 0 ] || { fail 'run as root to change the mode'; exit "$rc"; }

        if [ "$1" = off ]; then
          install -d -m 0755 -o root -g root "$dir" || fail 'cannot create marker directory'
          install -m 0644 -o root -g root /dev/null "$marker" || fail 'cannot write off marker'
          sync "$marker" "$dir" || fail 'cannot save off marker to disk'
          systemctl stop model-broker.service || fail 'cannot stop broker'
        else
          rm -f "$marker" || fail 'cannot remove off marker'
        fi
        echo 'Restarting Squid. Claude sessions for lead and judge lose their connections for a few seconds.'
        systemctl restart squid.service || fail 'cannot restart Squid'
        if [ "$1" = on ]; then
          systemctl start model-broker.service || fail 'cannot start broker'
        fi
        status
        exit "$rc"
      '';
    })
  ];
}
