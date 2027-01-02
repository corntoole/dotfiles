# shellcheck shell=bash
# PATH order: project shell (devenv) > Nix > mise > Homebrew.
# A project shell keeps its own order.
if [ -z "${DEVENV_ROOT:-}${IN_NIX_SHELL:-}" ]; then
  _path_front() {
    local p=":${PATH}:"
    while [[ "$p" == *":$1:"* ]]; do p="${p/":$1:"/:}"; done
    p="${p#:}"
    PATH="$1:${p%:}"
  }
  # Lowest priority first: each call puts its directory in front.
  for _d in /opt/homebrew/sbin /opt/homebrew/bin "$HOME/.local/share/mise/shims" \
    /run/current-system/sw/bin "/etc/profiles/per-user/${USER:-$(id -un)}/bin"; do
    [ -d "$_d" ] && _path_front "$_d"
  done
  for _d in "$HOME/.local/bin" "$HOME/bin" "$HOME/.local/google-cloud-sdk/bin"; do
    [ -d "$_d" ] && [[ ":$PATH:" != *":$_d:"* ]] && PATH="$PATH:$_d"
  done
  export PATH
  unset _d
  unset -f _path_front
fi

# Work settings for every shell, project shells too. The employer flake writes
# this file.
if [ -r "$HOME/.config/shell/work.sh" ]; then
  . "$HOME/.config/shell/work.sh"
fi
