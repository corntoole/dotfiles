{
  users.users.corntoole = {
    name = "corntoole";
    home = "/Users/corntoole";
  };

  # VPN client. The work Mac lists its VPN tools in the employer flake.
  homebrew.casks = [ "viscosity" ];

  escapeHatch.entries = [
    {
      name = "libffi";
      manager = "brew";
      reason = "The Python environment of gcloud links to /opt/homebrew/opt/libffi.";
      added = "2026-12-25";
      expires = "2027-03-25";
      exit = "gcloud has a new Python environment without Homebrew libraries, or comes from Nix.";
    }
    {
      name = "npm:@smolai/forge";
      manager = "mise";
      version = "0.8.0";
      reason = "No Nix package. The git login for forge.smol.ai in .gitconfig uses it.";
      added = "2026-12-26";
      expires = "2027-03-25";
      exit = "This flake or nixpkgs has a package, and .gitconfig uses it.";
    }
  ];
}
