append_to_path() {
  # Use a default value of 'PATH' for the variable name
  local var_name=${2:-PATH}

  # Use 'declare -n' to create a nameref, which makes the local variable
  # an alias for the global variable passed in, allowing modification.
  declare -n path_var=$var_name

  # Check if the directory is already in the specified variable
  if [[ ":${path_var}:" != *":$1:"* ]]; then
    export $var_name="${path_var}:${1}"
  fi
}

prepend_to_path() {
  local var_name=${2:-PATH}
  declare -n path_var=$var_name

  if [[ ":${path_var}:" != *":$1:"* ]]; then
    export $var_name="${1}:${path_var}"
  fi
}

# Initialize BREW_CMD to an empty string
BREW_CMD=""

# --- macOS Checks ---

# 1. Check for Apple Silicon/ARM-based Mac (Default path)
if [ -x "/opt/homebrew/bin/brew" ]; then
  BREW_CMD="/opt/homebrew/bin/brew"
fi

# 2. Check for Intel-based Mac (Default path)
if [ -z "$BREW_CMD" ] && [ -x "/usr/local/bin/brew" ]; then
  BREW_CMD="/usr/local/bin/brew"
fi

# --- Linuxbrew Check ---

# 3. Check for Linuxbrew (Default path in a user's home directory)
if [ -z "$BREW_CMD" ] && [ -x "$HOME/.linuxbrew/bin/brew" ]; then
  BREW_CMD="$HOME/.linuxbrew/bin/brew"
fi

# --- Fallback to standard PATH search ---

# 4. If not found in default locations, try 'which' (Relies on PATH being set correctly)
if [ -z "$BREW_CMD" ]; then
  # which returns the path to the executable or nothing if not found
  BREW_CMD=$(which brew 2>/dev/null)
fi

# --- Output and Conclusion ---

if [ -n "$BREW_CMD" ]; then
  # To make the variable available in the calling shell,
  # you would typically 'source' this script, or the
  # variable assignment would be done in your shell's
  # profile script (e.g., .bashrc, .zshrc).
  eval "$(${BREW_CMD} shellenv)"
  unset BREW_CMD
else
  echo "❌ Homebrew command 'brew' was not found in common locations or in the PATH."
  echo "Homebrew was not initialized"
fi

# add /usr/local/bin to PATH if it's not already there
append_to_path /usr/local/bin

# add /usr/local/sbin to PATH if it's not already there
append_to_path /usr/local/sbin

# Add `~/bin`, et. al. to the `$PATH`
append_to_path ${HOME}/bin
append_to_path ${HOME}/sw/bin
append_to_path ${HOME}/.local/bin

# The Rex terminal sets REX_BIN_DIR, but /etc/bashrc resets the PATH.
[ -n "${REX_BIN_DIR:-}" ] && append_to_path "${REX_BIN_DIR}"

if [ -d "${HOME}/Zing/bin" ]; then
  append_to_path ${HOME}/Zing/bin
  export GOPATH=${HOME}/Zing
fi

if [ -d "/run/current-system/sw/bin" ]; then
  prepend_to_path /run/current-system/sw/bin
fi

# Load the shell dotfiles, and then some:
# * ~/.path can be used to extend `$PATH`.
# * ~/.extra can be used for other settings you don’t want to commit.
for file in ~/.{path,bash_prompt,exports,aliases,functions,extra}; do
  [ -r "$file" ] && [ -f "$file" ] && source "$file"
done
unset file

# Work settings for interactive shells. The employer flake writes this file.
if [ -r "$HOME/.config/shell/work-interactive.sh" ]; then
  source "$HOME/.config/shell/work-interactive.sh"
fi

# Case-insensitive globbing (used in pathname expansion)
shopt -s nocaseglob

# Append to the Bash history file, rather than overwriting it
shopt -s histappend

# Autocorrect typos in path names when using `cd`
shopt -s cdspell

# Enable some Bash 4 features when possible:
# * `autocd`, e.g. `**/qux` will enter `./foo/bar/baz/qux`
# * Recursive globbing, e.g. `echo **/*.txt`
for option in autocd globstar; do
  shopt -s "$option" 2>/dev/null
