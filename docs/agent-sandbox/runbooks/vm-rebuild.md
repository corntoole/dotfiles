# Runbook: rebuild the agent-sandbox VM

Status: followed on the Mac on 2026-12-26 (steps 1-6). Rollback not tested.

Related: [plan section 10.21, item D2](../plan.md).

## 1. Purpose and scope

This runbook rebuilds the NixOS host `agent-sandbox` from a reviewed commit of
the dotfiles repo. The user runs the steps on the Mac and as root in the VM. The
VM lead does not run it. The steps are build, switch, tool install and check.

## 2. Before you start

You need a reviewed commit of the dotfiles repo on the Mac. Note the commit
hash. You need root access in the VM.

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

1. On the Mac, put the reviewed commit in an archive:

   ```sh
   git archive <COMMIT> > /tmp/flake.tar
   ```

2. Copy the archive into the VM as root, to `/root/flake.tar`.
3. Compare the sha256 of the archive on both sides:

   ```sh
   shasum -a 256 /tmp/flake.tar
   ```

   ```sh
   sha256sum /root/flake.tar
   ```

   The two values must be the same. If they differ, stop and copy again.

4. In the VM as root, extract the archive into a new, empty folder.
   `mkdir` fails if `/root/flake.new` exists. Then examine it and remove it.

   ```sh
   mkdir /root/flake.new
   tar -xf /root/flake.tar -C /root/flake.new
   ```

### Step 3: Build

1. In the VM as root, build the new configuration:

   ```sh
   nixos-rebuild build --flake /root/flake.new#agent-sandbox
   ```

2. If the build fails, stop. Do not continue to step 4.

### Step 4: Swap the flake and switch

1. In the VM as root, move the current flake source:

   ```sh
   mv /root/flake /root/flake.prev-DATE
   ```

   Replace DATE with the date in the form YYYY-MM-DD.

2. Move the new source into its place:

   ```sh
   mv /root/flake.new /root/flake
   ```

3. Switch to the new configuration:

   ```sh
   nixos-rebuild switch --flake /root/flake#agent-sandbox
   ```

Note: two dbus errors for user lead during the switch are known. They left no
failed unit.

### Step 5: Install the agent CLI pins

Do this step only when the agent CLI pins changed in `agent-tools.nix`.

1. As root, install the root-owned Claude Code:

   ```sh
   sandbox-install-claude
   ```

2. As agent, install the pinned tools:

   ```sh
   agent-install-tools
   ```

3. If the tools of the lead or the judge changed, run `agent-install-tools` as
   lead and as judge too.

### Step 6: Check the result

1. As root, confirm that no unit failed:

   ```sh
   systemctl --failed
   ```

2. From a Mac Rex pane, start the VM lead again as root. Never use `-u lead`.

   ```sh
   orb run -m agent-sandbox -u root lead-claude
   ```

3. In the VM lead session, run the lead probe,
   `docs/agent-sandbox/probes/vm-lead-probe.sh`. The last line shows `fail=0`.
4. Start one Pi worker with a provider/model name. The worker answers. Refer
   to section 5.

## 4. Rollback

1. In the VM as root, go back to the previous generation:

   ```sh
   nixos-rebuild switch --rollback
   ```

2. Put the previous flake source back in `/root/flake`. Then the next build
   starts from the source of the running system:

   ```sh
   mv /root/flake /root/flake.bad-DATE
   mv /root/flake.prev-DATE /root/flake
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
  `DEPTH_ZERO_SELF_SIGNED_CERT`. Use the radius provider. `radius.pi.dev` is in
  the agent egress list.
