# Arbiter

**Prototype. Proof of concept. Not a product. Not reviewed for security.**

Arbiter is a small local hub that moves short signed JSON messages between people,
computers and AI agents. Plain code does the chores (routing, logging, checks).
Agents sleep until a message that needs them arrives.

Status: Phase 0 (scaffold) and Phase 1 (hub + client on localhost) built.
See [TASKS.md](TASKS.md) and [docs/roadmap.md](docs/roadmap.md).

## Jarvis reference route review

See [local reference routing review](docs/reference-routing.md) for the non-executable review adapter.

## Quick start (Windows, PowerShell)

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
pytest
```

Create the hub signing identity and TLS certificate, then generate each node's
private key locally. The commands below use one machine for a lab. For separate
machines, follow [Add a new machine](#add-a-new-machine).

```powershell
arbiter hub-key
arbiter hub-tls --name 127.0.0.1
arbiter keygen node-a
arbiter keygen node-b
arbiter keygen agent-1
```

On the hub, run the `add-node` command printed by each `keygen`. Replace `ROLE`
with `defender` for node-a, `attacker` for node-b, and `agent` for agent-1.
Each command enrolls that node's public key in `data/keys.json`. Restart a
running hub after changing enrollment.

Copy the hub's `data/hub.pub` and `data/hub-tls.crt` to each node's data folder
over a trusted channel. Verify the certificate copy's SHA-256 fingerprint
against the value printed by `hub-tls` or by the hub at startup. Nodes use the
public key to verify hub frames and the certificate to authenticate the hub
over TLS. On one machine with one data folder, both files are already in place.
Keep each node's `data/node-keys/NODE.key` on its node and keep
`data/hub-identity.key` and `data/hub-tls.key` on the hub. All these files are
under the git-ignored `data/` directory. A hub upgrading from shared secrets
must move its old `keys.json` aside and re-enroll every node.

If OpenSSL is available, print the fingerprint of the node's copy with
`openssl x509 -in data/hub-tls.crt -noout -fingerprint -sha256`.

Start the hub. The default endpoint is `wss://127.0.0.1:8765`.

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

For separate lab machines, pass `--name` to `hub-tls` once for every DNS name
or IP address that nodes will use, such as `--name 127.0.0.1 --name hub.lab`.
Run `arbiter hub --host LAB_IP`, using the hub's lab interface IP, and set
`--url wss://hub.lab:8765` on each node. The URL host must match a name in the
certificate. Set `ARBITER_HUB_CERT` to the pinned certificate path if it differs
from `data/hub-tls.crt`. To replace the certificate, rerun `hub-tls` with the
required names and `--force`, restart the hub, and distribute the new pin.

For a plaintext loopback comparison, run `arbiter hub --no-tls` and pass
`--url ws://127.0.0.1:8765` to each node.

## Add a new machine

Use a DNS name or IP address the new machine can reach. This example uses
`hub.lab` and adds `node-c` with the `defender` role.

1. On the hub, create its TLS certificate and signing identity once. If the hub
   already has both, use an address covered by its certificate.

   ```powershell
   arbiter hub-tls --name hub.lab
   arbiter hub-key
   ```

2. On the hub, create an invite. Carry `data/invite.json` to the node by USB or
   copy and paste. Keep the safety code printed by the hub for comparison on
   the node. If the output file already exists, use a fresh `--out FILE`.

   ```powershell
   arbiter invite --hub-url wss://hub.lab:8765
   ```

3. On the node, run `join`. Check the displayed URL and compare its hub safety
   code with the one printed on the hub. Type `yes` if they match. Carry
   `data/join-node-c.json` back to the hub. Keep the node key safety code for
   the next step. The node creates and keeps its private key locally.

   ```powershell
   arbiter join node-c --invite data/invite.json
   ```

4. On the hub, approve the join request. Check the node ID and role and compare
   the displayed code with the one printed on the node. Type `yes` if they
   match. Restart the hub so it reads the new enrollment. Bind the hub to the
   lab interface IP with `arbiter hub --host LAB_IP`.

   ```powershell
   arbiter approve-join data/join-node-c.json --role defender
   ```

5. On the node, check the connection. An `OK` result includes the hub certificate
   fingerprint. Use the same URL for `chat` or `send`. If you omit `--url`, the
   connection check uses `wss://127.0.0.1:8765`.

   ```powershell
   arbiter check-connection node-c --url wss://hub.lab:8765
   ```

Compare the codes directly with the other machine's output or over a trusted
channel. The `--yes` option on `join` and `approve-join` skips the confirmation
prompt and is for automated tests only. If you use a custom data folder, pass
`--data FOLDER` before the subcommand on that machine.

## Commands

