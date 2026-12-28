{
  description = "Neutral stand-in for the private flake dotfiles-private";

  # Same shape as dotfiles-private. Empty values make the private module do nothing.
  outputs = { self }: {
    values.my = { };
  };
}
