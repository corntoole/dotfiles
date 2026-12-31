# Shared by model-broker.nix and egress.nix.
{
  # Fixed, below the range that NixOS gives to system users (999 downwards).
  uid = 450;
  # The broker listens here, for agent only. Below 1024: agent could take a
  # higher port while the broker is down, and send false model answers.
  listen = 940;
  # Squid port of the broker.
  squid = 3131;
}
