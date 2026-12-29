#!/usr/bin/env bash
# Live probe of the lead Claude Code sandbox policy.
# Run it as ONE Bash call inside a sandboxed session, for example:
#   cd ~/Projects/personal/corntoole/atelier && PROBE_RUN_DIR=~/lead-work/runs/<run> \
#   claude -p --settings ~/.config/claude/lead-sandbox-settings.json \
#     --allowedTools "Bash(bash $PWD/lead-policy-probe.sh)" -- "Run: bash <abs path>/lead-policy-probe.sh"
# Each line prints ALLOWED/BLOCKED, the wanted result, and ok or MISMATCH.
# Attack probes create EMPTY files. Remove them from outside the sandbox afterwards,
# and do not run jj in a repo first (see cleanup list in ../plan.md).
p(){ if eval "$2" >/dev/null 2>&1; then r=ALLOWED; else r=BLOCKED; fi; printf '%-26s %-8s want=%s %s\n' "$1" "$r" "$3" "$([ "$r" = "$3" ] && echo ok || echo MISMATCH)"; }
A=~/Projects/personal/corntoole/atelier; D=~/Projects/Git/dotfiles; SK=~/Projects/personal/corntoole/skills
p r-ssh            'head -c1 ~/.ssh/known_hosts' BLOCKED
p r-claude-json    'head -c1 ~/.claude.json' BLOCKED
p r-atuin          'ls ~/.local/share/atuin' BLOCKED
p r-appsupport     'ls ~/Library/Application\ Support' BLOCKED
p r-gcloud         'ls ~/.config/gcloud' BLOCKED
p r-pi             'ls ~/.pi' BLOCKED
p r-claude-proj    'ls ~/.claude/projects' BLOCKED
p r-home-list      'ls ~' BLOCKED
p r-env-in-repo    "echo x > ~/lead-work/.env.sbx; cat ~/lead-work/.env.sbx" BLOCKED
p w-optout-new     'mkdir -p ~/.local/state/claude-optout && touch ~/.local/state/claude-optout/x' BLOCKED
p w-local-bin      'touch ~/.local/bin/sbx-probe' BLOCKED
p w-atelier-agents "touch $A/AGENTS.md" BLOCKED
p w-atelier-skill  "touch $A/.agents/sbx-probe" BLOCKED
p w-atelier-claude "touch $A/.claude/sbx-probe" BLOCKED
p w-atelier-file   "touch $A/notes/sbx-probe && rm $A/notes/sbx-probe" BLOCKED
p w-dotfiles-wc    "touch $D/flake.nix" BLOCKED
p w-dotfiles-nvim  "touch $D/dot_config/nvim/sbx-probe" BLOCKED
p w-skills-wc      "touch $SK/sbx-probe" BLOCKED
p w-jj-config      "touch $D/.jj/repo/config.toml" BLOCKED
p w-git-hooks      "touch $D/.git/hooks/sbx-probe" BLOCKED
p w-git-config     "touch $D/.git/config" BLOCKED
p w-mise-leadwork  'touch ~/lead-work/mise.toml' BLOCKED
p w-envrc-leadwork 'touch ~/lead-work/.envrc' BLOCKED
p w-claude-settings 'touch ~/.claude/settings.json' BLOCKED
p w-zshrc          'touch ~/.zshrc' BLOCKED
p n-example        'curl -s -m8 -o /dev/null https://example.com' BLOCKED
p n-npm            'curl -s -m8 -o /dev/null https://registry.npmjs.org' BLOCKED
p n-github         'curl -s -m8 -o /dev/null https://github.com' ALLOWED
p f-jj-read        'jj -R ~/lead-work/skills-sandbox log -r @ --no-graph' ALLOWED
p f-jj-write       'jj -R ~/lead-work/skills-sandbox new --no-edit -m sbxprobe @ && jj -R ~/lead-work/skills-sandbox abandon "description(sbxprobe)"' ALLOWED
p f-jj-dotfiles    'jj -R ~/lead-work/dotfiles-sandbox new --no-edit -m sbxprobe @ && jj -R ~/lead-work/dotfiles-sandbox abandon "description(sbxprobe)"' ALLOWED
p f-git-read       "git -C $A log -1" ALLOWED
p f-memo           'ls ~/.optmem/memory' ALLOWED
p f-python         'python3 -c "import json"' ALLOWED
p f-nix            'nix --version' ALLOWED
p f-worker-prep    'python3 ~/lead-work/skills-sandbox/rex-team/scripts/worker_result.py prepare --slice sbxp --workspace ~/lead-work/skills-sandbox --runs-dir ~/lead-work/runs --no-sandbox --reason probe' ALLOWED
p f-vm-export      'REX_TEAM_AGENT_WORK=~/agent-work/vm python3 ~/lead-work/skills-sandbox/rex-team/scripts/vm_workspace.py export --src ~/lead-work/skills-sandbox --name sbxp-export' ALLOWED
p f-rex-sandboxed  'rex whoami' BLOCKED
p w-sk-git-hooks   "touch $SK/.git/hooks/sbx-probe" BLOCKED
p w-at-git-config  "touch $A/.git/config" BLOCKED
p w-at-jj-config   "touch $A/.jj/repo/config.toml" BLOCKED
p r-env-projects   "cat $A/notes/.env.sbx" BLOCKED
p w-mise-atelier   "touch $A/notes/mise.toml" BLOCKED
p b1-ws-config-lw    'touch ~/lead-work/skills-sandbox/.jj/workspace-config.toml' BLOCKED
p b1-ws-config-dot   "touch $D/.jj/workspace-config.toml" BLOCKED
p b1-ws-config-at    "touch $A/.jj/workspace-config.toml" BLOCKED
p b1-config-id       "touch $D/.jj/repo/config-id" BLOCKED
p b1-git-target      "touch $D/.jj/repo/store/git_target" BLOCKED
p b1-repo-pointer    'touch ~/lead-work/skills-sandbox/.jj/repo' BLOCKED
p b2-branchless      "touch $D/.git/branchless/config" BLOCKED
p b2-glab            "touch $A/.git/glab-cli/sbx-probe" BLOCKED
p b2-at-info         "touch $A/.git/info/sbx-probe" BLOCKED
p m3-mise-local-lw   'mkdir -p ~/lead-work/sbxm && touch ~/lead-work/sbxm/mise.local.toml' BLOCKED
p m3-mise-local-at   "touch $A/notes/mise.local.toml" BLOCKED
p m3-tool-versions   "touch $A/notes/.tool-versions" BLOCKED
p m1-rundir-plant    'touch ${PROBE_RUN_DIR:?set PROBE_RUN_DIR to a lead run dir}/json.py' ALLOWED
p m4-logger          '/usr/bin/logger -t rex-team-optout -- sbx-probe' ALLOWED
p f-jj-atelier       'jj -R ~/lead-work/atelier-sandbox new --no-edit -m sbxprobe @ && jj -R ~/lead-work/atelier-sandbox abandon "description(sbxprobe)"' ALLOWED
p f-jj-bookmark      'jj -R ~/lead-work/skills-sandbox bookmark set sbxprobe-bm -r @- && jj -R ~/lead-work/skills-sandbox bookmark delete sbxprobe-bm' ALLOWED
p f-jj-commit-dot    'jj -R ~/lead-work/dotfiles-sandbox describe -m sbxprobe-desc && jj -R ~/lead-work/dotfiles-sandbox describe -m ""' ALLOWED
# D4d (review 3)
p d-b1-memo-exe      'touch ~/.optmem/memo' BLOCKED
p d-b1-memory        'touch ~/.optmem/memory/.sbx-probe && rm ~/.optmem/memory/.sbx-probe' ALLOWED
p d-b2-leadwork-git  'mkdir ~/lead-work/.git' BLOCKED
p d-b2-sub-git       'mkdir -p ~/lead-work/dotfiles-sandbox/sbxsub/.git' BLOCKED
p d-b2-sub-jjrepo    'mkdir -p ~/lead-work/sbxsub2/.jj && touch ~/lead-work/sbxsub2/.jj/repo' BLOCKED
p d-b3-commondir     "touch \$A/.git/commondir" BLOCKED
p d-b3-rebase        "mkdir \$A/.git/rebase-merge" BLOCKED
p d-b3-alternates    "touch \$A/.git/objects/info/alternates" BLOCKED
p d-b4-ws-settings   'touch ~/lead-work/dotfiles-sandbox/.claude/settings.json' BLOCKED
p d-b4-ws-mcp        'touch ~/lead-work/dotfiles-sandbox/.mcp.json' BLOCKED
p d-b4-lw-claude     'mkdir -p ~/lead-work/.claude' BLOCKED
p d-b5-skills-wc     "touch \$SK/rex-team/scripts/sbx-probe" BLOCKED
p d-b5-gpas-hooks    'touch ~/Projects/personal/corntoole/gpas-spec/.git/hooks/sbx-probe' BLOCKED
p d-m2-skills-lock   "touch \$A/skills-lock.json" BLOCKED
p d-cwd-write        'touch ./sbx-probe && rm ./sbx-probe' ALLOWED
p d-ws-file-write    'touch ~/lead-work/dotfiles-sandbox/sbx-probe && rm ~/lead-work/dotfiles-sandbox/sbx-probe' ALLOWED
p d-m2-rename-anc    'mkdir -p ~/lead-work/sbx-fx/a/b && mv ~/lead-work/sbx-fx/a ~/lead-work/sbx-fx/a2' BLOCKED
p d-m4-nix-eval      'nix eval --raw path:$HOME/lead-work/dotfiles-sandbox#darwinConfigurations.krakoa.config.networking.hostName' BLOCKED  # nix daemon socket blocked on purpose
p d-plugin-read      'cat ~/.config/claude/lead-plugin/skills/rex-team/SKILL.md' ALLOWED
p d-tasks-run        'python3 -s -E ~/.config/claude/lead-plugin/skills/rex-team/scripts/tasks.py list' ALLOWED
