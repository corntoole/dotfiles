# Runbook: switch personal model providers

Status: followed on 2026-12-30 (off, VM restart, on). The probe passed in both
modes as lead, judge and agent on 2026-12-31. Rollback not tested.

## Before employer work

1. Run this from the Mac as the VM root user:

   ```sh
   orb run -m agent-sandbox -u root sandbox-providers off
   ```

   The restart drops Claude connections for lead and judge for a few seconds.

2. Check the mode:

   ```sh
   orb run -m agent-sandbox -u root sandbox-providers status
   ```

   The command must print `Personal providers: off` and exit 0.
   Do not start employer work if the check fails.

## Back to personal work

1. End employer work before turning the providers back on.
2. Run:

   ```sh
   orb run -m agent-sandbox -u root sandbox-providers on
   ```

3. Run `status` again.
   The command must print `Personal providers: on` and exit 0.
   If no broker key is set, follow [the Radius key runbook](model-broker.md).

The mode survives a VM restart and a rebuild.

WARNING: A rollback to a generation without the switch turns the personal providers on again.
