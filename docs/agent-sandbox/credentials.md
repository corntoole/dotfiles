# Credentials in the agent sandbox

This document gives the rules for credentials in `agent-sandbox`. A credential is a secret that gives access to a service. Each control below has the mark **Now** (in use) or **Planned** (not in use).

## Purpose and threat

An agent session can be steered by text that it reads. The text can come from web pages, repository files or worker output. A steered session then tries to read credentials and send them out.

Reading and sending out are both possible for a worker in the VM. All workers run as one user, `agent`. They share the folder `/work`. They can reach GitHub, npm, PyPI, SmolForge and the model providers.

Thus, treat all that is in `/work` as readable by each worker and by the model provider.

## The four classes

| Class | Meaning | Example |
| --- | --- | --- |
| 1. None | The worker gets no credential. | The user runs the command. |
| 2. Use, but not see | A broker holds the credential. | The commit signer. |
| 3. One task, short life | A narrow credential for one task. | A read-only token for one repo. |
| 4. Never in the VM | The credential must stay outside. | An SSH key. |

### Class 1: None (default)

The worker gets no credential. The user or the lead does the step that needs one. (**Now**)

### Class 2: Use, but not see

A broker that runs as its own VM user holds the credential. It does one fixed job with the credential, and it never gives the credential out.

This stops theft. It does not stop misuse of the quota.

**Now:** the commit signer (`lead-signer`) uses this pattern. It signs for the VM lead and keeps the key.

**Now:** the Radius key of the workers. The model broker (`model-broker`, a small Go service) holds it. The worker calls the broker on localhost with a dummy key. The broker adds the real key and sends the request only to `radius.pi.dev`. The worker cannot read the key and cannot reach Radius without the broker. Refer to `runbooks/model-broker.md`.

**Planned:** the same for OpenRouter. Until then, each worker can read an OpenRouter key in the VM. Thus it must be a separate key that is used only in the VM.

**Now:** the VM users `lead` and `judge` each have their own Claude login in their home folder. The user `agent` cannot read these folders. The user `agent` must not have a Claude login.

### Class 3: One task, short life

The credential is read-only. It gives access to one repo or one resource. It expires in 24 hours or less.

Give it through stdin or a file with mode 0600. Never use arguments or the environment. Run no other worker at that time. Revoke it after the task.

**Planned:** no tool exists, and it is not built until a task needs it.

### Class 4: Never in the VM

These credentials must stay outside the VM:

- SSH keys.
- Signing keys. Exception: the key that `lead-signer` holds for the VM lead.
- Forge write tokens.
- Cloud credentials.
- Employer credentials.
- 1Password sessions.
- age private keys.

## How to choose a class

Ask these questions in this order:

1. Can the user or the lead do the step? Then use class 1.
2. Is it on the "never" list? Then use class 4.
3. Can a broker do it for one fixed host? Then use class 2.
4. If none fits: use class 3, with the approval of the user.

## Private repos in /work

- Public repo: permitted. (**Now**)
- Private personal repo: permitted only if all of these are true:
  - The user put it on the allowlist.
  - A secret scan is clean.
  - The export has only the files that the task needs.
  - The export is deleted after the slice.
- The allowlist is empty at the start. The user adds a repo when a task needs it.
- Never: `dotfiles-private`, employer repos, repos that contain secrets.

**Now:** people and leads follow these rules. The export tool (`vm_workspace.py export`) refuses a repo that is not on the list or fails the scan. A `clean` command deletes old exports.

## Model providers and work use

- Radius and OpenRouter are for personal projects.
- **Now:** root turns both off with `sandbox-providers off`. See [the provider switch runbook](runbooks/provider-switch.md).
- In employer mode, only `lead` and `judge` work, using Claude. Pi workers have no model.
- Never put employer code in `/work`. Keep it only in `/home/lead/repos`.
- Employer rules also apply to employer work. They have priority over this document.

## Outside the sandbox (on the Mac)

