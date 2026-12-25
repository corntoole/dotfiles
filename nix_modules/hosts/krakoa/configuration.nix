{
  users.users.corntoole = {
    name = "corntoole";
    home = "/Users/corntoole";
  };

  escapeHatch.entries = [
    {
      name = "libffi";
      manager = "brew";
      reason = "The Python environment of gcloud links to /opt/homebrew/opt/libffi.";
      added = "2026-12-25";
      expires = "2027-03-25";
      exit = "gcloud has a new Python environment without Homebrew libraries, or comes from Nix.";
    }
  ];
}