done

# Add tab completion for many Bash commands
#if which brew &> /dev/null && [ -f "$(brew --prefix)/share/bash-completion/bash_completion" ]; then
#	source "$(brew --prefix)/share/bash-completion/bash_completion";
#elif [ -f /etc/bash_completion ]; then
#	source /etc/bash_completion;
#fi;
[[ -r "/usr/local/etc/profile.d/bash_completion.sh" ]] && . "/usr/local/etc/profile.d/bash_completion.sh"

# Enable tab completion for `g` by marking it as an alias for `git`
if type _git &>/dev/null && [ -f /usr/local/etc/bash_completion.d/git-completion.bash ]; then
  complete -o default -o nospace -F _git g
fi

# Add tab completion for SSH hostnames based on ~/.ssh/config, ignoring wildcards
[ -e "$HOME/.ssh/config" ] && complete -o "default" -o "nospace" -W "$(grep "^Host" ~/.ssh/config | grep -v "[?*]" | cut -d " " -f2- | tr ' ' '\n')" scp sftp ssh

# Add tab completion for `defaults read|write NSGlobalDomain`
# You could just use `-g` instead, but I like being explicit
complete -W "NSGlobalDomain" defaults

# Add `killall` tab completion for common apps
complete -o "nospace" -W "Contacts Calendar Dock Finder Mail Safari iTunes SystemUIServer Terminal Twitter" killall

# TODO: factor out env var for gcloud SDK root
# The next line updates PATH for the Google Cloud SDK.
[[ -f "${HOME}/.local/google-cloud-sdk/path.bash.inc" ]] && . ${HOME}/.local/google-cloud-sdk/path.bash.inc

# The next line enables shell command completion for gcloud.
[[ -f "${HOME}/.local/google-cloud-sdk/completion.bash.inc" ]] && . ${HOME}/.local/google-cloud-sdk/completion.bash.inc

# Added by OrbStack: command-line tools and integration
source ~/.orbstack/shell/init.bash 2>/dev/null || :

# pnpm
export PNPM_HOME="${HOME}/Library/pnpm"
case ":$PATH:" in
*":$PNPM_HOME:"*) ;;
*) export PATH="$PNPM_HOME:$PATH" ;;
esac
# pnpm end
#
# test

#THIS MUST BE AT THE END OF THE FILE FOR SDKMAN TO WORK!!!
export SDKMAN_DIR="$HOME/.sdkman"
[[ -s "$HOME/.sdkman/bin/sdkman-init.sh" ]] && source "$HOME/.sdkman/bin/sdkman-init.sh"

[[ -f ~/.bash-preexec.sh ]] && source ~/.bash-preexec.sh
eval "$(atuin init bash)"

# PATH order on macOS: project environment (devenv) > Nix > mise > Homebrew.
# Remove the Nix directories before mise starts, and add them in front after it.
# If they are only moved after mise starts, mise is first again after a `cd`.
# Not on NixOS: there /run/wrappers/bin must stay before the system directory.
remove_from_path() {
  local p=":${PATH}:"
  while [[ "$p" == *":$1:"* ]]; do
    p="${p/":$1:"/:}"
  done
  p="${p#:}"
  PATH="${p%:}"
}

nix_bin_dirs=()
if [[ "$OSTYPE" == darwin* ]]; then
  for dir in "/etc/profiles/per-user/${USER:-$(id -un)}/bin" /run/current-system/sw/bin; do
    [ -d "$dir" ] && nix_bin_dirs+=("$dir")
  done
fi

mise_path=$(command -v mise)

for dir in "${nix_bin_dirs[@]}"; do
  remove_from_path "$dir"
done

if [[ -n ${mise_path} ]]; then
  eval "$(${mise_path} activate bash)"
fi

for ((i = ${#nix_bin_dirs[@]} - 1; i >= 0; i--)); do
  PATH="${nix_bin_dirs[i]}:${PATH}"
done
export PATH
unset dir i nix_bin_dirs mise_path
unset -f remove_from_path
