# Arbiter

**Prototype. Proof of concept. Not a product. Not reviewed for security.**

Arbiter is a small local hub that moves short signed JSON messages between people,
computers and AI agents. Plain code does the chores (routing, logging, checks).
Agents sleep until a message that needs them arrives.

Status: Phase 0 (scaffold) and Phase 1 (hub + client on localhost) built.
See [TASKS.md](TASKS.md) and [docs/roadmap.md](docs/roadmap.md).

## Quick start (Windows, PowerShell)

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
pytest
```

Make keys for a hub and two nodes (stored in `data/keys.json`, git-ignored):

```powershell
arbiter keygen node-a --role defender
arbiter keygen node-b --role attacker
arbiter keygen agent-1 --role agent
```

Start the hub (localhost only by default):

```powershell
arbiter hub
```

In two more terminals:

```powershell
arbiter chat node-a --to node-b
arbiter chat node-b --to node-a
```

Wake-on-message stub agent (a third terminal):

```powershell
arbiter agent agent-1
```

In a chat window, `/to agent-1` then `/ai hello` wakes the agent. Plain lines do not.

## Commands

| Command | What it does |
|---|---|
| `arbiter keygen NODE --role ROLE` | make a node key |
| `arbiter hub` | run the hub |
| `arbiter chat NODE --to PEER` | interactive chat |
| `arbiter send NODE --to PEER "text"` | send one message and exit |
| `arbiter agent NODE` | run the stub agent (wakes only on `requires_ai`) |
| `arbiter verify-log data/hub.log.jsonl` | check the log hash chain |
| `arbiter policy-check ROLE ACTION --target X` | ask the policy engine |
| `arbiter kill` / `arbiter unkill` | freeze or unfreeze the hub |

Chat commands: `/to NODE`, `/ai TEXT` (wakes an agent), `/hs TEXT` (handshake), `/status`,
`/do ACTION JSON` (action request), `/quit`.

### Policy-checked status probe

Start the receiving chat with `arbiter chat node-b --to node-a --respond-status`.
From `node-a`'s chat, send `/status` to `node-b`. The reply is `ready` when the
receiver's local scope authorizes the sender's registered role for `status_probe`
during the current time window. The example scope denies every request.

To allow a probe, set the authorizer and time window in the receiver's local
`config/scope.yaml` and add `status_probe` to the sender's role. The action uses
`risk: none` in `config/actions.example.yaml`. To try local approval, copy the
example to `config/actions.yaml` on the receiver and set `status_probe` to
`risk: low`. For a request allowed by policy, type `yes` in the receiving
chat's approval prompt to run the probe or `no` to decline. Policy denials and
operator declines appear in the audit log path printed on startup.
Run `arbiter verify-log PATH` to check that log's hash chain.

### Policy-checked actions

Start the receiving chat with `--respond-actions`. It answers `read_file` and
`run_readonly_diag` requests only when its own `config/scope.yaml` allows the
sender's role, and it asks its local operator first (both actions are
`risk: low`). `read_file` also needs the folder listed under `read_roots`.
From the sending chat:

```text
/do read_file {"path": "C:/lab/shared/notes.txt"}
/do run_readonly_diag {"name": "ipconfig"}
```

The node's own data folder and config files are never readable. Every outcome
is written to the action audit log printed on startup. Details:
[docs/safety.md](docs/safety.md#on-the-receiving-node-client-action-gate).

## Rules

- Lab use only, on networks you own or are authorized to test.
- No internet uplink in the GNS3 lab.
- Snapshot VMs before every test run.
- Read [docs/safety.md](docs/safety.md) and [SECURITY.md](SECURITY.md).
