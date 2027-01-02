# Tools for the work Mac only; the user approved copilot, agy and gemini for this Mac on 2026-12-23; other agent tools need the user's approval.
{ pkgs, ... }: {
  environment.systemPackages = [
    pkgs.fast.copilot-cli
    pkgs.fast.gemini-cli
    pkgs.buf
    pkgs.cargo-binstall
    pkgs.cfssl
    pkgs.rustup
    pkgs.k9s
    pkgs.kail
    pkgs.kubectx
    pkgs.kubefwd
    pkgs.kustomize
    pkgs.stern
  ];
}