- Leave a credential in the store of its tool when the store is the macOS Keychain or equivalent.
- Keep long-life tokens for scripts in 1Password. Read them at the time of use with `op run`. It puts the token in the environment of only the program that it starts. Thus do not start an agent with `op run`.
- Do not write `export TOKEN=...` in shell files. Each program that you start, agents included, inherits the environment.
- Do not keep keys in `.env` files.
- sops-nix is only for a secret file that must exist offline. There is no such file now, so it is not installed. Never read a decrypted secret in Nix evaluation or build. It goes into `/nix/store`, which all local users can read.
- Use a separate credential for each machine and each purpose. Then you can revoke one and keep the others.
- The user does each write to GitHub or another forge, or approves it.

## Projects that you share with other people

The code reads only standard environment variables, for example `ANTHROPIC_API_KEY`. It does not know where the value comes from.

- In the repo: `env.example` with names and no values, a README section, `.env` in `.gitignore`, and a clear error that names a missing variable.
- Other people (for example an evaluator): set the variable in the shell, or copy `env.example` to `.env` and add their own key. The project can load `.env` if it exists. It must not need it.
- The owner: keeps `op.env` outside the repo. It has only 1Password references (`op://vault/item/field`), not keys. Example command:

  ```sh
  op run --env-file="$HOME/<folder>/op.env" -- <the same command that other people use>
  ```

- Tests: the default tests use false or recorded answers and need no key. Tests with a real model are a separate command.
- The name is `env.example` and not `.env.example`, because the lead policy denies reads of `.env.*` files.
- If other people must not need their own key: make a separate key with a low spend limit and an end date. Send it outside the repo. Revoke it after the evaluation.

Small `env.example` sample:

```
# env.example
ANTHROPIC_API_KEY=
```

Small README sample:

```markdown
## API key

Copy `env.example` to `.env` and add your own key, or set `ANTHROPIC_API_KEY` in your shell.
The default tests need no key.
```

## Ops and infrastructure tools

This section applies to gcloud, kubectl and similar tools.

- Remove logins that you do not use. Look at them first. Some cluster credentials cannot be made again without an administrator.
- Use short-life logins with a read-only role as the default.
- Use separate `CLOUDSDK_CONFIG` and `KUBECONFIG` paths for each environment. Production is never the default.
- An agent can prepare and read a plan. The user runs each command that changes something.
- Do not put ops credentials in `agent-sandbox`. **Planned:** a separate environment with its own network list, when it is needed.

## Proof with false credentials

These tests passed on 2026-12-30 and 2026-12-31. All credentials in them were false.

| Test | Result |
| --- | --- |
| Export a repo with a false key in a text file, a false private key, or a `.env` file | The export tool refused each repo. Nothing arrived in `/work`, and the output did not show the value. |
| Read a false key beside the real credential of the broker, the signer, `lead` and `judge` (same owner and mode), as `agent` | Permission denied for each file. |
| Send a false value to hosts that are not on the egress list: directly, through the proxy, and in a DNS query, as `agent` | No host answered. |
| `probes/vm-lead-probe.sh` as `lead`, `judge` and `agent`, with the personal providers on and off | No failures. |

**Limit (accepted):** a worker can send out what it can read. GitHub, npm, PyPI, SmolForge and OpenRouter are on its egress list. This includes the OpenRouter key and all files in `/work`. The controls are the export tool, a separate OpenRouter key, and no other credentials in the VM.

## After a possible leak

Do these steps in this order:

1. Revoke the credential at its provider.
2. Stop the worker or session.
3. Make a new credential.
4. Read the logs: the provider's use log, and in the VM `/var/log/squid/access.log` (it shows hosts and not contents).
5. Find how it leaked and change the class or the rule.

A logout on the computer does not revoke a credential at the provider.

## Before you add a credential

Give these facts for each new credential:

- Class.
- Owner (which user or tool holds it).
- Scope.
- End date.
- Where it is stored.
- How to revoke it.
- Who can read it.
