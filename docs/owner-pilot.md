# Owner pilot (T16) plan

Status: **approved by Brett 2026-12-11 (Gate B)**. Stage 1 (two isolated GNS3
VMs) passed all seven tests ([results](stress-test.md#t16-owner-pilot-stage-1-gns3-vms-2026-12-11)).
Nothing here has been run on a real machine yet.

Stages: 1) GNS3 VMs (done), 2) Brett's spare PCs on a separate switch,
3) this PC and Brett's other own machines. Each stage starts only after the one
before passes and Brett gives the details below.

Arbiter is a lab prototype and proof of concept, not a product. The pilot uses
only Brett's own machines, on an isolated network with no internet uplink.

## What Brett needs to decide or provide

1. **Machines.** Which of your own machines take part: one hub and two or three
   nodes is enough. For each: name, OS, and whether it is a daily-use machine.
   A spare or a VM is safer for the first run.
2. **Network.** An isolated switch or VLAN with no route to the internet or the
   home LAN. Arbiter itself never needs internet. Write down the hub's IP or
   name on that network; it goes in the TLS certificate.
3. **Python.** Each machine needs Python 3.12 and a project venv. Installing
   Python on a real machine is a system change, so you do it or approve it per
   machine. Packages go only into the venv (`websockets`, `pydantic`, `pyyaml`,
   `cryptography`).
4. **Policy.** What each node may do. The safe default for the first run:
   `status_probe` only, with `read_file` limited to one test folder you create.
   `run_readonly_diag` off until the first run passes. `lab_scan` stays off (not
   built). Every action still needs a human `yes` on the receiving machine.
5. **Window.** A date and time window for `scope.yaml`, and your name in
   `authorized_by`.
6. **Backups.** A restore point or backup of each machine before setup. For a
   VM, a snapshot.
7. **Who is at each keyboard.** Approval prompts need a person at the receiving
   machine.

## Steps (after approval)

On the hub machine (venv active, inside the repo folder):

```
arbiter hub-tls --name HUB-IP-OR-NAME
arbiter invite --hub-url wss://HUB-IP-OR-NAME:8765 --out invite.json
arbiter hub --host HUB-IP-OR-NAME
```

Carry `invite.json` to each node by USB stick (it holds only public data). On
each node:

```
arbiter join NODE-NAME --invite invite.json
```

Read the hub safety code aloud and compare it with the one the hub printed.
Carry `join-NODE-NAME.json` back to the hub and run:

```
arbiter approve-join join-NODE-NAME.json --role ROLE
```

Compare the node key safety code with the one the node printed. Restart the
hub, then on each node:

```
arbiter check-connection NODE-NAME --url wss://HUB-IP-OR-NAME:8765
```

## Tests in the pilot

| # | Test | Pass when |
|---|------|-----------|
| 1 | Enrollment | Safety codes match, check-connection says OK on every node |
| 2 | Chat both ways | Every message arrives once; hub log chain verifies |
| 3 | `status_probe` with approval | Prompt shows on the receiving machine; `no` refuses, `yes` runs |
| 4 | Out-of-scope request | Denied without a prompt and written to the audit log |
| 5 | Kill switch | `arbiter kill` freezes the hub; nothing moves until `unkill` |
| 6 | Wrong pin | A node with a different `hub-tls.crt` refuses to connect |
| 7 | Revoke | `remove-node` plus hub restart locks the node out |

Results and the original logs go in `docs/stress-test.md`, like the GNS3 runs.

## Rollback

Stop the hub and nodes, delete the venv and the repo folder's `data/` on each
machine. Arbiter installs no services, scheduled tasks or firewall rules, so
nothing else remains. Restore from the backup if anything looks wrong.

## What Claude will not do

- Touch a real machine before Brett approves this plan.
- Install system-wide software, change firewall or OS settings, or connect the
  pilot network to the internet.
- Copy any private key between machines. Each key is made on its own machine.
- Invite friends (T17 security review first, and only when Brett says so).
