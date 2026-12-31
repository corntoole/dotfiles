# Runbook: rebuild the agent-sandbox VM

Status: not followed yet. The user did the steps by hand on 2026-12-26.
Rollback not tested.

Related: [plan section 10.21, item D2](../plan.md).

## 1. Purpose and scope

This runbook rebuilds the NixOS host `agent-sandbox` from a reviewed commit of
the dotfiles repo. The user runs all steps from a terminal on the Mac. Each VM
step uses `orb run` as root or as agent. The VM lead does not run this runbook.

## 2. Before you start

You need a reviewed commit of the dotfiles repo on the Mac. Note the commit
hash. In the commands below, replace COMMIT with this hash. Replace DATE with
the date in the form YYYY-MM-DD.

## 3. Procedure

### Step 1: Stop the VM lead and the worker sessions

Stop only your own sessions. Do not stop sessions of other users.

1. List your Rex sessions:

   ```sh
   rex ls
   ```

2. For each of your sessions, run:

   ```sh
   rex kill ID
   ```

3. A new root start of `lead-claude` also ends all old lead processes. Step 6
   starts the lead again after the switch.

### Step 2: Stage the flake source in the VM

WARNING: Never build from `/work`. Agents can write all of `/work`.

1. In the dotfiles repo on the Mac, put the reviewed commit in an archive:

   ```sh
   git archive -o /tmp/flake.tar COMMIT
   ```

2. Copy the archive into the VM as root:

   ```sh
   orb run -m agent-sandbox -u root bash -lc 'cat > /root/flake.tar' < /tmp/flake.tar
   ```

3. Compare the sha256 of the archive on the Mac and in the VM:

   ```sh
   shasum -a 256 /tmp/flake.tar
   orb run -m agent-sandbox -u root bash -lc 'sha256sum /root/flake.tar'
   ```

   The two values must be the same. If they differ, stop and copy again.

4. Extract the archive into a new, empty folder. `mkdir` fails if
   `/root/flake.new` exists. If it fails, examine that folder and remove it.

   ```sh
   orb run -m agent-sandbox -u root bash -lc 'mkdir /root/flake.new && tar -xf /root/flake.tar -C /root/flake.new'
   ```

### Step 3: Build

1. Build the new configuration:

   ```sh
   orb run -m agent-sandbox -u root bash -lc 'nixos-rebuild build --flake /root/flake.new#agent-sandbox'
   ```

2. If the build fails, stop. Do not continue to step 4.

### Step 4: Swap the flake and switch

1. Move the current flake source to `/root/flake.prev-DATE`:

   ```sh
   orb run -m agent-sandbox -u root bash -lc 'mv /root/flake /root/flake.prev-DATE'
   ```

2. Move the new source into its place:

   ```sh
   orb run -m agent-sandbox -u root bash -lc 'mv /root/flake.new /root/flake'
   ```

3. Switch to the new configuration:

   ```sh
   orb run -m agent-sandbox -u root bash -lc 'nixos-rebuild switch --flake /root/flake#agent-sandbox'
   ```

Note: two dbus errors for user lead during the switch are known. They left no
failed unit.

### Step 5: Install the agent CLI pins

Do this step only when the pins in `agent-tools.nix` changed.

1. Install the root-owned Claude Code in `/opt/claude-code`. The lead and the
   judges use only this Claude Code.

   ```sh
   orb run -m agent-sandbox -u root bash -lc 'sandbox-install-claude'
   ```

2. Install the pinned tools (Claude Code and pi) for agent:

   ```sh
   orb run -m agent-sandbox -u agent bash -lc 'agent-install-tools'
   ```

### Step 6: Check the result

Before the checks, check the [provider mode](provider-switch.md).
If personal providers are on and there is no Radius key, follow [model-broker.md](model-broker.md).

1. Make sure that no unit failed. The output shows 0 units.

   ```sh
   orb run -m agent-sandbox -u root bash -lc 'systemctl --failed'
   ```

2. From a Mac Rex pane, start the VM lead again as root. Never use `-u lead`.

   ```sh
   orb run -m agent-sandbox -u root lead-claude
   ```

3. In the VM lead session, run the lead probe,
   `docs/agent-sandbox/probes/vm-lead-probe.sh`. The last line shows `fail=0`.
4. If personal providers are on, start one Pi worker with a provider/model
   name. The worker answers. Refer to section 5.

## 4. Rollback

WARNING: A rollback to a generation without the switch turns the personal
providers on again.

1. Go back to the previous generation:

   ```sh
   orb run -m agent-sandbox -u root bash -lc 'nixos-rebuild switch --rollback'
   ```

2. Put the previous flake source back in `/root/flake`. Then the next build
   starts from the source of the running system:

   ```sh
   orb run -m agent-sandbox -u root bash -lc 'mv /root/flake /root/flake.bad-DATE && mv /root/flake.prev-DATE /root/flake'
   ```

3. If you did step 5, do step 5 again. The rollback does not change
   `/opt/claude-code` or the agent tools. The old generation installs the old
   pins.
4. Do step 6 again.

## 5. Known problems

- pi 1.12.0: a model name without a provider is refused when two providers
  have it, and the pane closes. An example is `anthropic/claude-haiku-5.5`.
  Use provider/model, for example `radius/deepseek-v4.1-flash`.
- The agent cannot log in to Anthropic with OAuth. `platform.claude.com` is not
  in the agent egress list (C5). Squid refuses it and Node shows
  `DEPTH_ZERO_SELF_SIGNED_CERT`. Use the radius provider. It goes through the
  model broker (`model-broker.md`); `agent` cannot log in to Radius itself.