| Command | What it does |
|---|---|
| `arbiter keygen NODE [--force]` | create a node private key and print its public key and enrollment command |
| `arbiter add-node NODE --role ROLE --public HEX [--replace]` | enroll a node public key on the hub |
| `arbiter remove-node NODE` | remove a node enrollment from the hub |
| `arbiter hub-key` | create the hub identity if needed and print its public key |
| `arbiter hub-tls --name NAME [--name NAME ...] [--force]` | create the TLS key and certificate and print the fingerprint |
| `arbiter invite --hub-url URL [--out FILE]` | write a public hub invite and print its safety code |
| `arbiter join NODE --invite FILE [--replace-hub] [--force]` | pin the hub and create a node key and join request |
| `arbiter approve-join FILE --role ROLE [--replace]` | enroll the node public key after checking its safety code |
| `arbiter check-connection NODE [--url URL]` | check TLS and registration with the locally pinned hub |
| `arbiter hub [--host HOST] [--port PORT] [--no-tls]` | run the TLS hub, with a plain WebSocket option on loopback only |
| `arbiter chat NODE --to PEER` | interactive chat |
| `arbiter send NODE --to PEER "text"` | send one message and exit |
| `arbiter agent NODE` | run the stub agent (wakes only on `requires_ai`) |
| `arbiter verify-log data/hub.log.jsonl` | check the log hash chain |
| `arbiter policy-check ROLE ACTION --target X` | ask the policy engine |
| `arbiter kill` / `arbiter unkill` | freeze or unfreeze the hub |
| `arbiter ui [--port 0] [--no-browser]` | open the loopback-only (`127.0.0.1`) control plane on a random dynamic port |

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
chat's approval prompt to run the probe or `no` to decline. Every request,
allowed or denied, appears in the audit log path printed on startup, with the
operator's answer in its `approval` field (`yes`, `no`, `not asked`, or
`error` if the prompt itself failed, which denies the request).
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

## Windows Installer, Updater & Standalone UI

Updating an existing install requires the independently trusted digest in `ARBITER_EXPECTED_SHA256`; the initial unsigned development install explicitly warns and requires consent. A digest calculated from the downloaded file alone is not verification. Close the app and retain a separate backup of its keys, policy and data. Failed replacements attempt to restore the previous installation; an interrupted or failed recovery keeps the backup for manual review. No production signing key is provisioned.

For first-time Windows users who want an out-of-the-box setup without manual CLI steps:

- **One-click installer & updater (`Install-Arbiter.cmd`):** Downloads the GitHub archive, checks it against an independently supplied SHA-256 when provided (required for existing updates), extracts to `%LOCALAPPDATA%\Arbiter\app`, sets up `.venv`, creates Start Menu and Desktop shortcuts, and launches `START HERE Arbiter.bat`.
  - Update in place: `Install-Arbiter.cmd --update` (preserves `data/`, `.venv/`, and local `config/scope.yaml`, `config/actions.yaml`, `config/airlock.yaml`).
  - Verify installation: `Install-Arbiter.cmd --check-install`
  - Install without auto-launch: `Install-Arbiter.cmd --no-launch`
- **Standalone Local Control Plane (`arbiter ui` / `START HERE Arbiter.bat`):**
  - Loopback-only (`127.0.0.1`) console bound to a random OS-assigned ephemeral port (`--port 0` by default) so no static port is exposed, protected by a random per-session `X-Arbiter-Token` header and strict CSP.
  - Launches cleanly via `pythonw.exe` in a standalone Edge/Chrome `--app` desktop window with no terminal window popping up.
  - One-click **Initialize Local Hub** (creates Ed25519 hub key, TLS 1.3 cert, and scans local hardware), one-click **Freeze Hub (KILL)** / **Unfreeze**, live **Pending Approvals**, **Enrolled Nodes**, verified **Hash-Chained Audit Log**, **LAN Arbiters & Primary Election**, **Active Tasks & AI Token Budgets**, and a copy-paste **Connect Your AI** JSON snippet for Antigravity, Claude Code, ChatGPT, and Jarvis.

## Opensky Adapter, LAN Clustering, Token Handover & Model Routing

- **Policy-gated Opensky adapter (`src/arbiter/client/opensky.py`, `opensky_action`):** Enforces an explicit app allowlist (default: Wondershare Filmora, GNS3), hard-blocks sensitive system/credential windows and dangerous OS hotkeys, defaults to `dry_run: true`, enforces a minimum step pacing delay (`>= 250 ms`), and checks Arbiter's `KILL` file before every live step. Configured as `risk: high` in `config/actions.example.yaml`.
- **LAN Cluster Election & Failover (`src/arbiter/cluster.py`):** Scans real CPU cores, physical RAM, NVIDIA GPU VRAM (`nvidia-smi` when present), and free disk space to score each machine and recommend the strongest Primary. Enforces a single **Green Light** (at most one Primary at a time, promoted by human approval). If the Primary misses heartbeats, the next-strongest healthy Standby promotes automatically and queues a read-only `status_probe` recovery check.
- **Signed UDP LAN Discovery Beacon (`src/arbiter/discovery.py`):** Opt-in Ed25519-signed UDP presence beacon (port `8766`) with strict signature, size, and `<= 30s` freshness verification. Unenrolled peers are flagged `enrolled: false` so they cannot hijack Primary election.
- **Load Shedding & 10% Token-Budget Handover (`src/arbiter/handover.py`):** Sheds new tasks away from overloaded agents. When an agent hits `<= 10%` remaining tokens, Arbiter saves its structured checkpoint, marks it `cooling_down` until `reset_at`, and automatically hands the task to the healthiest replacement agent.
- **Evidence-Based AI Model Router (`src/arbiter/router.py`):** Tracks declared strengths/weaknesses and real observed outcomes (success rate, token usage, duration) per category (`coding`, `video_edit`, `cyber_audit`, `ui_automation`, `research`, `writing`). On failure (`escalate_failed_task`), Arbiter records the miss and reroutes to the next-best model.

Note: Automated tests cover all of the modules above (`tests/test_opensky.py`, `tests/test_ui.py`, `tests/test_cluster.py`, `tests/test_discovery.py`, `tests/test_handover.py`, `tests/test_router.py`). Live multi-PC UDP switch broadcast and live desktop Opensky execution remain pending physical hardware testing.

## Rules

- Lab use only, on networks you own or are authorized to test.
- No internet uplink in the GNS3 lab.
- Snapshot VMs before every test run.
- Read [docs/safety.md](docs/safety.md) and [SECURITY.md](SECURITY.md).
