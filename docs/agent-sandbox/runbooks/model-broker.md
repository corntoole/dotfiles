# Runbook: the Radius key of the model broker

Status: followed on 2026-12-30 (first key, one model answer).

The broker (`nix_modules/hosts/agent-sandbox/model-broker.nix`) holds one Radius
API key. The workers (user `agent`) use it through `http://127.0.0.1:940` and
cannot read it. The user does these steps.

## Make and set the key

1. In the Radius dashboard (<https://radius.earendil.com/o/-/api-keys>), make a
   key for this VM only:
   - Scope: only **Inference**.
   - End date: 90 days or less.
   - Radius has no spend limit for one key. Budgets are for a person or a
     service account, and they do not limit membership credit.
2. Put the key in the VM. The command asks for it and does not show it:

   ```sh
   orb run -m agent-sandbox -u root model-broker-set-key
   ```

   The last line is "The key is set and the broker runs."
3. Send one request from a worker:

   ```sh
   orb run -m agent-sandbox -u agent bash -lc 'pi --model radius/deepseek-v4.1-flash --thinking low -p "Say ok"'
   ```

   The log (see "Problems") then has a line with `path=/v1/messages status=200`.
   Without this line, Pi did not use the broker: see "Problems".

4. Only the first time: remove the old Radius login of `agent`. Start `pi` as
   `agent`, type `/logout`, and select Radius:

   ```sh
   orb run -m agent-sandbox -u agent bash -lc pi
   ```

   Then end the old login in the Radius dashboard too. The local logout does
   not revoke it, and each earlier worker could have copied it.

## Change or revoke the key

Do the same steps with a new key. Then revoke the old key in the dashboard.
The deletion of the file in the VM does not revoke the key.

## Problems

- The worker gets "the broker login was refused": the key is revoked or has
  ended. Set a new key.
- Log (no keys, no bodies):

  ```sh
  orb run -m agent-sandbox -u root journalctl -u model-broker -n 50
  ```

- Pi does not use the broker: `/home/agent/.pi/agent/models.json` was there
  before, and the VM keeps such a file. Add the `providers.radius` entry from
  `model-broker.nix` by hand.
- `agent` still has a Radius login: remove it (step 4).
  The broker ignores it, but Pi can fail when it cannot refresh the login.
- The service is not started before a key exists (`ConditionPathExists`).
- Pi does not refresh its Radius model list without a login. It uses the
  built-in list of its version.
