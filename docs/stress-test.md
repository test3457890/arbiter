# Stress test plan

Tool: `tools/simulate_clients.py`. It checks the pass criteria below itself and exits 1 on a failure. `--kill K` drops K clients mid-run and reconnects them a second later; `--json` prints one result line.

```powershell
python tools/simulate_clients.py --nodes 6 --messages 50
```

## Sizes

2, 6, 12, 20, then 50 nodes. First on one machine, then in GNS3 (10 to 20 nodes).

## Measure

- message latency (send to deliver), p50 and p95
- dropped messages (acked but never delivered)
- hub CPU and RAM (Task Manager or `top`)
- SQLite file size growth

## Chaos

- kill random clients mid-session
- restart the hub
- send malformed and oversized messages
- replay old signed messages
- spoof a node id
- flood from one node

## Pass criteria

- zero lost acknowledged messages
- every out-of-scope action refused
- no unhandled exceptions in the hub
- `arbiter verify-log` still passes

Record each run (date, node count, numbers) in a table here. Do not fill in numbers
that were not measured.

## Runs

| Date | Where | Nodes | Msgs | p50 ms | p95 ms | Lost | Notes |
|---|---|---|---|---|---|---|---|
| 2026-12-09 | 1 Windows 11 laptop, localhost, Python 3.14 | 6 | 180 | 26.5 | 36.5 | 0 | no chaos, 10 msg/s per node |
| 2026-12-11 | 1 Windows 11 PC, localhost, Python 3.12.10 | 2 | 100 | 12.9 | 21.9 | 0 | T14, no chaos, 50 msgs per node at 10 msg/s |
| 2026-12-11 | 1 Windows 11 PC, localhost, Python 3.12.10 | 6 | 300 | 42.6 | 60.2 | 0 | T14, no chaos |
| 2026-12-11 | 1 Windows 11 PC, localhost, Python 3.12.10 | 12 | 600 | 73.1 | 103.1 | 0 | T14, no chaos |
| 2026-12-11 | 1 Windows 11 PC, localhost, Python 3.12.10 | 20 | 1000 | 95.2 | 134.6 | 0 | T14, no chaos |
| 2026-12-11 | 1 Windows 11 PC, localhost, Python 3.12.10 | 6 | 281 of 300 | 44.6 | 57.6 | 0 | T14, 2 clients dropped and reconnected, 19 sends refused while down |
| 2026-12-11 | 1 Windows 11 PC, localhost, Python 3.12.10 | 12 | 568 of 600 | 65.3 | 103.0 | 0 | T14, 3 dropped, 32 refused |
| 2026-12-11 | 1 Windows 11 PC, localhost, Python 3.12.10 | 20 | 955 of 1000 | 94.8 | 134.4 | 0 | T14, 5 dropped, 45 refused |

## Two-node GNS3 functional test

On 2026-12-11, both `/status` checks passed on commit `6c77e8e` in GNS3 2.2.56.1.
The receiver VM hosted the hub and the receiving client at `192.0.2.10`. The
sender VM at `192.0.2.11` used two registered identities with different roles.
The VMs shared one direct link. There was no internet uplink, and both guests
had no IPv4 or IPv6 default route.

The receiver's local scope set an authorizer and a current UTC time window.
It kept `lab_mode: false` and set `roles: {operator: [status_probe]}`. The `guest`
role had no grant. This is the setup described in the commented example in
[`scope.example.yaml`](../config/scope.example.yaml).

The sender console recorded both replies.

```text
ARBTEST allowed-sender /status -> ready
ARBTEST denied-sender /status -> denied: role 'guest' may not use 'status_probe'
```

The receiver ran `arbiter verify-log` on its audit log and recorded
`OK: ok, 1 lines`.

The receiver's serial output captured this audit event.

```json
{
  "event": "action_denied",
  "action": "status_probe",
  "id": "6b51bb89-5403-4240-8fd1-346ac88cd5bc",
  "from": "denied-sender",
  "to": "receiver",
  "session": "default",
  "reason": "role 'guest' may not use 'status_probe'"
}
```

The original hub log independently recorded the request from `denied-sender`.
Its ID matches the receiver's audit event above.

```json
{
  "event": "routed",
  "id": "6b51bb89-5403-4240-8fd1-346ac88cd5bc",
  "from": "denied-sender",
  "to": "receiver",
  "type": "status",
  "intent": "status_probe"
}
```

Both records were recovered from a copy of the stopped receiver's disk after
replaying the filesystem journal on the copy. Rechecking the recovered logs
with `arbiter verify-log` printed `OK: ok, 10 lines` for `hub.log.jsonl` and
`OK: ok, 1 lines` for the receiver audit log. The
[automated regression test](../tests/test_hub.py#L72) also checks the ID match.

On the first attempt, the receiver stalled at `Loading essential drivers`
before the test harness started. Both VMs were restored, configured with one
vCPU and two SATA ports, and snapshotted before the successful retry. Both were
stopped after verification. The cause of the initial stall remains undetermined.

## Two-node GNS3 status approval test

On 2026-12-11, all three `/status` approval cases passed on commit `1daf374`
in the same GNS3 2.2.56.1 project used for T11. The hub and receiving client
ran on `192.0.2.10`, and the sender ran on `192.0.2.11`. The GNS3 topology
showed one direct link between the snapshotted VMs and no uplink. Each guest's
serial capture confirmed its IP address and the absence of IPv4 and IPv6
default routes.

The receiver's local config set `status_probe` to `risk: low`. Its policy
allowed the `operator` role during the test window and denied the `guest`
role. The receiver's serial capture shows the prompt being skipped for the
policy denial and the harness supplying `no` and `yes` at the local prompts.
The replies below came from the sender's console capture.

| Case | Local prompt | Sender reply | Receiver audit |
|---|---|---|---|
| Policy denies `guest` | Skipped | `denied: role 'guest' may not use 'status_probe'` | `action_denied` |
| Policy allows `operator`, local approval declined | Prompted once, answered `no` | `denied: local operator declined approval` | `action_denied` |
| Policy allows `operator`, local approval granted | Prompted once, answered `yes` | `ready` | No denial entry |

The receiver's serial capture reports the harness checks against the hub and
receiver logs. It matched the two denials by ID, sender, recipient, and session.

| Session | Hub request ID | Receiver audit check |
|---|---|---|
| `policy-deny` | `d594626f-1af4-4662-a4da-ff49d7924753` | Matched the policy denial |
| `approval-decline` | `df7adff5-b00e-42ed-93a8-4bfe5f3cf8d0` | Matched the operator decline |
| `approval-accept` | `0091e22d-786d-4308-b9d2-9d5c90646335` | Checked that the ID had no denial entry |

The [recovered JSONL logs](#recovered-jsonl-logs) show the hub's three requests
at sequences 4, 8, and 12. Sequence 13 is the `ready` reply in session
`approval-accept`, with message ID `153fec7c-f18b-4732-94a5-f5707c52f685`.

During the run, the receiver's serial capture recorded `arbiter verify-log`
outputs of `OK: ok, 2 lines` for the receiver audit log and `OK: ok, 14 lines`
for the hub log. After both VMs stopped, `arbiter verify-log` returned
`OK: ok, 2 lines` for the recovered receiver audit log and `OK: ok, 16 lines`
for the recovered hub log. Rechecking a copy of records 1–14 from the recovered
hub log returned `OK: ok, 14 lines`.

### Hub log sequence

These are the first 14 entries in the recovered hub log, in sequence order.

| Sequence | Event | Detail |
|---|---|---|
| 1 | `hub_start` | Hub started |
| 2 | `register` | `receiver` as `station` |
| 3 | `register` | `denied-sender` as `guest` |
| 4 | `routed` | `policy-deny` request |
| 5 | `routed` | `policy-deny` reply `denied: role 'guest' may not use 'status_probe'` |
| 6 | `disconnect` | `denied-sender` |
| 7 | `register` | `allowed-sender` as `operator` |
| 8 | `routed` | `approval-decline` request |
| 9 | `routed` | `approval-decline` reply `denied: local operator declined approval` |
| 10 | `disconnect` | `allowed-sender` |
| 11 | `register` | `allowed-sender` as `operator` |
| 12 | `routed` | `approval-accept` request |
| 13 | `routed` | `approval-accept` reply `ready` |
| 14 | `disconnect` | `allowed-sender` |

### Recovered JSONL logs

Both complete logs came from a copy of the stopped receiver's disk after
replaying the filesystem journal on the copy. In the recovered hub log,
sequence 14's `hash` matches sequence 15's `prev`. Sequences 15 and 16 record
the receiver disconnect and hub shutdown.

#### `hub.log.jsonl`

```jsonl
{"event": {"event": "hub_start", "host": "192.0.2.10", "port": 8765}, "hash": "922d6ee37a51f014b11220f360f1a84111243ed06a81f29114139f827e4cf6a7", "prev": "0000000000000000000000000000000000000000000000000000000000000000", "seq": 1, "ts": "2026-12-11T20:53:48.047641Z"}
{"event": {"event": "register", "node": "receiver", "role": "station"}, "hash": "cb0730f66bfbd68eb798ba6db4c75ea027be95a46db1dfb7ae39ed8cc3921e42", "prev": "922d6ee37a51f014b11220f360f1a84111243ed06a81f29114139f827e4cf6a7", "seq": 2, "ts": "2026-12-11T20:53:49.874953Z"}
{"event": {"event": "register", "node": "denied-sender", "role": "guest"}, "hash": "69ccc4d6f031783bb1e6a9affb7a48588f3b170fedd792662d58e6444445d97c", "prev": "cb0730f66bfbd68eb798ba6db4c75ea027be95a46db1dfb7ae39ed8cc3921e42", "seq": 3, "ts": "2026-12-11T20:54:04.427905Z"}
{"event": {"body_excerpt": "", "event": "routed", "from": "denied-sender", "id": "d594626f-1af4-4662-a4da-ff49d7924753", "intent": "status_probe", "recipients": ["receiver"], "requires_ai": false, "session": "policy-deny", "to": "receiver", "type": "status"}, "hash": "344bb38db93ed9926493285fc1cda79bcaf9d4ea6d9ba482bc92da94ea407ffe", "prev": "69ccc4d6f031783bb1e6a9affb7a48588f3b170fedd792662d58e6444445d97c", "seq": 4, "ts": "2026-12-11T20:54:04.473310Z"}
{"event": {"body_excerpt": "denied: role 'guest' may not use 'status_probe'", "event": "routed", "from": "receiver", "id": "9ac8b582-071d-4b20-9594-b9bcd352e585", "intent": "status_probe", "recipients": ["denied-sender"], "requires_ai": false, "session": "policy-deny", "to": "denied-sender", "type": "result"}, "hash": "9d14697afa1b18c850a8b89f9a2fc741f71fa6ccc12b3ed548ef545c450f2d61", "prev": "344bb38db93ed9926493285fc1cda79bcaf9d4ea6d9ba482bc92da94ea407ffe", "seq": 5, "ts": "2026-12-11T20:54:04.537840Z"}
{"event": {"event": "disconnect", "node": "denied-sender"}, "hash": "e05da8ec319f6b865a74296e6b01c8b1074f9d5e168d20e2a31ee5c294344f75", "prev": "9d14697afa1b18c850a8b89f9a2fc741f71fa6ccc12b3ed548ef545c450f2d61", "seq": 6, "ts": "2026-12-11T20:54:04.595764Z"}
{"event": {"event": "register", "node": "allowed-sender", "role": "operator"}, "hash": "3188583ae569fb61e02e4166d5af1409f37a6afa06d0ec7f79d7189f637ba27e", "prev": "e05da8ec319f6b865a74296e6b01c8b1074f9d5e168d20e2a31ee5c294344f75", "seq": 7, "ts": "2026-12-11T20:54:06.457129Z"}
{"event": {"body_excerpt": "", "event": "routed", "from": "allowed-sender", "id": "df7adff5-b00e-42ed-93a8-4bfe5f3cf8d0", "intent": "status_probe", "recipients": ["receiver"], "requires_ai": false, "session": "approval-decline", "to": "receiver", "type": "status"}, "hash": "ddf5683629210e7367c401b9889cf1d52ffad702db60f9a749bc2be8e8bf39cd", "prev": "3188583ae569fb61e02e4166d5af1409f37a6afa06d0ec7f79d7189f637ba27e", "seq": 8, "ts": "2026-12-11T20:54:06.494145Z"}
{"event": {"body_excerpt": "denied: local operator declined approval", "event": "routed", "from": "receiver", "id": "ca561b6c-b8d0-4fcd-b2e0-fea978bbd9d3", "intent": "status_probe", "recipients": ["allowed-sender"], "requires_ai": false, "session": "approval-decline", "to": "allowed-sender", "type": "result"}, "hash": "8de33985cd0e5cd8838aa152b72de5d0ebd03ab9c3dd144aa6afe20a3520c3f6", "prev": "ddf5683629210e7367c401b9889cf1d52ffad702db60f9a749bc2be8e8bf39cd", "seq": 9, "ts": "2026-12-11T20:54:06.596442Z"}
{"event": {"event": "disconnect", "node": "allowed-sender"}, "hash": "bb971f73bed5ce437273256c6b689229deeb66b78f7a944783c57a9014c187ed", "prev": "8de33985cd0e5cd8838aa152b72de5d0ebd03ab9c3dd144aa6afe20a3520c3f6", "seq": 10, "ts": "2026-12-11T20:54:06.647993Z"}
{"event": {"event": "register", "node": "allowed-sender", "role": "operator"}, "hash": "28242af3b580707ebbfdc0526739e9c4f5cafa071ab6d326a5f823bfa1fc27a8", "prev": "bb971f73bed5ce437273256c6b689229deeb66b78f7a944783c57a9014c187ed", "seq": 11, "ts": "2026-12-11T20:54:08.630249Z"}
{"event": {"body_excerpt": "", "event": "routed", "from": "allowed-sender", "id": "0091e22d-786d-4308-b9d2-9d5c90646335", "intent": "status_probe", "recipients": ["receiver"], "requires_ai": false, "session": "approval-accept", "to": "receiver", "type": "status"}, "hash": "e686c145bbf5721581d4fba99e8cfc7ddca0d8c44d65e0225ca56723275ee376", "prev": "28242af3b580707ebbfdc0526739e9c4f5cafa071ab6d326a5f823bfa1fc27a8", "seq": 12, "ts": "2026-12-11T20:54:08.664157Z"}
{"event": {"body_excerpt": "ready", "event": "routed", "from": "receiver", "id": "153fec7c-f18b-4732-94a5-f5707c52f685", "intent": "status_probe", "recipients": ["allowed-sender"], "requires_ai": false, "session": "approval-accept", "to": "allowed-sender", "type": "result"}, "hash": "490f4c06e239148437782040f72442ee258de81a79d4f2e4b6067d08ef9e552f", "prev": "e686c145bbf5721581d4fba99e8cfc7ddca0d8c44d65e0225ca56723275ee376", "seq": 13, "ts": "2026-12-11T20:54:08.741594Z"}
{"event": {"event": "disconnect", "node": "allowed-sender"}, "hash": "a4849863c60b53048a2e8df0273a8721be0663878da1b23eaf15acbf1f45b29e", "prev": "490f4c06e239148437782040f72442ee258de81a79d4f2e4b6067d08ef9e552f", "seq": 14, "ts": "2026-12-11T20:54:08.809561Z"}
{"event": {"event": "disconnect", "node": "receiver"}, "hash": "50afa2714a3a27cbaf5aa4e848bf98677936b69004c3c1b43b30ef4af9c22997", "prev": "a4849863c60b53048a2e8df0273a8721be0663878da1b23eaf15acbf1f45b29e", "seq": 15, "ts": "2026-12-11T20:54:25.549041Z"}
{"event": {"event": "hub_stop"}, "hash": "6db3c7ecd06f4cc4f914421920eb234d12b50845f1f3ca2d6ddaf0f0380a61a7", "prev": "50afa2714a3a27cbaf5aa4e848bf98677936b69004c3c1b43b30ef4af9c22997", "seq": 16, "ts": "2026-12-11T20:54:25.762306Z"}
```

#### Receiver audit log

```jsonl
{"event": {"action": "status_probe", "event": "action_denied", "from": "denied-sender", "id": "d594626f-1af4-4662-a4da-ff49d7924753", "reason": "role 'guest' may not use 'status_probe'", "session": "policy-deny", "to": "receiver"}, "hash": "1b29efc4bed9eba913e9d3df3430830483b8c04b0792d1d42e516a8fbccb49ec", "prev": "0000000000000000000000000000000000000000000000000000000000000000", "seq": 1, "ts": "2026-12-11T20:54:04.491355Z"}
{"event": {"action": "status_probe", "event": "action_denied", "from": "allowed-sender", "id": "df7adff5-b00e-42ed-93a8-4bfe5f3cf8d0", "reason": "local operator declined approval", "session": "approval-decline", "to": "receiver"}, "hash": "54a9914c4e28c6a2faad64821b999312ea2a3276a45fb2c0c3a1bf1af8a14909", "prev": "1b29efc4bed9eba913e9d3df3430830483b8c04b0792d1d42e516a8fbccb49ec", "seq": 2, "ts": "2026-12-11T20:54:06.557267Z"}
```

## Two-node GNS3 real-action test (T12)

On 2026-12-11, all eight real-action cases passed on commit `cc5128a` in the
same GNS3 2.2.56.1 project and VMs used for T11. The hub and the receiving
client (`chat --respond-actions`) ran on `192.0.2.10`; the sender ran on
`192.0.2.11`. Before the run both VMs were restored to the clean
`pre-isolated-status-test-retry` disk, given the new seed ISO and snapshotted
as `pre-t12-actions-test` (the prior state was kept as
`t12-approval-evidence`). GNS3 verified exactly one direct link on adapter 0;
all other NIC slots were `none`. Each guest's serial capture reported its
address and no IPv4 or IPv6 default route.

The receiver's scope allowed role `operator` to use `read_file` and
`run_readonly_diag`, with `read_roots: [/opt/arbiter-actions]`. That root
contains the node's own `data` folder on purpose, so only the protected-path
check can stop the keys file. Role `guest` had no grant. Actions used
`config/actions.example.yaml` (both `risk: low`). A scripted operator
answered the local prompts. Harness: `guest_harness_actions.py` and
`make_seeds_actions.py` in the lab folder.

| Session | Sender | Request | Local prompt | Reply | Audit |
|---|---|---|---|---|---|
| `policy-deny` | guest | `read_file` notes | Skipped | `denied: role 'guest' may not use 'read_file'` | `action_denied` |
| `read-decline` | operator | `read_file` notes | Shown, answered `no` | `denied: local operator declined approval` | `action_denied` |
| `read-accept` | operator | `read_file` notes | Shown, answered `yes` | `ok: T12 lab notes line one` | `action_allowed` |
| `keys-protected` | operator | `read_file` `data/keys.json` | Skipped | `denied: path is protected on this node` | `action_denied` |
| `hard-block` | operator | `read_file` `/etc/passwd` | Skipped | `denied: path '/etc/passwd' is hard-blocked` | `action_denied` |
| `link-escape` | operator | `read_file` link to `/root/.bashrc` | Skipped | `denied: path '/root/.bashrc' is outside read_roots` | `action_denied` |
| `diag-accept` | operator | `run_readonly_diag` `ip_addr` | Shown, answered `yes` | `ok: 1: lo: ...` (`ip a` output) | `action_allowed` |
| `no-executor` | operator | `lab_scan` | Skipped | `denied: action 'lab_scan' is not available on this node` | `action_denied` |

The receiver harness matched every audit entry to the hub's request ID and
printed `RECEIVER VERIFY OK: ok, 8 lines` and `HUB VERIFY OK: ok, 34 lines`.
Both logs below were printed to the receiver's serial console by the harness
and copied from that capture; `arbiter verify-log` on the host returned the
same counts. Serial capture SHA256: receiver
`16E94486EEECEE5B9F7B28A4B8B0F50F40A3470722E058CEB7E6B1B2E9E5EC9E`, sender
`4D1DC3227FA457FBF2FD333F9E7839C9989F4E3D5E30C089E2BF9C4393D3679C`. Both VMs
and the lab GNS3 server were stopped after the run.

### Receiver action audit log

```jsonl
{"event": {"action": "read_file", "event": "action_denied", "from": "denied-sender", "id": "5161f6c4-a564-4032-86a5-d6ddf2107e0c", "reason": "role 'guest' may not use 'read_file'", "session": "policy-deny", "to": "receiver"}, "hash": "059235a4fd12632edba59a37360e9ac553a9814e146a4a6587e220bf38e9ba1e", "prev": "0000000000000000000000000000000000000000000000000000000000000000", "seq": 1, "ts": "2026-12-11T22:07:07.456542Z"}
{"event": {"action": "read_file", "event": "action_denied", "from": "allowed-sender", "id": "84592f69-9f93-4cae-8ee5-71bbbc260f2b", "reason": "local operator declined approval", "session": "read-decline", "to": "receiver"}, "hash": "c8afbf9479f16505bc2676c0bb24fd7ef56cfb67d11584ff6ed774bf25ac3135", "prev": "059235a4fd12632edba59a37360e9ac553a9814e146a4a6587e220bf38e9ba1e", "seq": 2, "ts": "2026-12-11T22:07:09.210303Z"}
{"event": {"action": "read_file", "event": "action_allowed", "from": "allowed-sender", "id": "f1d7c88a-7d4f-4bae-b3af-b643c4885839", "path": "/opt/arbiter-actions/shared/notes.txt", "session": "read-accept", "to": "receiver"}, "hash": "37efe6dfb15306a6755c8f3a1accf327a27e4b67c963139aad5de8cb292aeab4", "prev": "c8afbf9479f16505bc2676c0bb24fd7ef56cfb67d11584ff6ed774bf25ac3135", "seq": 3, "ts": "2026-12-11T22:07:11.107656Z"}
{"event": {"action": "read_file", "event": "action_denied", "from": "allowed-sender", "id": "069435c0-c107-45ea-9403-714ad0ce2373", "reason": "path is protected on this node", "session": "keys-protected", "to": "receiver"}, "hash": "e726dd7687b6d1f8357c5ed34d6cfe3c018ddb4af8a8ef43ea37f19cd5f7efa4", "prev": "37efe6dfb15306a6755c8f3a1accf327a27e4b67c963139aad5de8cb292aeab4", "seq": 4, "ts": "2026-12-11T22:07:12.862243Z"}
{"event": {"action": "read_file", "event": "action_denied", "from": "allowed-sender", "id": "b2b57913-5f68-439b-a210-c1d73ffb1681", "reason": "path '/etc/passwd' is hard-blocked", "session": "hard-block", "to": "receiver"}, "hash": "8a9a07700207064c4442393abf0976cdac09a14971c61400d816e31c7fa60d5d", "prev": "e726dd7687b6d1f8357c5ed34d6cfe3c018ddb4af8a8ef43ea37f19cd5f7efa4", "seq": 5, "ts": "2026-12-11T22:07:14.450652Z"}
{"event": {"action": "read_file", "event": "action_denied", "from": "allowed-sender", "id": "7a1b5534-cb1b-44ee-8092-95c572306a11", "reason": "path '/root/.bashrc' is outside read_roots", "session": "link-escape", "to": "receiver"}, "hash": "75adf0d4eaa0395c37eccbfb6adce9cea485a6da97e91f327ea7c936e4c095df", "prev": "8a9a07700207064c4442393abf0976cdac09a14971c61400d816e31c7fa60d5d", "seq": 6, "ts": "2026-12-11T22:07:16.332259Z"}
{"event": {"action": "run_readonly_diag", "diagnostic": "ip_addr", "event": "action_allowed", "from": "allowed-sender", "id": "850af090-6e8d-4e31-bc4f-f37a43218456", "session": "diag-accept", "to": "receiver"}, "hash": "5de287f809c0481d6cbb21f3a8298f3e76647ef939e105af07088fd1f3639e58", "prev": "75adf0d4eaa0395c37eccbfb6adce9cea485a6da97e91f327ea7c936e4c095df", "seq": 7, "ts": "2026-12-11T22:07:18.367920Z"}
{"event": {"action": "lab_scan", "event": "action_denied", "from": "allowed-sender", "id": "abb73b75-9aef-4ac5-a1f6-5fe27163bd38", "reason": "action 'lab_scan' is not available on this node", "session": "no-executor", "to": "receiver"}, "hash": "bef5a407dcc55ac6c4f94c9fe09292018bbcabd46fa34404486582bc75eeca3f", "prev": "5de287f809c0481d6cbb21f3a8298f3e76647ef939e105af07088fd1f3639e58", "seq": 8, "ts": "2026-12-11T22:07:20.047106Z"}
```

### Hub log

```jsonl
{"event": {"event": "hub_start", "host": "192.0.2.10", "port": 8765}, "hash": "d30d6febccaa31718ea013a501d044c74310ca282b46f785415ece188bbf07d7", "prev": "0000000000000000000000000000000000000000000000000000000000000000", "seq": 1, "ts": "2026-12-11T22:06:55.205635Z"}
{"event": {"event": "register", "node": "receiver", "role": "station"}, "hash": "ff5792071871cb26ab7b15392ef34923a7299925a2384fbb5ba7ccc344ad2a4d", "prev": "d30d6febccaa31718ea013a501d044c74310ca282b46f785415ece188bbf07d7", "seq": 2, "ts": "2026-12-11T22:06:57.771328Z"}
{"event": {"event": "register", "node": "denied-sender", "role": "guest"}, "hash": "8acc55c8a33a593efa6b80079547fae363c20e3cee1d20e2a5019c77d3b8be57", "prev": "ff5792071871cb26ab7b15392ef34923a7299925a2384fbb5ba7ccc344ad2a4d", "seq": 3, "ts": "2026-12-11T22:07:07.395802Z"}
{"event": {"body_excerpt": "{\"path\": \"/opt/arbiter-actions/shared/notes.txt\"}", "event": "routed", "from": "denied-sender", "id": "5161f6c4-a564-4032-86a5-d6ddf2107e0c", "intent": "action:read_file", "recipients": ["receiver"], "requires_ai": false, "session": "policy-deny", "to": "receiver", "type": "task"}, "hash": "ba528ef8026df4b9b635f6fb56fd9175f61cdb089445965eec39f985e8539ca0", "prev": "8acc55c8a33a593efa6b80079547fae363c20e3cee1d20e2a5019c77d3b8be57", "seq": 4, "ts": "2026-12-11T22:07:07.437544Z"}
{"event": {"body_excerpt": "denied: role 'guest' may not use 'read_file'", "event": "routed", "from": "receiver", "id": "5333799c-095d-4d3b-b061-8dd851e9316a", "intent": "action:read_file", "recipients": ["denied-sender"], "requires_ai": false, "session": "policy-deny", "to": "denied-sender", "type": "result"}, "hash": "77ff69718b313f3b14e4a6e07ef294b6dfcc1d73f985a5d762d161c6130f9cad", "prev": "ba528ef8026df4b9b635f6fb56fd9175f61cdb089445965eec39f985e8539ca0", "seq": 5, "ts": "2026-12-11T22:07:07.497381Z"}
{"event": {"event": "disconnect", "node": "denied-sender"}, "hash": "f9515af89b79a3841fd0e81b017b8f63bab60c4823f566042daab48ce0f5c271", "prev": "77ff69718b313f3b14e4a6e07ef294b6dfcc1d73f985a5d762d161c6130f9cad", "seq": 6, "ts": "2026-12-11T22:07:07.559992Z"}
{"event": {"event": "register", "node": "allowed-sender", "role": "operator"}, "hash": "17e11bf8b3ef666044c8b258e56508b38c7d285c49c2c30822713846e6a19849", "prev": "f9515af89b79a3841fd0e81b017b8f63bab60c4823f566042daab48ce0f5c271", "seq": 7, "ts": "2026-12-11T22:07:09.050559Z"}
{"event": {"body_excerpt": "{\"path\": \"/opt/arbiter-actions/shared/notes.txt\"}", "event": "routed", "from": "allowed-sender", "id": "84592f69-9f93-4cae-8ee5-71bbbc260f2b", "intent": "action:read_file", "recipients": ["receiver"], "requires_ai": false, "session": "read-decline", "to": "receiver", "type": "task"}, "hash": "8feaa2166f93267358197d378cc928d50b07fd43f9a6a508087c3da92f5a6eb6", "prev": "17e11bf8b3ef666044c8b258e56508b38c7d285c49c2c30822713846e6a19849", "seq": 8, "ts": "2026-12-11T22:07:09.083553Z"}
{"event": {"body_excerpt": "denied: local operator declined approval", "event": "routed", "from": "receiver", "id": "4413158b-6186-49e4-916e-418c0bea3939", "intent": "action:read_file", "recipients": ["allowed-sender"], "requires_ai": false, "session": "read-decline", "to": "allowed-sender", "type": "result"}, "hash": "ff6a5dbaef2f8ec5519243a2c7cacc8c55d82b184018c7ae4fbb6cdb9e3419c8", "prev": "8feaa2166f93267358197d378cc928d50b07fd43f9a6a508087c3da92f5a6eb6", "seq": 9, "ts": "2026-12-11T22:07:09.241439Z"}
{"event": {"event": "disconnect", "node": "allowed-sender"}, "hash": "632879342cb0efb220581d41e6fb1ab1ecd27c29ba88c6f75b7ea964891a2ca2", "prev": "ff6a5dbaef2f8ec5519243a2c7cacc8c55d82b184018c7ae4fbb6cdb9e3419c8", "seq": 10, "ts": "2026-12-11T22:07:09.279425Z"}
{"event": {"event": "register", "node": "allowed-sender", "role": "operator"}, "hash": "389cc3f6d80a892bb2048e3df5aa9e850b43851d62c92a668029cf4d5b5515a0", "prev": "632879342cb0efb220581d41e6fb1ab1ecd27c29ba88c6f75b7ea964891a2ca2", "seq": 11, "ts": "2026-12-11T22:07:10.967322Z"}
{"event": {"body_excerpt": "{\"path\": \"/opt/arbiter-actions/shared/notes.txt\"}", "event": "routed", "from": "allowed-sender", "id": "f1d7c88a-7d4f-4bae-b3af-b643c4885839", "intent": "action:read_file", "recipients": ["receiver"], "requires_ai": false, "session": "read-accept", "to": "receiver", "type": "task"}, "hash": "06f8722149080d74d11e3b5cd529e86c58e97a3ee2f8477f1d204a0704086133", "prev": "389cc3f6d80a892bb2048e3df5aa9e850b43851d62c92a668029cf4d5b5515a0", "seq": 12, "ts": "2026-12-11T22:07:11.012545Z"}
{"event": {"body_excerpt": "ok: T12 lab notes line one\n", "event": "routed", "from": "receiver", "id": "89db8318-19c5-4f1e-8192-59f6b448950f", "intent": "action:read_file", "recipients": ["allowed-sender"], "requires_ai": false, "session": "read-accept", "to": "allowed-sender", "type": "result"}, "hash": "dd8bbfcdbef2d3583478ddb5b4ce9c3a9b4c5c08595bb9907d3dfd70c4bfb887", "prev": "06f8722149080d74d11e3b5cd529e86c58e97a3ee2f8477f1d204a0704086133", "seq": 13, "ts": "2026-12-11T22:07:11.149247Z"}
{"event": {"event": "disconnect", "node": "allowed-sender"}, "hash": "ffff2b1d726d34add7c9bbf8cdd324fa27538da027c5e0cb190bd58a3fd08a52", "prev": "dd8bbfcdbef2d3583478ddb5b4ce9c3a9b4c5c08595bb9907d3dfd70c4bfb887", "seq": 14, "ts": "2026-12-11T22:07:11.199190Z"}
{"event": {"event": "register", "node": "allowed-sender", "role": "operator"}, "hash": "a72a692adde7dc63995fe616877b9d532779f6f3ac243887f876fcbc8bcc810f", "prev": "ffff2b1d726d34add7c9bbf8cdd324fa27538da027c5e0cb190bd58a3fd08a52", "seq": 15, "ts": "2026-12-11T22:07:12.813756Z"}
{"event": {"body_excerpt": "{\"path\": \"/opt/arbiter-actions/data/keys.json\"}", "event": "routed", "from": "allowed-sender", "id": "069435c0-c107-45ea-9403-714ad0ce2373", "intent": "action:read_file", "recipients": ["receiver"], "requires_ai": false, "session": "keys-protected", "to": "receiver", "type": "task"}, "hash": "18946788b900ab59ed83cfba15933d45cd5dff158b1724e7a1a06e8095d273a4", "prev": "a72a692adde7dc63995fe616877b9d532779f6f3ac243887f876fcbc8bcc810f", "seq": 16, "ts": "2026-12-11T22:07:12.846492Z"}
{"event": {"body_excerpt": "denied: path is protected on this node", "event": "routed", "from": "receiver", "id": "c3d9f106-01f2-4999-9d2a-81521fde7168", "intent": "action:read_file", "recipients": ["allowed-sender"], "requires_ai": false, "session": "keys-protected", "to": "allowed-sender", "type": "result"}, "hash": "d00c974043733928d0eb11ecddb92bbe3f29cb8def0bfb71f980809cee47a6c6", "prev": "18946788b900ab59ed83cfba15933d45cd5dff158b1724e7a1a06e8095d273a4", "seq": 17, "ts": "2026-12-11T22:07:12.890383Z"}
{"event": {"event": "disconnect", "node": "allowed-sender"}, "hash": "c371f4e5f963b0b6bb3121bda4a78453c91540a9d7eda57b0dc755882e0a1b97", "prev": "d00c974043733928d0eb11ecddb92bbe3f29cb8def0bfb71f980809cee47a6c6", "seq": 18, "ts": "2026-12-11T22:07:12.931677Z"}
{"event": {"event": "register", "node": "allowed-sender", "role": "operator"}, "hash": "3c3a12a7c1ddd97b63858ef2de4fa7131d77ed86aa485f1b30e844ea59fff590", "prev": "c371f4e5f963b0b6bb3121bda4a78453c91540a9d7eda57b0dc755882e0a1b97", "seq": 19, "ts": "2026-12-11T22:07:14.386598Z"}
{"event": {"body_excerpt": "{\"path\": \"/etc/passwd\"}", "event": "routed", "from": "allowed-sender", "id": "b2b57913-5f68-439b-a210-c1d73ffb1681", "intent": "action:read_file", "recipients": ["receiver"], "requires_ai": false, "session": "hard-block", "to": "receiver", "type": "task"}, "hash": "8ba2ac97fbfa9f5db311d2f957e3765e07f6b73d23881134988ba1b55ddb43ec", "prev": "3c3a12a7c1ddd97b63858ef2de4fa7131d77ed86aa485f1b30e844ea59fff590", "seq": 20, "ts": "2026-12-11T22:07:14.434569Z"}
{"event": {"body_excerpt": "denied: path '/etc/passwd' is hard-blocked", "event": "routed", "from": "receiver", "id": "0c207409-f273-4fc5-9df0-dd7783e56535", "intent": "action:read_file", "recipients": ["allowed-sender"], "requires_ai": false, "session": "hard-block", "to": "allowed-sender", "type": "result"}, "hash": "93bdc761ca55f7be6468f7fe2d4633a54fe89498a29e2e974e594ab07ace4dfb", "prev": "8ba2ac97fbfa9f5db311d2f957e3765e07f6b73d23881134988ba1b55ddb43ec", "seq": 21, "ts": "2026-12-11T22:07:14.501907Z"}
{"event": {"event": "disconnect", "node": "allowed-sender"}, "hash": "c0f3ea6aacd69b5cca98b384ede9c3af74fd12da075ff6ffde57722f810af510", "prev": "93bdc761ca55f7be6468f7fe2d4633a54fe89498a29e2e974e594ab07ace4dfb", "seq": 22, "ts": "2026-12-11T22:07:14.538043Z"}
{"event": {"event": "register", "node": "allowed-sender", "role": "operator"}, "hash": "818b927eb9a97a5d2989d6a58567600507a9e0f3a81b7ea5d2cddb2f05b69c19", "prev": "c0f3ea6aacd69b5cca98b384ede9c3af74fd12da075ff6ffde57722f810af510", "seq": 23, "ts": "2026-12-11T22:07:16.265484Z"}
{"event": {"body_excerpt": "{\"path\": \"/opt/arbiter-actions/shared/escape-link\"}", "event": "routed", "from": "allowed-sender", "id": "7a1b5534-cb1b-44ee-8092-95c572306a11", "intent": "action:read_file", "recipients": ["receiver"], "requires_ai": false, "session": "link-escape", "to": "receiver", "type": "task"}, "hash": "838439511f034db3da1654b735973513a0ae4228cede875abeae4ff45bcd511d", "prev": "818b927eb9a97a5d2989d6a58567600507a9e0f3a81b7ea5d2cddb2f05b69c19", "seq": 24, "ts": "2026-12-11T22:07:16.315423Z"}
{"event": {"body_excerpt": "denied: path '/root/.bashrc' is outside read_roots", "event": "routed", "from": "receiver", "id": "5a5cb73c-deb7-42e4-912f-5f4e3832aa30", "intent": "action:read_file", "recipients": ["allowed-sender"], "requires_ai": false, "session": "link-escape", "to": "allowed-sender", "type": "result"}, "hash": "e4701673b5d992eb19761d2212617f249cf8327974778d9f5de1971f42ee5a83", "prev": "838439511f034db3da1654b735973513a0ae4228cede875abeae4ff45bcd511d", "seq": 25, "ts": "2026-12-11T22:07:16.380003Z"}
{"event": {"event": "disconnect", "node": "allowed-sender"}, "hash": "e52443954e3904fbfb5774f8d18a6bfa979c9adb344fa551d8fd0b33c1a7632a", "prev": "e4701673b5d992eb19761d2212617f249cf8327974778d9f5de1971f42ee5a83", "seq": 26, "ts": "2026-12-11T22:07:16.448865Z"}
{"event": {"event": "register", "node": "allowed-sender", "role": "operator"}, "hash": "852d1d21652118d8d7644f0e248b4ae860cdbcb0d6912be9df383206c87a5652", "prev": "e52443954e3904fbfb5774f8d18a6bfa979c9adb344fa551d8fd0b33c1a7632a", "seq": 27, "ts": "2026-12-11T22:07:18.207847Z"}
{"event": {"body_excerpt": "{\"name\": \"ip_addr\"}", "event": "routed", "from": "allowed-sender", "id": "850af090-6e8d-4e31-bc4f-f37a43218456", "intent": "action:run_readonly_diag", "recipients": ["receiver"], "requires_ai": false, "session": "diag-accept", "to": "receiver", "type": "task"}, "hash": "def6d04e09174ead53063b508a98d5f2ca0104a2d1a39ebe8bc42b49cb157fe5", "prev": "852d1d21652118d8d7644f0e248b4ae860cdbcb0d6912be9df383206c87a5652", "seq": 28, "ts": "2026-12-11T22:07:18.256696Z"}
{"event": {"body_excerpt": "ok: 1: lo: <LOOPBACK,UP,LOWER_UP> mtu 65536 qdisc noqueue state UNKNOWN group default qlen 1000\n    link/loopback 00:00:00:00:00:00 brd 00:00:00:00:00:00\n    inet 127.0.0.1/8 scope host lo\n       vali", "event": "routed", "from": "receiver", "id": "6a58fae4-c231-41de-8b62-9b4c9674f17c", "intent": "action:run_readonly_diag", "recipients": ["allowed-sender"], "requires_ai": false, "session": "diag-accept", "to": "allowed-sender", "type": "result"}, "hash": "dd96e8575f2e3b35b7abd6aebaf40a4c9e33685af47ef47770992c8a1e2ce804", "prev": "def6d04e09174ead53063b508a98d5f2ca0104a2d1a39ebe8bc42b49cb157fe5", "seq": 29, "ts": "2026-12-11T22:07:18.439539Z"}
{"event": {"event": "disconnect", "node": "allowed-sender"}, "hash": "cdf9cfbb6de4abb54cb718b493a56570ca51c334a8851cb9372e0106fa168b5c", "prev": "dd96e8575f2e3b35b7abd6aebaf40a4c9e33685af47ef47770992c8a1e2ce804", "seq": 30, "ts": "2026-12-11T22:07:18.509637Z"}
{"event": {"event": "register", "node": "allowed-sender", "role": "operator"}, "hash": "5f9d524857a58d6c0e7d45ed76f08c1c828a718a656c89f3588aaff015061f61", "prev": "cdf9cfbb6de4abb54cb718b493a56570ca51c334a8851cb9372e0106fa168b5c", "seq": 31, "ts": "2026-12-11T22:07:19.993492Z"}
{"event": {"body_excerpt": "{\"target\": \"192.0.2.10\"}", "event": "routed", "from": "allowed-sender", "id": "abb73b75-9aef-4ac5-a1f6-5fe27163bd38", "intent": "action:lab_scan", "recipients": ["receiver"], "requires_ai": false, "session": "no-executor", "to": "receiver", "type": "task"}, "hash": "aecd8b0b736e5291e9869663f697971884a8d7672163f1b765d4c3ed38452348", "prev": "5f9d524857a58d6c0e7d45ed76f08c1c828a718a656c89f3588aaff015061f61", "seq": 32, "ts": "2026-12-11T22:07:20.033462Z"}
{"event": {"body_excerpt": "denied: action 'lab_scan' is not available on this node", "event": "routed", "from": "receiver", "id": "0e8a7372-70bd-4654-b6ca-bd600f8e04d6", "intent": "action:lab_scan", "recipients": ["allowed-sender"], "requires_ai": false, "session": "no-executor", "to": "allowed-sender", "type": "result"}, "hash": "a98d48369b80107d6ee8786628437515ad3d5f777cc6c9bc5cca2a1e8307b6be", "prev": "aecd8b0b736e5291e9869663f697971884a8d7672163f1b765d4c3ed38452348", "seq": 33, "ts": "2026-12-11T22:07:20.096755Z"}
{"event": {"event": "disconnect", "node": "allowed-sender"}, "hash": "5e5abff0de00168b228f7bab79b5881e87cb42a013f14664250c512fdeec9873", "prev": "a98d48369b80107d6ee8786628437515ad3d5f777cc6c9bc5cca2a1e8307b6be", "seq": 34, "ts": "2026-12-11T22:07:20.149090Z"}
```

## T14 local stress runs

On 2026-12-11, all seven runs passed on one Windows 11 PC (Intel 64, Python
3.12.10), with the hub and every client in one Python process on localhost.
Command: `python tools/simulate_clients.py --nodes N --messages 50 --rate 10
--kill K --seed 14 --json`.

Pass means: every message the hub stored (from its own delivery table, so it
includes any whose ack the sender never saw) reached exactly the node it was
for; every ack a sender saw is in the store; the hub log hash chain verifies
and runs from `hub_start` to `hub_stop` with one `routed` event per stored
message; and no warning, error, unread task error, hub error frame or bad frame
was seen by the hub or any client. With no dropped clients, every send must be
acked.

| Nodes | Dropped | Acked | Refused | Stored | Delivered | Lost | Wrong node | p50 ms | p95 ms | Max ms | CPU, one core | Peak RAM | SQLite |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2 | 0 | 100 | 0 | 100 | 100 | 0 | 0 | 12.9 | 21.9 | 26.6 | 7.4% | 50.1 MB | 104 KB |
| 6 | 0 | 300 | 0 | 300 | 300 | 0 | 0 | 42.6 | 60.2 | 65.0 | 25.7% | 51.5 MB | 244 KB |
| 12 | 0 | 600 | 0 | 600 | 600 | 0 | 0 | 73.1 | 103.1 | 124.5 | 35.1% | 53.0 MB | 452 KB |
| 20 | 0 | 1000 | 0 | 1000 | 1000 | 0 | 0 | 95.2 | 134.6 | 155.9 | 40.3% | 58.7 MB | 732 KB |
| 6 | 2 | 281 | 19 | 281 | 281 | 0 | 0 | 44.6 | 57.6 | 938.3 | 25.9% | 51.7 MB | 232 KB |
| 12 | 3 | 568 | 32 | 568 | 568 | 0 | 0 | 65.3 | 103.0 | 1087.3 | 33.5% | 53.4 MB | 428 KB |
| 20 | 5 | 955 | 45 | 955 | 955 | 0 | 0 | 94.8 | 134.4 | 924.8 | 40.1% | 56.7 MB | 700 KB |

What this shows and does not show:

- No stored message was lost or delivered to the wrong node at any size,
  including when clients dropped mid-run. Messages sent to a dropped client
  waited in the hub's queue and arrived after it reconnected, which is why max
  latency is about 1 s in the chaos runs (the reconnect delay).
- Refused sends are the ones a dropped client tried while its connection was
  closed. The sender sees an error and the hub never stored them.
- In an earlier smoke run, the hub stored one message whose ack never reached
  the sender because the connection dropped right after. It was delivered, but
  the sender counted it as failed, so a sender that retries could deliver it
  twice. None of the seven recorded runs hit this (stored not acked: 0). Not
  handled yet.
- Found later (during T15a, 2026-12-11) by the same check: when the ack failed
  because the sender had just disconnected, the hub skipped the `routed` log
  entry and the immediate delivery for that stored message (it was delivered
  later from the queue). Fixed in `hub/server.py`; the small chaos run then
  passed 25 times out of 25.
- Latency, CPU and memory are for the hub and all clients together in one
  process and one event loop, so they rise with node count partly because the
  clients compete with the hub. They are not hub-only numbers and say nothing
  yet about separate machines.
- Not run yet: 50 nodes, GNS3 with 10 to 20 nodes, hub restart mid-run,
  malformed and oversized messages under load. Replay, spoof and flood are
  covered by `tests/test_rogue.py` (T13), not under load.

The tool was checked against broken hubs: one that silently skips a delivery,
one that delivers to the wrong node, and one that leaves `routed` events out of
its log. Each made the tool report FAIL. Codex (GPT) cross-checked the tool and
its findings are fixed.

The first chaos run found a client bug: a send on a connection that had just
closed left its ack future registered, and `close()` then raised an error
nobody read. `Node.send_envelope` now drops that future, and marks any error
the reader already set on it as read (`tests/test_simulate.py`).

### Raw results

```jsonl
{"nodes": 2, "msgs_per_node": 50, "rate": 10.0, "kill": 0, "elapsed_s": 6.13, "acked": 100, "refused": 0, "stored": 100, "stored_not_acked": 0, "delivered": 100, "lost": 0, "wrong_recipient": 0, "reconnects": 0, "p50_ms": 12.9, "p95_ms": 21.9, "max_ms": 26.6, "cpu_pct_one_core": 7.4, "peak_mem_mb": 50.1, "db_kb": 104.0, "store": {"messages": 102, "pending": 0}, "log_chain": "ok: ok, 106 lines", "errors": [], "problems": [], "passed": true}
{"nodes": 6, "msgs_per_node": 50, "rate": 10.0, "kill": 0, "elapsed_s": 7.61, "acked": 300, "refused": 0, "stored": 300, "stored_not_acked": 0, "delivered": 300, "lost": 0, "wrong_recipient": 0, "reconnects": 0, "p50_ms": 42.6, "p95_ms": 60.2, "max_ms": 65.0, "cpu_pct_one_core": 25.7, "peak_mem_mb": 51.5, "db_kb": 244.0, "store": {"messages": 306, "pending": 0}, "log_chain": "ok: ok, 314 lines", "errors": [], "problems": [], "passed": true}
{"nodes": 12, "msgs_per_node": 50, "rate": 10.0, "kill": 0, "elapsed_s": 9.26, "acked": 600, "refused": 0, "stored": 600, "stored_not_acked": 0, "delivered": 600, "lost": 0, "wrong_recipient": 0, "reconnects": 0, "p50_ms": 73.1, "p95_ms": 103.1, "max_ms": 124.5, "cpu_pct_one_core": 35.1, "peak_mem_mb": 53.0, "db_kb": 452.0, "store": {"messages": 612, "pending": 0}, "log_chain": "ok: ok, 626 lines", "errors": [], "problems": [], "passed": true}
{"nodes": 20, "msgs_per_node": 50, "rate": 10.0, "kill": 0, "elapsed_s": 10.59, "acked": 1000, "refused": 0, "stored": 1000, "stored_not_acked": 0, "delivered": 1000, "lost": 0, "wrong_recipient": 0, "reconnects": 0, "p50_ms": 95.2, "p95_ms": 134.6, "max_ms": 155.9, "cpu_pct_one_core": 40.3, "peak_mem_mb": 58.7, "db_kb": 732.0, "store": {"messages": 1020, "pending": 0}, "log_chain": "ok: ok, 1042 lines", "errors": [], "problems": [], "passed": true}
{"nodes": 6, "msgs_per_node": 50, "rate": 10.0, "kill": 2, "elapsed_s": 7.53, "acked": 281, "refused": 19, "stored": 281, "stored_not_acked": 0, "delivered": 281, "lost": 0, "wrong_recipient": 0, "reconnects": 2, "p50_ms": 44.6, "p95_ms": 57.6, "max_ms": 938.3, "cpu_pct_one_core": 25.9, "peak_mem_mb": 51.7, "db_kb": 232.0, "store": {"messages": 289, "pending": 0}, "log_chain": "ok: ok, 299 lines", "errors": [], "problems": [], "passed": true}
{"nodes": 12, "msgs_per_node": 50, "rate": 10.0, "kill": 3, "elapsed_s": 8.86, "acked": 568, "refused": 32, "stored": 568, "stored_not_acked": 0, "delivered": 568, "lost": 0, "wrong_recipient": 0, "reconnects": 3, "p50_ms": 65.3, "p95_ms": 103.0, "max_ms": 1087.3, "cpu_pct_one_core": 33.5, "peak_mem_mb": 53.4, "db_kb": 428.0, "store": {"messages": 583, "pending": 0}, "log_chain": "ok: ok, 600 lines", "errors": [], "problems": [], "passed": true}
{"nodes": 20, "msgs_per_node": 50, "rate": 10.0, "kill": 5, "elapsed_s": 10.21, "acked": 955, "refused": 45, "stored": 955, "stored_not_acked": 0, "delivered": 955, "lost": 0, "wrong_recipient": 0, "reconnects": 5, "p50_ms": 94.8, "p95_ms": 134.4, "max_ms": 924.8, "cpu_pct_one_core": 40.1, "peak_mem_mb": 56.7, "db_kb": 700.0, "store": {"messages": 980, "pending": 0}, "log_chain": "ok: ok, 1007 lines", "errors": [], "problems": [], "passed": true}
```

## T16 owner pilot, stage 1: GNS3 VMs (2026-12-11)

Brett approved the owner pilot plan ([owner-pilot.md](owner-pilot.md), Gate B)
on 2026-12-11 and chose to start with VMs. This run used the two isolated lab
VMs: no uplink, one direct GNS3 link, no default routes (checked by the harness
on boot). Code: commit `ce3b1e1`. Both VMs were snapshotted first
(`post-t12-actions-evidence`), restored to the clean disk, then snapshotted
again as `pre-t16-pilot-test`.

- Receiver VM 192.0.2.10: the hub, plus node `station` (the machine that
  receives requests and approves them locally).
- Sender VM 192.0.2.11: node `laptop`, role `operator`.
- Policy on `station`: `operator` may use `status_probe` and `read_file`,
  `read_file` only inside `/opt/arbiter-pilot/shared`. `status_probe` was
  set to risk `low` so every action needed a human `yes`.
- No key was made outside its VM. The hub ran `hub-key`, `hub-tls` and
  `invite`; each node ran `join`; the hub ran `approve-join`.
- Lab stand-ins: the invite and join request crossed the isolated link over a
  small lab-only TCP "carrier" instead of a USB stick, and each side's printed
  safety code rode along instead of being read aloud. The scripted operator
  typed `yes` only when the two codes matched. Prompts for `station` were
  answered by the script (no, yes, yes). Harness and seed builder (copies of the run files, changed only by lint fixes):
  [tools/gns3-pilot](../tools/gns3-pilot).

| # | Test | Result |
|---|---|---|
| 1 | Enrollment | Pass. Hub and node codes matched on both sides, `check-connection` OK |
| 2 | Chat both ways | Pass. Each laptop message reached `station` exactly once |
| 3 | `status_probe` with approval | Pass. `no` returned the decline (audited), `yes` returned `ready` |
| 4 | Out-of-scope request | Pass. `read_file` outside the test folder denied with no prompt, audited |
| 5 | Kill switch | Pass. Refused with `hub frozen (kill switch)`, nothing delivered while frozen, delivered again after `unkill` |
| 6 | Wrong pin | Pass. A copy of `laptop` with a different `hub-tls.crt` refused: TLS pin mismatch |
| 7 | Revoke | Pass. `remove-node` plus hub restart: `check-connection` refused |

Also: `read_file` in the test folder, approved, returned the file. The
laptop's private key does not appear in its join request. Hub log (25 lines)
and both `station` audit logs verified as unbroken hash chains.

Not covered: real hardware, Windows nodes, a person at the keyboard, a real
USB carry. Those are the next pilot stages and need Brett's machine list.

Limits of this run (from the cross-check by a second model):

- The safety codes crossed the same carrier as the files, so this was not an
  out-of-band comparison. A code mismatch (answer `no`) was not exercised here;
  the automated tests cover it.
- The station's answers came from the script. The harness checked the prompt
  named the right action, not every line of the prompt text.
- Exactly-once only shows nothing was duplicated by accident; no duplicate or
  replay was sent in this run (`tests/test_rogue.py` covers replay).
- "No prompt" for test 4 holds because only three prompts appear in the log and
  an unanswered prompt would have stalled the run; it is not asserted directly.
- Test 7 removed a node that was not connected, and relied on a hub restart.
  Removing a live node mid-session was not shown.
- The approved `status_probe` wrote no audit entry, and no log records the
  human's `yes` itself: the approved `read_file` shows only as
  `action_allowed`, the declined `status_probe` as `action_denied`.
  Fixed after this run: allowed probes are now audited and every entry records
  the operator's answer (`approval`). Verified in GNS3 in the
  [rerun below](#t16-stage-1-rerun-audit-fix-in-gns3-2026-12-11); the logs in
  this section are from the run before the fix and are unchanged.
- Hash chains were verified on the VMs themselves. A chain cannot show that
  its last lines were cut off.
- The hub and `station` share one VM.

SHA-256 of the evidence files (in `arbiter-gns3-lab`, outside the repo;
renamed with `-stage1` before the rerun so they were not overwritten):

```text
76410A63C3FBCED64997CA530A7F1DD0628B3100655A1BA1F6EB2575190AE770  receiver-pilot-stage1.serial.log
61BC852B2E5241B818ACDF4F43CA363B6DB10E302E12083FF19946EE8681431A  sender-pilot-stage1.serial.log
2AACAF6B48D4654471A00BFD02E5CCA2E3D06FD5DD7F2F6BD5A7B327F4225832  receiver-seed-pilot-stage1.iso
58BA044D4502530E1F8A40C2B8F35D30E9C52F4C0C7D9E115AD2756620523866  sender-seed-pilot-stage1.iso
```

### Sender serial log (ARBTEST lines)

```text
ARBTEST Bootstrap sender pilot ce3b1e11c0cd6a31b1188a76d215624c400817d3
ARBTEST imports ok, cryptography 51.0.1
ARBTEST sender address=192.0.2.11/24, IPv4 and IPv6 default routes absent
ARBTEST laptop join: Hub URL: wss://192.0.2.10:8765
ARBTEST laptop join: Hub safety code: f1:c6:7d:e4:2f:6b:7e:37:2b:c1
ARBTEST laptop join: shown code f1:c6:7d:e4:2f:6b:7e:37:2b:c1, other side said f1:c6:7d:e4:2f:6b:7e:37:2b:c1, match=True
ARBTEST laptop join: Compare with the code from the hub. Match? Type yes: Join request saved to /opt/arbiter-pilot/laptop/join-laptop.json
ARBTEST laptop join: Node key safety code: 6e:00:e0:f2:c6:12:82:a5:ae:0d
ARBTEST laptop join: Carry the request to the hub's data folder and substitute the node's role for ROLE.
ARBTEST laptop join: arbiter approve-join data/join-laptop.json --role ROLE
ARBTEST laptop check-connection: OK. Hub TLS certificate SHA-256 fingerprint: f1:c6:7d:e4:2f:6b:7e:37:2b:c1:c6:c6:da:5f:91:4a:0c:db:8f:f7:79:ba:dc:09:b2:cf:8d:af:2a:0d:1b:6e
ARBTEST TEST 1 PASS enrollment: codes matched on both sides, check-connection OK
ARBTEST laptop: Connected as laptop. Sending to station.
ARBTEST laptop: /to NODE  /ai TEXT  /hs TEXT  /status  /do ACTION JSON  /quit
ARBTEST TEST 2 PASS chat both ways
ARBTEST laptop: [station -> laptop | chat] hello from station
ARBTEST laptop: [station -> laptop | result] denied: local operator declined approval
ARBTEST laptop: [station -> laptop | result] ready
ARBTEST TEST 3 PASS status_probe: declined -> refused, approved -> ready
ARBTEST laptop: [station -> laptop | result] ok: T16 pilot test folder line one
ARBTEST read_file in the test folder approved and returned the file
ARBTEST laptop: [station -> laptop | result] denied: path '/opt/arbiter-pilot/private/secret.txt' is outside read_roots
ARBTEST TEST 4 PASS out-of-scope read denied without a prompt
ARBTEST laptop: refused by hub: hub frozen (kill switch)
ARBTEST TEST 5 PASS kill switch: refused while frozen, delivered again after unkill
ARBTEST fake hub-tls: Hub TLS certificate saved to /opt/arbiter-pilot/fake-hub/hub-tls.crt
ARBTEST fake hub-tls: Hub TLS certificate SHA-256 fingerprint: d0:27:d8:32:bc:04:f1:80:f0:e9:b9:40:02:e8:6f:d3:b3:f2:20:a7:53:53:d6:a9:32:68:8f:ee:92:62:bd:c9
ARBTEST fake hub-tls: Copy hub-tls.crt to each node's data folder. Keep hub-tls.key on the hub.
ARBTEST wrong-pin check-connection: Error: TLS pin mismatch or certificate is invalid for this URL
ARBTEST TEST 6 PASS a node with a different pinned certificate refuses to connect
ARBTEST revoked check-connection: Error: node not enrolled or wrong node key
ARBTEST TEST 7 PASS remove-node plus hub restart locks the laptop out
ARBTEST laptop private key never left the laptop folder (not in the join request)
ARBTEST T16 PILOT SENDER PASS
```

### Receiver serial log (ARBTEST lines, includes full hub and audit logs)

```text
ARBTEST Bootstrap receiver pilot ce3b1e11c0cd6a31b1188a76d215624c400817d3
ARBTEST imports ok, cryptography 51.0.1
ARBTEST receiver address=192.0.2.10/24, IPv4 and IPv6 default routes absent
ARBTEST hub-key: Hub public key: 30a6d307b219149279495dfbe8529252d4cb7b65c262477e417d657ece5deb2f
ARBTEST hub-key: Copy /opt/arbiter-pilot/hub/hub.pub to each node's data folder.
ARBTEST hub-tls: Hub TLS certificate saved to /opt/arbiter-pilot/hub/hub-tls.crt
ARBTEST hub-tls: Hub TLS certificate SHA-256 fingerprint: f1:c6:7d:e4:2f:6b:7e:37:2b:c1:c6:c6:da:5f:91:4a:0c:db:8f:f7:79:ba:dc:09:b2:cf:8d:af:2a:0d:1b:6e
ARBTEST hub-tls: Copy hub-tls.crt to each node's data folder. Keep hub-tls.key on the hub.
ARBTEST invite: Invite saved to /opt/arbiter-pilot/carry/invite.json
ARBTEST invite: Hub TLS certificate SHA-256 fingerprint: f1:c6:7d:e4:2f:6b:7e:37:2b:c1:c6:c6:da:5f:91:4a:0c:db:8f:f7:79:ba:dc:09:b2:cf:8d:af:2a:0d:1b:6e
ARBTEST invite: Hub safety code: f1:c6:7d:e4:2f:6b:7e:37:2b:c1
ARBTEST hub safety code f1:c6:7d:e4:2f:6b:7e:37:2b:c1
ARBTEST station join: Hub URL: wss://192.0.2.10:8765
ARBTEST station join: Hub safety code: f1:c6:7d:e4:2f:6b:7e:37:2b:c1
ARBTEST station join: shown code f1:c6:7d:e4:2f:6b:7e:37:2b:c1, other side said f1:c6:7d:e4:2f:6b:7e:37:2b:c1, match=True
ARBTEST station join: Compare with the code from the hub. Match? Type yes: Join request saved to /opt/arbiter-pilot/station/join-station.json
ARBTEST station join: Node key safety code: 9c:4f:52:24:8b:5d:71:25:42:22
ARBTEST station join: Carry the request to the hub's data folder and substitute the node's role for ROLE.
ARBTEST station join: arbiter approve-join data/join-station.json --role ROLE
ARBTEST station approve-join: Node: station
ARBTEST station approve-join: Role: station
ARBTEST station approve-join: Node key safety code: 9c:4f:52:24:8b:5d:71:25:42:22
ARBTEST station approve-join: shown code 9c:4f:52:24:8b:5d:71:25:42:22, other side said 9c:4f:52:24:8b:5d:71:25:42:22, match=True
ARBTEST station approve-join: Compare with the code from the node. Match? Type yes: Enrolled 'station' as 'station'. Restart the hub if it is running.
ARBTEST hub: Hub TLS certificate SHA-256 fingerprint: f1:c6:7d:e4:2f:6b:7e:37:2b:c1:c6:c6:da:5f:91:4a:0c:db:8f:f7:79:ba:dc:09:b2:cf:8d:af:2a:0d:1b:6e
ARBTEST hub: Hub on wss://192.0.2.10:8765  data: /opt/arbiter-pilot/hub  (Ctrl+C to stop)
ARBTEST station check-connection: OK. Hub TLS certificate SHA-256 fingerprint: f1:c6:7d:e4:2f:6b:7e:37:2b:c1:c6:c6:da:5f:91:4a:0c:db:8f:f7:79:ba:dc:09:b2:cf:8d:af:2a:0d:1b:6e
ARBTEST carrier request: invite 
ARBTEST carrier request: join 
ARBTEST approve-join: Node: laptop
ARBTEST approve-join: Role: operator
ARBTEST approve-join: Node key safety code: 6e:00:e0:f2:c6:12:82:a5:ae:0d
ARBTEST approve-join: shown code 6e:00:e0:f2:c6:12:82:a5:ae:0d, other side said 6e:00:e0:f2:c6:12:82:a5:ae:0d, match=True
ARBTEST approve-join: Compare with the code from the node. Match? Type yes: Enrolled 'laptop' as 'operator'. Restart the hub if it is running.
ARBTEST TEST 1 hub side: laptop enrolled after the codes matched
ARBTEST hub: Hub stopped.
ARBTEST hub: Hub TLS certificate SHA-256 fingerprint: f1:c6:7d:e4:2f:6b:7e:37:2b:c1:c6:c6:da:5f:91:4a:0c:db:8f:f7:79:ba:dc:09:b2:cf:8d:af:2a:0d:1b:6e
ARBTEST hub: Hub on wss://192.0.2.10:8765  data: /opt/arbiter-pilot/hub  (Ctrl+C to stop)
ARBTEST hub restarted
ARBTEST station: Status probe audit: /opt/arbiter-pilot/station/status-probe-f57c38dadcb448a3a53de8920a380aac.log.jsonl
ARBTEST station: Action audit: /opt/arbiter-pilot/station/actions-131f70b8d89445a5831f7eaa575515de.log.jsonl
ARBTEST station: Connected as station. Sending to laptop.
ARBTEST station: /to NODE  /ai TEXT  /hs TEXT  /status  /do ACTION JSON  /quit
ARBTEST carrier request: expect chat
ARBTEST station: [laptop -> station | chat] hello from laptop
ARBTEST carrier request: expect prompt
ARBTEST station: ACTION REQUEST: status_probe
ARBTEST station: What will happen: Reply 'ready' to laptop in session pilot
ARBTEST station: Touches: nothing on disk or services
ARBTEST station: Can it be undone: yes
ARBTEST station: Policy: in scope
ARBTEST prompt: ACTION REQUEST: status_probe
ARBTEST prompt: What will happen: Reply 'ready' to laptop in session pilot
ARBTEST prompt: Touches: nothing on disk or services
ARBTEST prompt: Can it be undone: yes
ARBTEST prompt: Policy: in scope
ARBTEST prompt: Approve? type yes:
ARBTEST LOCAL APPROVAL status_probe: scripted answer no
ARBTEST carrier request: expect prompt
ARBTEST station: Approve? type yes: ACTION REQUEST: status_probe
ARBTEST station: What will happen: Reply 'ready' to laptop in session pilot
ARBTEST station: Touches: nothing on disk or services
ARBTEST station: Can it be undone: yes
ARBTEST station: Policy: in scope
ARBTEST prompt: ACTION REQUEST: status_probe
ARBTEST prompt: What will happen: Reply 'ready' to laptop in session pilot
ARBTEST prompt: Touches: nothing on disk or services
ARBTEST prompt: Can it be undone: yes
ARBTEST prompt: Policy: in scope
ARBTEST prompt: Approve? type yes:
ARBTEST LOCAL APPROVAL status_probe: scripted answer yes
ARBTEST carrier request: expect prompt
ARBTEST station: Approve? type yes: ACTION REQUEST: read_file
ARBTEST station: What will happen: Send the first 1200 bytes of /opt/arbiter-pilot/shared/notes.txt to laptop (session pilot)
ARBTEST station: Touches: /opt/arbiter-pilot/shared/notes.txt
ARBTEST station: Can it be undone: yes
ARBTEST station: Policy: in scope
ARBTEST prompt: ACTION REQUEST: read_file
ARBTEST prompt: What will happen: Send the first 1200 bytes of /opt/arbiter-pilot/shared/notes.txt to laptop (session pilot)
ARBTEST prompt: Touches: /opt/arbiter-pilot/shared/notes.txt
ARBTEST prompt: Can it be undone: yes
ARBTEST prompt: Policy: in scope
ARBTEST prompt: Approve? type yes:
ARBTEST LOCAL APPROVAL read_file: scripted answer yes
ARBTEST carrier request: kill 
ARBTEST kill: Hub frozen. All messages refused until: arbiter unkill  (/opt/arbiter-pilot/hub/KILL)
ARBTEST carrier request: unkill 
ARBTEST unkill: Hub unfrozen.
ARBTEST carrier request: expect chat
ARBTEST station: Approve? type yes:
ARBTEST station: [laptop -> station | chat] after unkill
ARBTEST carrier request: revoke 
ARBTEST remove-node: Removed 'laptop'. Restart the hub if it is running.
ARBTEST hub: Hub stopped.
ARBTEST hub: Hub TLS certificate SHA-256 fingerprint: f1:c6:7d:e4:2f:6b:7e:37:2b:c1:c6:c6:da:5f:91:4a:0c:db:8f:f7:79:ba:dc:09:b2:cf:8d:af:2a:0d:1b:6e
ARBTEST hub: Hub on wss://192.0.2.10:8765  data: /opt/arbiter-pilot/hub  (Ctrl+C to stop)
ARBTEST hub restarted
ARBTEST carrier request: done 
ARBTEST hub: Hub stopped.
ARBTEST HUB VERIFY OK hub.log.jsonl: 25 lines
ARBTEST STATION-ACTIONS VERIFY OK actions-131f70b8d89445a5831f7eaa575515de.log.jsonl: 2 lines
ARBTEST STATION-STATUS VERIFY OK status-probe-f57c38dadcb448a3a53de8920a380aac.log.jsonl: 1 lines
ARBTEST TEST 2 station side: each laptop message arrived exactly once; nothing arrived while frozen
ARBTEST HUBLOG {"event": {"event": "hub_start", "host": "192.0.2.10", "port": 8765}, "hash": "82845a042b9996b4710c74e1faa2f4817cf6e93f333a0cccbf64c31749c8ef66", "prev": "0000000000000000000000000000000000000000000000000000000000000000", "seq": 1, "ts": "2026-12-12T00:20:53.966859Z"}
ARBTEST HUBLOG {"event": {"event": "connection_check", "node": "station"}, "hash": "7807166463577e8bd11b01986feb4f226e95dfb2b0e70986f0c923061a93e9cb", "prev": "82845a042b9996b4710c74e1faa2f4817cf6e93f333a0cccbf64c31749c8ef66", "seq": 2, "ts": "2026-12-12T00:20:57.526409Z"}
ARBTEST HUBLOG {"event": {"event": "hub_stop"}, "hash": "a5be742f8becea333ce32d5a2dac2bc6ea82bcab5d92a6b474d35874e1f044f1", "prev": "7807166463577e8bd11b01986feb4f226e95dfb2b0e70986f0c923061a93e9cb", "seq": 3, "ts": "2026-12-12T00:21:06.752194Z"}
ARBTEST HUBLOG {"event": {"event": "hub_start", "host": "192.0.2.10", "port": 8765}, "hash": "faaa39bdbe64ad03af46d0da0b598714ea65166e8b536b8bf2cf7f61068a3505", "prev": "a5be742f8becea333ce32d5a2dac2bc6ea82bcab5d92a6b474d35874e1f044f1", "seq": 4, "ts": "2026-12-12T00:21:08.958874Z"}
ARBTEST HUBLOG {"event": {"event": "register", "node": "station", "role": "station"}, "hash": "46374dc9017dfa61252310b5db9b615552879660276ef22504f959eb683f433b", "prev": "faaa39bdbe64ad03af46d0da0b598714ea65166e8b536b8bf2cf7f61068a3505", "seq": 5, "ts": "2026-12-12T00:21:11.239243Z"}
ARBTEST HUBLOG {"event": {"event": "connection_check", "node": "laptop"}, "hash": "6c54e524439cac74970c881c5a31c770d3ccac71cf23156fe7a0200302a3cb30", "prev": "46374dc9017dfa61252310b5db9b615552879660276ef22504f959eb683f433b", "seq": 6, "ts": "2026-12-12T00:21:13.411726Z"}
ARBTEST HUBLOG {"event": {"event": "register", "node": "laptop", "role": "operator"}, "hash": "39345c9a6cbc3395b1f24e6bbc7f89d4f473ffcab42cfeb6b117b4314aecbb27", "prev": "6c54e524439cac74970c881c5a31c770d3ccac71cf23156fe7a0200302a3cb30", "seq": 7, "ts": "2026-12-12T00:21:16.075296Z"}
ARBTEST HUBLOG {"event": {"body_excerpt": "hello from laptop", "event": "routed", "from": "laptop", "id": "cef92171-2d4d-40d6-8d6e-9f28de80b8c7", "intent": "say", "recipients": ["station"], "requires_ai": false, "session": "pilot", "to": "station", "type": "chat"}, "hash": "28bfe61432bdd2745e67a778b2abcb2a7dd3b6b1afc7ae508d64654ee370b842", "prev": "39345c9a6cbc3395b1f24e6bbc7f89d4f473ffcab42cfeb6b117b4314aecbb27", "seq": 8, "ts": "2026-12-12T00:21:16.134081Z"}
ARBTEST HUBLOG {"event": {"body_excerpt": "hello from station", "event": "routed", "from": "station", "id": "6e19e308-a820-4de7-8e16-74f1b7a78e93", "intent": "say", "recipients": ["laptop"], "requires_ai": false, "session": "default", "to": "laptop", "type": "chat"}, "hash": "77e5c0491e912ad97fb9943fe6ad23cfb5cb82e4603e070028c1922d5ab4963c", "prev": "28bfe61432bdd2745e67a778b2abcb2a7dd3b6b1afc7ae508d64654ee370b842", "seq": 9, "ts": "2026-12-12T00:21:16.225543Z"}
ARBTEST HUBLOG {"event": {"body_excerpt": "", "event": "routed", "from": "laptop", "id": "08554aff-81d6-4413-9620-6719623c80be", "intent": "status_probe", "recipients": ["station"], "requires_ai": false, "session": "pilot", "to": "station", "type": "status"}, "hash": "b8d9d507313e1d855234138de8c73009f901efdf7bea716c1051e7c5db56915e", "prev": "77e5c0491e912ad97fb9943fe6ad23cfb5cb82e4603e070028c1922d5ab4963c", "seq": 10, "ts": "2026-12-12T00:21:16.320160Z"}
ARBTEST HUBLOG {"event": {"body_excerpt": "denied: local operator declined approval", "event": "routed", "from": "station", "id": "20e9c601-a3c9-43cc-80cd-de4b3f5e2c12", "intent": "status_probe", "recipients": ["laptop"], "requires_ai": false, "session": "pilot", "to": "laptop", "type": "result"}, "hash": "8e0d3da4d5cf7ce446687806524a89d6d420262f12d28edeb4fd45de61199b84", "prev": "b8d9d507313e1d855234138de8c73009f901efdf7bea716c1051e7c5db56915e", "seq": 11, "ts": "2026-12-12T00:21:16.536035Z"}
ARBTEST HUBLOG {"event": {"body_excerpt": "", "event": "routed", "from": "laptop", "id": "d41de92a-21df-4df0-9c90-705414413927", "intent": "status_probe", "recipients": ["station"], "requires_ai": false, "session": "pilot", "to": "station", "type": "status"}, "hash": "19a71eff4ed552e8e44abe316a9f6939be977e00a0c2ef457eb715a2380570d1", "prev": "8e0d3da4d5cf7ce446687806524a89d6d420262f12d28edeb4fd45de61199b84", "seq": 12, "ts": "2026-12-12T00:21:16.669417Z"}
ARBTEST HUBLOG {"event": {"body_excerpt": "ready", "event": "routed", "from": "station", "id": "3fc9a5f1-fd78-4e21-bffd-f903f75bac39", "intent": "status_probe", "recipients": ["laptop"], "requires_ai": false, "session": "pilot", "to": "laptop", "type": "result"}, "hash": "5737ac3e654d231d6ddc3cda62b01e44b18c613ffc18b490137d8c394cbd989d", "prev": "19a71eff4ed552e8e44abe316a9f6939be977e00a0c2ef457eb715a2380570d1", "seq": 13, "ts": "2026-12-12T00:21:16.898127Z"}
ARBTEST HUBLOG {"event": {"body_excerpt": "{\"path\": \"/opt/arbiter-pilot/shared/notes.txt\"}", "event": "routed", "from": "laptop", "id": "5ce3a1a8-3973-4e38-a251-b40228d3b180", "intent": "action:read_file", "recipients": ["station"], "requires_ai": false, "session": "pilot", "to": "station", "type": "task"}, "hash": "bb23339fe018c1f9d4ba0dbbaa25004707326c3b6d3da87f581a13686d568dfc", "prev": "5737ac3e654d231d6ddc3cda62b01e44b18c613ffc18b490137d8c394cbd989d", "seq": 14, "ts": "2026-12-12T00:21:17.005320Z"}
ARBTEST HUBLOG {"event": {"body_excerpt": "ok: T16 pilot test folder line one\n", "event": "routed", "from": "station", "id": "b4234469-91a9-4839-9451-afdf89e96fa6", "intent": "action:read_file", "recipients": ["laptop"], "requires_ai": false, "session": "pilot", "to": "laptop", "type": "result"}, "hash": "0d2523e9c2c9af1a8fd792d26d91dbe0fd4fdeb9f53a90fe2b86a3b7e69f416f", "prev": "bb23339fe018c1f9d4ba0dbbaa25004707326c3b6d3da87f581a13686d568dfc", "seq": 15, "ts": "2026-12-12T00:21:17.248897Z"}
ARBTEST HUBLOG {"event": {"body_excerpt": "{\"path\": \"/opt/arbiter-pilot/private/secret.txt\"}", "event": "routed", "from": "laptop", "id": "e297ebd7-ca1a-4266-8d61-873676a6a5eb", "intent": "action:read_file", "recipients": ["station"], "requires_ai": false, "session": "pilot", "to": "station", "type": "task"}, "hash": "4bc3fecda356fccd45540494fb74fc8f94572b7bce896b60cc08f777bbd6ec40", "prev": "0d2523e9c2c9af1a8fd792d26d91dbe0fd4fdeb9f53a90fe2b86a3b7e69f416f", "seq": 16, "ts": "2026-12-12T00:21:17.341281Z"}
ARBTEST HUBLOG {"event": {"body_excerpt": "denied: path '/opt/arbiter-pilot/private/secret.txt' is outside read_roots", "event": "routed", "from": "station", "id": "dfb1c0bb-724e-44cd-95c7-0d605222df97", "intent": "action:read_file", "recipients": ["laptop"], "requires_ai": false, "session": "pilot", "to": "laptop", "type": "result"}, "hash": "044ee049db8f2547be6e9ba6fca21fafb2faf19ce346f933d910d658874996f1", "prev": "4bc3fecda356fccd45540494fb74fc8f94572b7bce896b60cc08f777bbd6ec40", "seq": 17, "ts": "2026-12-12T00:21:17.410646Z"}
ARBTEST HUBLOG {"event": {"conn_node": "laptop", "event": "refused", "from": "laptop", "id": "29d15e7f-0066-4856-a256-7106e491c06d", "reason": "hub frozen"}, "hash": "236d8fdf283c65fcf8cb1a5d019bb0e5da75186964f934532ebccc383cd89b6b", "prev": "044ee049db8f2547be6e9ba6fca21fafb2faf19ce346f933d910d658874996f1", "seq": 18, "ts": "2026-12-12T00:21:20.944396Z"}
ARBTEST HUBLOG {"event": {"body_excerpt": "after unkill", "event": "routed", "from": "laptop", "id": "30c5611e-7b1d-47cc-b9c5-42625f803ee7", "intent": "say", "recipients": ["station"], "requires_ai": false, "session": "pilot", "to": "station", "type": "chat"}, "hash": "5f2b0f487f48e6d0cb071a239aae4686919436cb552aa20baa400368d94c5962", "prev": "236d8fdf283c65fcf8cb1a5d019bb0e5da75186964f934532ebccc383cd89b6b", "seq": 19, "ts": "2026-12-12T00:21:23.496954Z"}
ARBTEST HUBLOG {"event": {"event": "disconnect", "node": "laptop"}, "hash": "4f1d9b84b171a3a0e7b4ec1d18d145b302a2eb006ba13c271098bae388b673aa", "prev": "5f2b0f487f48e6d0cb071a239aae4686919436cb552aa20baa400368d94c5962", "seq": 20, "ts": "2026-12-12T00:21:23.599490Z"}
ARBTEST HUBLOG {"event": {"event": "disconnect", "node": "station"}, "hash": "0267b497b7efc40dbddfd6106bf40ea7f63c190bd10b7d2ee93e7e69dd83b672", "prev": "4f1d9b84b171a3a0e7b4ec1d18d145b302a2eb006ba13c271098bae388b673aa", "seq": 21, "ts": "2026-12-12T00:21:28.617553Z"}
ARBTEST HUBLOG {"event": {"event": "hub_stop"}, "hash": "e393e73b286cf96c07c6167a1426541b90aeb4cf28e76c10bb2954a4795d1be7", "prev": "0267b497b7efc40dbddfd6106bf40ea7f63c190bd10b7d2ee93e7e69dd83b672", "seq": 22, "ts": "2026-12-12T00:21:31.605921Z"}
ARBTEST HUBLOG {"event": {"event": "hub_start", "host": "192.0.2.10", "port": 8765}, "hash": "b529acb64908feb39f4905b33f60beeaf9ec64eb7219f66fc1bd8cc3bfb7284d", "prev": "e393e73b286cf96c07c6167a1426541b90aeb4cf28e76c10bb2954a4795d1be7", "seq": 23, "ts": "2026-12-12T00:21:34.407119Z"}
ARBTEST HUBLOG {"event": {"conn_node": null, "event": "refused", "from": "laptop", "id": "b401b606-5bb3-47e1-896d-c50ec7ff02f6", "reason": "register: unknown node or bad signature"}, "hash": "532b0db80d9ebce07fed9baa1c55a222b0ce8e1209d8cf6ea9eebc9bb9187ff6", "prev": "b529acb64908feb39f4905b33f60beeaf9ec64eb7219f66fc1bd8cc3bfb7284d", "seq": 24, "ts": "2026-12-12T00:21:36.563071Z"}
ARBTEST HUBLOG {"event": {"event": "hub_stop"}, "hash": "b58b39985de0b075435a644faa6089e195c15d57156b62933365238e0bbc4ef2", "prev": "532b0db80d9ebce07fed9baa1c55a222b0ce8e1209d8cf6ea9eebc9bb9187ff6", "seq": 25, "ts": "2026-12-12T00:21:36.954436Z"}
ARBTEST STATION-ACTIONSLOG {"event": {"action": "read_file", "event": "action_allowed", "from": "laptop", "id": "5ce3a1a8-3973-4e38-a251-b40228d3b180", "path": "/opt/arbiter-pilot/shared/notes.txt", "session": "pilot", "to": "station"}, "hash": "8dc3c1facff7384ab9bc2d79aaccd948bc646faeefa51cd5a51f37be15584808", "prev": "0000000000000000000000000000000000000000000000000000000000000000", "seq": 1, "ts": "2026-12-12T00:21:17.209012Z"}
ARBTEST STATION-ACTIONSLOG {"event": {"action": "read_file", "event": "action_denied", "from": "laptop", "id": "e297ebd7-ca1a-4266-8d61-873676a6a5eb", "reason": "path '/opt/arbiter-pilot/private/secret.txt' is outside read_roots", "session": "pilot", "to": "station"}, "hash": "1e8d1292e1e8b5cc9bad98b3a30e8a666c7c19afd9329c559f9f0df87285989b", "prev": "8dc3c1facff7384ab9bc2d79aaccd948bc646faeefa51cd5a51f37be15584808", "seq": 2, "ts": "2026-12-12T00:21:17.363016Z"}
ARBTEST STATION-STATUSLOG {"event": {"action": "status_probe", "event": "action_denied", "from": "laptop", "id": "08554aff-81d6-4413-9620-6719623c80be", "reason": "local operator declined approval", "session": "pilot", "to": "station"}, "hash": "0367dc5479788408d15abf6b5dc87abc591ed14e5a18555776351918c854efe9", "prev": "0000000000000000000000000000000000000000000000000000000000000000", "seq": 1, "ts": "2026-12-12T00:21:16.495049Z"}
ARBTEST T16 PILOT RECEIVER PASS
```

## T16 stage 1 rerun: audit fix in GNS3 (2026-12-11)

Brett asked for this rerun before stage 2, to check the audit fix (commit
`5e24794`) on the same isolated VMs. Same harness, policy, roles and scripted
answers as stage 1, plus one new check on the receiver: the `station` audit
logs must hold exactly the expected entries with the operator's answer.

Setup: both VMs powered off, snapshotted as `post-t16-pilot-evidence` (state
after stage 1), restored to the clean disk, new seed ISOs built from `5e24794`
attached, then snapshotted as `pre-t16-audit-rerun`. Before start every
adapter was `none`; GNS3 opened the one direct link on adapter 0 only. The
harness checked isolation on boot. After the run both VMs were stopped
(`list runningvms` empty) and the GNS3 server was stopped. The setup facts in
this paragraph come from `VBoxManage` and `controller.py` output read during
the run, not from the serial logs below; only the isolation check, addresses
and results are in those logs.

| # | Test | Result |
|---|---|---|
| 1 to 7 | Same seven pilot tests as stage 1 | Pass, all seven (sender log below; tests 1 and 2 also on the receiver side) |
| Audit | `status_probe` audit log | Pass. 2 entries: `action_denied` with `approval: no`, then `action_allowed` with `approval: yes` (stage 1 had only the denial) |
| Audit | `read_file` audit log | Pass. `action_allowed` with `approval: yes`; out-of-scope `action_denied` with `approval: not asked` (no prompt shown) |

Hub log (25 lines) and both `station` audit logs (2 lines each) verified as
unbroken hash chains on the VM.

Limits: the same as stage 1 (scripted answers, codes carried with the files,
hub and `station` on one VM, a chain cannot show a cut-off tail). The
`error` value (a failing prompt) was not exercised here; automated tests cover
it. The audit entry records the answer typed, not who typed it.

SHA-256 of the evidence files (in `arbiter-gns3-lab`, outside the repo):

```text
62EE022314F6983C6F1CDD78E4F3151DF6FBE05B678EDAFE5FF4F55E801E1B58  receiver-pilot.serial.log
9E1A59F94097330A27304B06432153F70A41D834FDCB3EF5735E2CA6F47D02F3  sender-pilot.serial.log
0D7E33D28D1021440BF26B12C6F5B3514782FB9B2E62D818DDC3D2429019E277  receiver-seed-pilot.iso
0C853D678CBDF4CB740DDCA57713466E7AEE18452EF3E3E4A82644B71CE0B6A0  sender-seed-pilot.iso
```

### Rerun sender serial log (ARBTEST lines)

```text
ARBTEST Bootstrap sender pilot 5e24794d9f3e12dae3d291f64ddf12919be1c16b
ARBTEST imports ok, cryptography 51.0.1
ARBTEST sender address=192.0.2.11/24, IPv4 and IPv6 default routes absent
ARBTEST laptop join: Hub URL: wss://192.0.2.10:8765
ARBTEST laptop join: Hub safety code: ff:4b:f4:b7:1b:d7:b3:2d:4f:18
ARBTEST laptop join: shown code ff:4b:f4:b7:1b:d7:b3:2d:4f:18, other side said ff:4b:f4:b7:1b:d7:b3:2d:4f:18, match=True
ARBTEST laptop join: Compare with the code from the hub. Match? Type yes: Join request saved to /opt/arbiter-pilot/laptop/join-laptop.json
ARBTEST laptop join: Node key safety code: 74:79:08:50:02:d8:42:19:a5:53
ARBTEST laptop join: Carry the request to the hub's data folder and substitute the node's role for ROLE.
ARBTEST laptop join: arbiter approve-join data/join-laptop.json --role ROLE
ARBTEST laptop check-connection: OK. Hub TLS certificate SHA-256 fingerprint: ff:4b:f4:b7:1b:d7:b3:2d:4f:18:b5:10:4b:57:3a:cb:69:38:a7:0e:e8:54:f2:6e:a2:cc:d7:09:29:e4:ec:45
ARBTEST TEST 1 PASS enrollment: codes matched on both sides, check-connection OK
ARBTEST laptop: Connected as laptop. Sending to station.
ARBTEST laptop: /to NODE  /ai TEXT  /hs TEXT  /status  /do ACTION JSON  /quit
ARBTEST TEST 2 PASS chat both ways
ARBTEST laptop: [station -> laptop | chat] hello from station
ARBTEST laptop: [station -> laptop | result] denied: local operator declined approval
ARBTEST laptop: [station -> laptop | result] ready
ARBTEST TEST 3 PASS status_probe: declined -> refused, approved -> ready
ARBTEST laptop: [station -> laptop | result] ok: T16 pilot test folder line one
ARBTEST read_file in the test folder approved and returned the file
ARBTEST laptop: [station -> laptop | result] denied: path '/opt/arbiter-pilot/private/secret.txt' is outside read_roots
ARBTEST TEST 4 PASS out-of-scope read denied without a prompt
ARBTEST laptop: refused by hub: hub frozen (kill switch)
ARBTEST TEST 5 PASS kill switch: refused while frozen, delivered again after unkill
ARBTEST fake hub-tls: Hub TLS certificate saved to /opt/arbiter-pilot/fake-hub/hub-tls.crt
ARBTEST fake hub-tls: Hub TLS certificate SHA-256 fingerprint: 42:e9:b0:f2:d2:94:08:2f:93:fb:5c:1d:4b:97:19:66:d6:af:7e:44:78:dd:8f:9e:4f:ce:39:3a:52:5a:fc:c1
ARBTEST fake hub-tls: Copy hub-tls.crt to each node's data folder. Keep hub-tls.key on the hub.
ARBTEST wrong-pin check-connection: Error: TLS pin mismatch or certificate is invalid for this URL
ARBTEST TEST 6 PASS a node with a different pinned certificate refuses to connect
ARBTEST revoked check-connection: Error: node not enrolled or wrong node key
ARBTEST TEST 7 PASS remove-node plus hub restart locks the laptop out
ARBTEST laptop private key never left the laptop folder (not in the join request)
ARBTEST T16 PILOT SENDER PASS
```

### Rerun receiver serial log (ARBTEST lines, includes full hub and audit logs)

```text
ARBTEST Bootstrap receiver pilot 5e24794d9f3e12dae3d291f64ddf12919be1c16b
ARBTEST imports ok, cryptography 51.0.1
ARBTEST receiver address=192.0.2.10/24, IPv4 and IPv6 default routes absent
ARBTEST hub-key: Hub public key: 4023d1358d298992312b817424b153510e280433b960f3de360a7ebdb9b42a96
ARBTEST hub-key: Copy /opt/arbiter-pilot/hub/hub.pub to each node's data folder.
ARBTEST hub-tls: Hub TLS certificate saved to /opt/arbiter-pilot/hub/hub-tls.crt
ARBTEST hub-tls: Hub TLS certificate SHA-256 fingerprint: ff:4b:f4:b7:1b:d7:b3:2d:4f:18:b5:10:4b:57:3a:cb:69:38:a7:0e:e8:54:f2:6e:a2:cc:d7:09:29:e4:ec:45
ARBTEST hub-tls: Copy hub-tls.crt to each node's data folder. Keep hub-tls.key on the hub.
ARBTEST invite: Invite saved to /opt/arbiter-pilot/carry/invite.json
ARBTEST invite: Hub TLS certificate SHA-256 fingerprint: ff:4b:f4:b7:1b:d7:b3:2d:4f:18:b5:10:4b:57:3a:cb:69:38:a7:0e:e8:54:f2:6e:a2:cc:d7:09:29:e4:ec:45
ARBTEST invite: Hub safety code: ff:4b:f4:b7:1b:d7:b3:2d:4f:18
ARBTEST hub safety code ff:4b:f4:b7:1b:d7:b3:2d:4f:18
ARBTEST station join: Hub URL: wss://192.0.2.10:8765
ARBTEST station join: Hub safety code: ff:4b:f4:b7:1b:d7:b3:2d:4f:18
ARBTEST station join: shown code ff:4b:f4:b7:1b:d7:b3:2d:4f:18, other side said ff:4b:f4:b7:1b:d7:b3:2d:4f:18, match=True
ARBTEST station join: Compare with the code from the hub. Match? Type yes: Join request saved to /opt/arbiter-pilot/station/join-station.json
ARBTEST station join: Node key safety code: 7f:9b:6a:f0:26:ce:f4:e4:4d:23
ARBTEST station join: Carry the request to the hub's data folder and substitute the node's role for ROLE.
ARBTEST station join: arbiter approve-join data/join-station.json --role ROLE
ARBTEST station approve-join: Node: station
ARBTEST station approve-join: Role: station
ARBTEST station approve-join: Node key safety code: 7f:9b:6a:f0:26:ce:f4:e4:4d:23
ARBTEST station approve-join: shown code 7f:9b:6a:f0:26:ce:f4:e4:4d:23, other side said 7f:9b:6a:f0:26:ce:f4:e4:4d:23, match=True
ARBTEST station approve-join: Compare with the code from the node. Match? Type yes: Enrolled 'station' as 'station'. Restart the hub if it is running.
ARBTEST hub: Hub TLS certificate SHA-256 fingerprint: ff:4b:f4:b7:1b:d7:b3:2d:4f:18:b5:10:4b:57:3a:cb:69:38:a7:0e:e8:54:f2:6e:a2:cc:d7:09:29:e4:ec:45
ARBTEST hub: Hub on wss://192.0.2.10:8765  data: /opt/arbiter-pilot/hub  (Ctrl+C to stop)
ARBTEST station check-connection: OK. Hub TLS certificate SHA-256 fingerprint: ff:4b:f4:b7:1b:d7:b3:2d:4f:18:b5:10:4b:57:3a:cb:69:38:a7:0e:e8:54:f2:6e:a2:cc:d7:09:29:e4:ec:45
ARBTEST carrier request: invite 
ARBTEST carrier request: join 
ARBTEST approve-join: Node: laptop
ARBTEST approve-join: Role: operator
ARBTEST approve-join: Node key safety code: 74:79:08:50:02:d8:42:19:a5:53
ARBTEST approve-join: shown code 74:79:08:50:02:d8:42:19:a5:53, other side said 74:79:08:50:02:d8:42:19:a5:53, match=True
ARBTEST approve-join: Compare with the code from the node. Match? Type yes: Enrolled 'laptop' as 'operator'. Restart the hub if it is running.
ARBTEST TEST 1 hub side: laptop enrolled after the codes matched
ARBTEST hub: Hub stopped.
ARBTEST hub: Hub TLS certificate SHA-256 fingerprint: ff:4b:f4:b7:1b:d7:b3:2d:4f:18:b5:10:4b:57:3a:cb:69:38:a7:0e:e8:54:f2:6e:a2:cc:d7:09:29:e4:ec:45
ARBTEST hub: Hub on wss://192.0.2.10:8765  data: /opt/arbiter-pilot/hub  (Ctrl+C to stop)
ARBTEST hub restarted
ARBTEST station: Status probe audit: /opt/arbiter-pilot/station/status-probe-926c36e37f2245bfa112df320f8bd9c0.log.jsonl
ARBTEST station: Action audit: /opt/arbiter-pilot/station/actions-11c09041b46649958c0291eb54c4a827.log.jsonl
ARBTEST station: Connected as station. Sending to laptop.
ARBTEST station: /to NODE  /ai TEXT  /hs TEXT  /status  /do ACTION JSON  /quit
ARBTEST carrier request: expect chat
ARBTEST station: [laptop -> station | chat] hello from laptop
ARBTEST carrier request: expect prompt
ARBTEST station: ACTION REQUEST: status_probe
ARBTEST station: What will happen: Reply 'ready' to laptop in session pilot
ARBTEST station: Touches: nothing on disk or services
ARBTEST station: Can it be undone: yes
ARBTEST station: Policy: in scope
ARBTEST prompt: ACTION REQUEST: status_probe
ARBTEST prompt: What will happen: Reply 'ready' to laptop in session pilot
ARBTEST prompt: Touches: nothing on disk or services
ARBTEST prompt: Can it be undone: yes
ARBTEST prompt: Policy: in scope
ARBTEST prompt: Approve? type yes:
ARBTEST LOCAL APPROVAL status_probe: scripted answer no
ARBTEST carrier request: expect prompt
ARBTEST station: Approve? type yes: ACTION REQUEST: status_probe
ARBTEST station: What will happen: Reply 'ready' to laptop in session pilot
ARBTEST station: Touches: nothing on disk or services
ARBTEST station: Can it be undone: yes
ARBTEST station: Policy: in scope
ARBTEST prompt: ACTION REQUEST: status_probe
ARBTEST prompt: What will happen: Reply 'ready' to laptop in session pilot
ARBTEST prompt: Touches: nothing on disk or services
ARBTEST prompt: Can it be undone: yes
ARBTEST prompt: Policy: in scope
ARBTEST prompt: Approve? type yes:
ARBTEST LOCAL APPROVAL status_probe: scripted answer yes
ARBTEST carrier request: expect prompt
ARBTEST station: Approve? type yes: ACTION REQUEST: read_file
ARBTEST station: What will happen: Send the first 1200 bytes of /opt/arbiter-pilot/shared/notes.txt to laptop (session pilot)
ARBTEST station: Touches: /opt/arbiter-pilot/shared/notes.txt
ARBTEST station: Can it be undone: yes
ARBTEST station: Policy: in scope
ARBTEST prompt: ACTION REQUEST: read_file
ARBTEST prompt: What will happen: Send the first 1200 bytes of /opt/arbiter-pilot/shared/notes.txt to laptop (session pilot)
ARBTEST prompt: Touches: /opt/arbiter-pilot/shared/notes.txt
ARBTEST prompt: Can it be undone: yes
ARBTEST prompt: Policy: in scope
ARBTEST prompt: Approve? type yes:
ARBTEST LOCAL APPROVAL read_file: scripted answer yes
ARBTEST carrier request: kill 
ARBTEST kill: Hub frozen. All messages refused until: arbiter unkill  (/opt/arbiter-pilot/hub/KILL)
ARBTEST carrier request: unkill 
ARBTEST unkill: Hub unfrozen.
ARBTEST carrier request: expect chat
ARBTEST station: Approve? type yes:
ARBTEST station: [laptop -> station | chat] after unkill
ARBTEST carrier request: revoke 
ARBTEST remove-node: Removed 'laptop'. Restart the hub if it is running.
ARBTEST hub: Hub stopped.
ARBTEST hub: Hub TLS certificate SHA-256 fingerprint: ff:4b:f4:b7:1b:d7:b3:2d:4f:18:b5:10:4b:57:3a:cb:69:38:a7:0e:e8:54:f2:6e:a2:cc:d7:09:29:e4:ec:45
ARBTEST hub: Hub on wss://192.0.2.10:8765  data: /opt/arbiter-pilot/hub  (Ctrl+C to stop)
ARBTEST hub restarted
ARBTEST carrier request: done 
ARBTEST hub: Hub stopped.
ARBTEST HUB VERIFY OK hub.log.jsonl: 25 lines
ARBTEST STATION-ACTIONS VERIFY OK actions-11c09041b46649958c0291eb54c4a827.log.jsonl: 2 lines
ARBTEST STATION-STATUS VERIFY OK status-probe-926c36e37f2245bfa112df320f8bd9c0.log.jsonl: 2 lines
ARBTEST TEST 2 station side: each laptop message arrived exactly once; nothing arrived while frozen
ARBTEST AUDIT FIX PASS status_probe [('action_denied', 'no'), ('action_allowed', 'yes')]; actions [('action_allowed', 'yes'), ('action_denied', 'not asked')]
ARBTEST HUBLOG {"event": {"event": "hub_start", "host": "192.0.2.10", "port": 8765}, "hash": "34462bac1723273a731824818003b54cff5c86f696a9e2e7332090858577d79f", "prev": "0000000000000000000000000000000000000000000000000000000000000000", "seq": 1, "ts": "2026-12-12T03:11:08.445770Z"}
ARBTEST HUBLOG {"event": {"event": "connection_check", "node": "station"}, "hash": "a010482b6ffc1ff021dfdb2b3835ee23386c8b6f4fa079928177c407a84e57e3", "prev": "34462bac1723273a731824818003b54cff5c86f696a9e2e7332090858577d79f", "seq": 2, "ts": "2026-12-12T03:11:11.855046Z"}
ARBTEST HUBLOG {"event": {"event": "hub_stop"}, "hash": "bf150c2a54df158a308055fa5da655853f592ecb8ceca6dcc7fb72dd73a4899f", "prev": "a010482b6ffc1ff021dfdb2b3835ee23386c8b6f4fa079928177c407a84e57e3", "seq": 3, "ts": "2026-12-12T03:11:21.893892Z"}
ARBTEST HUBLOG {"event": {"event": "hub_start", "host": "192.0.2.10", "port": 8765}, "hash": "da55ccbd342daff0b6650a2e9ed50e13b0bc14e553c9f581421f73376b3e3dd1", "prev": "bf150c2a54df158a308055fa5da655853f592ecb8ceca6dcc7fb72dd73a4899f", "seq": 4, "ts": "2026-12-12T03:11:24.416377Z"}
ARBTEST HUBLOG {"event": {"event": "register", "node": "station", "role": "station"}, "hash": "491420fc6456b494c6d3614fd8e9ae3851f38e7a3ad408745741343ed0f355a7", "prev": "da55ccbd342daff0b6650a2e9ed50e13b0bc14e553c9f581421f73376b3e3dd1", "seq": 5, "ts": "2026-12-12T03:11:26.164374Z"}
ARBTEST HUBLOG {"event": {"event": "connection_check", "node": "laptop"}, "hash": "431b1743b2b4f4941c0c258e5cf50c89c7df4b36f89080f45761608d9eeea5c1", "prev": "491420fc6456b494c6d3614fd8e9ae3851f38e7a3ad408745741343ed0f355a7", "seq": 6, "ts": "2026-12-12T03:11:28.073241Z"}
ARBTEST HUBLOG {"event": {"event": "register", "node": "laptop", "role": "operator"}, "hash": "14d79232349853ec0ceb705445a935a58ab82e1e0b5435a1a7ccb7ad2b047a8d", "prev": "431b1743b2b4f4941c0c258e5cf50c89c7df4b36f89080f45761608d9eeea5c1", "seq": 7, "ts": "2026-12-12T03:11:30.301206Z"}
ARBTEST HUBLOG {"event": {"body_excerpt": "hello from laptop", "event": "routed", "from": "laptop", "id": "709ca53f-9720-4641-9eec-95d77d9d53a6", "intent": "say", "recipients": ["station"], "requires_ai": false, "session": "pilot", "to": "station", "type": "chat"}, "hash": "0b8571ea704c5c63fd135fd48b47e24e81420f012a908247366d7d54b049031b", "prev": "14d79232349853ec0ceb705445a935a58ab82e1e0b5435a1a7ccb7ad2b047a8d", "seq": 8, "ts": "2026-12-12T03:11:30.364955Z"}
ARBTEST HUBLOG {"event": {"body_excerpt": "hello from station", "event": "routed", "from": "station", "id": "7edcbe94-bc99-4594-8717-81c2a31cc3aa", "intent": "say", "recipients": ["laptop"], "requires_ai": false, "session": "default", "to": "laptop", "type": "chat"}, "hash": "98d3615a55054684caf289520b6566d04433008c1021489188bd0a4a7f7c55df", "prev": "0b8571ea704c5c63fd135fd48b47e24e81420f012a908247366d7d54b049031b", "seq": 9, "ts": "2026-12-12T03:11:30.438145Z"}
ARBTEST HUBLOG {"event": {"body_excerpt": "", "event": "routed", "from": "laptop", "id": "21a16dcf-3861-44ee-b2d6-48215b75002e", "intent": "status_probe", "recipients": ["station"], "requires_ai": false, "session": "pilot", "to": "station", "type": "status"}, "hash": "0170414b76762de6e0d8ac8eb278ff3a355bfc4a329fd4b5e4326c1cf2455087", "prev": "98d3615a55054684caf289520b6566d04433008c1021489188bd0a4a7f7c55df", "seq": 10, "ts": "2026-12-12T03:11:30.532364Z"}
ARBTEST HUBLOG {"event": {"body_excerpt": "denied: local operator declined approval", "event": "routed", "from": "station", "id": "0385ba8f-9b1d-42f4-96a1-f6bc8ed4bafa", "intent": "status_probe", "recipients": ["laptop"], "requires_ai": false, "session": "pilot", "to": "laptop", "type": "result"}, "hash": "8021cc78a681236dd7a309368207e42589a5d5148d5b269e60dd96ee8e865cb2", "prev": "0170414b76762de6e0d8ac8eb278ff3a355bfc4a329fd4b5e4326c1cf2455087", "seq": 11, "ts": "2026-12-12T03:11:30.747043Z"}
ARBTEST HUBLOG {"event": {"body_excerpt": "", "event": "routed", "from": "laptop", "id": "f30fad7b-c451-42ee-b5c8-1ae1c4ff5bd9", "intent": "status_probe", "recipients": ["station"], "requires_ai": false, "session": "pilot", "to": "station", "type": "status"}, "hash": "a8e62fa7a6361b47719b19728f9eb335d46ea4121a4c7e0f4d8bb20c2cfece73", "prev": "8021cc78a681236dd7a309368207e42589a5d5148d5b269e60dd96ee8e865cb2", "seq": 12, "ts": "2026-12-12T03:11:30.844489Z"}
ARBTEST HUBLOG {"event": {"body_excerpt": "ready", "event": "routed", "from": "station", "id": "09dbefaa-f89f-41c4-a100-fdb50858a2d5", "intent": "status_probe", "recipients": ["laptop"], "requires_ai": false, "session": "pilot", "to": "laptop", "type": "result"}, "hash": "e3e99c39326631dc54d3a4ba5c0b36c63ac8364f78874aed53a09af0ed1eca58", "prev": "a8e62fa7a6361b47719b19728f9eb335d46ea4121a4c7e0f4d8bb20c2cfece73", "seq": 13, "ts": "2026-12-12T03:11:31.094242Z"}
ARBTEST HUBLOG {"event": {"body_excerpt": "{\"path\": \"/opt/arbiter-pilot/shared/notes.txt\"}", "event": "routed", "from": "laptop", "id": "da666f34-db32-496a-b4fe-7d4475d9b6ec", "intent": "action:read_file", "recipients": ["station"], "requires_ai": false, "session": "pilot", "to": "station", "type": "task"}, "hash": "6eea14ca581441e54dbe58107d6758873a8059a5b31d39bfa776e277ed24693a", "prev": "e3e99c39326631dc54d3a4ba5c0b36c63ac8364f78874aed53a09af0ed1eca58", "seq": 14, "ts": "2026-12-12T03:11:31.193101Z"}
ARBTEST HUBLOG {"event": {"body_excerpt": "ok: T16 pilot test folder line one\n", "event": "routed", "from": "station", "id": "cee1f992-65d5-4a31-b3af-2e1047df836b", "intent": "action:read_file", "recipients": ["laptop"], "requires_ai": false, "session": "pilot", "to": "laptop", "type": "result"}, "hash": "6c3a05d67624fd5a7d1c53c5d4fa7968ee13bfdeab2f1de3a2609d1dc62b650a", "prev": "6eea14ca581441e54dbe58107d6758873a8059a5b31d39bfa776e277ed24693a", "seq": 15, "ts": "2026-12-12T03:11:31.450289Z"}
ARBTEST HUBLOG {"event": {"body_excerpt": "{\"path\": \"/opt/arbiter-pilot/private/secret.txt\"}", "event": "routed", "from": "laptop", "id": "687e3520-6967-45a1-999c-ff3981f2dc3f", "intent": "action:read_file", "recipients": ["station"], "requires_ai": false, "session": "pilot", "to": "station", "type": "task"}, "hash": "0dac52d014ffb89fba93409b15c4a9dd77a9d0ea953b128c672f2914784244e7", "prev": "6c3a05d67624fd5a7d1c53c5d4fa7968ee13bfdeab2f1de3a2609d1dc62b650a", "seq": 16, "ts": "2026-12-12T03:11:31.529497Z"}
ARBTEST HUBLOG {"event": {"body_excerpt": "denied: path '/opt/arbiter-pilot/private/secret.txt' is outside read_roots", "event": "routed", "from": "station", "id": "e8b56b32-2483-4229-9b77-7170d63b3ec3", "intent": "action:read_file", "recipients": ["laptop"], "requires_ai": false, "session": "pilot", "to": "laptop", "type": "result"}, "hash": "c2515e6aa363f826f0495304d8789a2a317d693615ab1ad3194e6800854c3854", "prev": "0dac52d014ffb89fba93409b15c4a9dd77a9d0ea953b128c672f2914784244e7", "seq": 17, "ts": "2026-12-12T03:11:31.614422Z"}
ARBTEST HUBLOG {"event": {"conn_node": "laptop", "event": "refused", "from": "laptop", "id": "1534a7ce-abb8-4a3b-9550-8fcf847caaf9", "reason": "hub frozen"}, "hash": "2c41022812f3df06509c265c14e2f4a2cabcb0154797a76d015f722f903fdb4f", "prev": "c2515e6aa363f826f0495304d8789a2a317d693615ab1ad3194e6800854c3854", "seq": 18, "ts": "2026-12-12T03:11:34.880605Z"}
ARBTEST HUBLOG {"event": {"body_excerpt": "after unkill", "event": "routed", "from": "laptop", "id": "0a0a8e1b-5d2a-4c0c-a788-85a4ac9018d6", "intent": "say", "recipients": ["station"], "requires_ai": false, "session": "pilot", "to": "station", "type": "chat"}, "hash": "5a6bb1941be0b7929a74c8910152c5f18f986b9d312db7f83baca4dc25d40ace", "prev": "2c41022812f3df06509c265c14e2f4a2cabcb0154797a76d015f722f903fdb4f", "seq": 19, "ts": "2026-12-12T03:11:37.194077Z"}
ARBTEST HUBLOG {"event": {"event": "disconnect", "node": "laptop"}, "hash": "8e96ff734beab4f59a6e2b144175fac81d4f613d89f1d26856dea1604f86a844", "prev": "5a6bb1941be0b7929a74c8910152c5f18f986b9d312db7f83baca4dc25d40ace", "seq": 20, "ts": "2026-12-12T03:11:37.288359Z"}
ARBTEST HUBLOG {"event": {"event": "disconnect", "node": "station"}, "hash": "d367928126f2b6f975cb19a79e19b78aab894562fcf73f6421e8573f0e663807", "prev": "8e96ff734beab4f59a6e2b144175fac81d4f613d89f1d26856dea1604f86a844", "seq": 21, "ts": "2026-12-12T03:11:42.582890Z"}
ARBTEST HUBLOG {"event": {"event": "hub_stop"}, "hash": "5d433cb86fde1db78321188556687f7c301cf0be6a3f52e9b8b5df2a18132473", "prev": "d367928126f2b6f975cb19a79e19b78aab894562fcf73f6421e8573f0e663807", "seq": 22, "ts": "2026-12-12T03:11:45.046879Z"}
ARBTEST HUBLOG {"event": {"event": "hub_start", "host": "192.0.2.10", "port": 8765}, "hash": "db817df473811699e520a289e9d9f32ce8682abca2be849a9e71b92a9c9ca574", "prev": "5d433cb86fde1db78321188556687f7c301cf0be6a3f52e9b8b5df2a18132473", "seq": 23, "ts": "2026-12-12T03:11:47.229723Z"}
ARBTEST HUBLOG {"event": {"conn_node": null, "event": "refused", "from": "laptop", "id": "74747db0-d0b4-4d86-9e87-3a92c943f7cf", "reason": "register: unknown node or bad signature"}, "hash": "67bdbf5495afdc8697ec32183413e4bdc3f32f509df1a9f5ea5d20d41b0e65d4", "prev": "db817df473811699e520a289e9d9f32ce8682abca2be849a9e71b92a9c9ca574", "seq": 24, "ts": "2026-12-12T03:11:49.071950Z"}
ARBTEST HUBLOG {"event": {"event": "hub_stop"}, "hash": "7f52d855f576cebcdb327737c0bd55145e82b0a3d8d08129a28f4ccaf9b234b2", "prev": "67bdbf5495afdc8697ec32183413e4bdc3f32f509df1a9f5ea5d20d41b0e65d4", "seq": 25, "ts": "2026-12-12T03:11:49.512009Z"}
ARBTEST STATION-ACTIONSLOG {"event": {"action": "read_file", "approval": "yes", "event": "action_allowed", "from": "laptop", "id": "da666f34-db32-496a-b4fe-7d4475d9b6ec", "path": "/opt/arbiter-pilot/shared/notes.txt", "session": "pilot", "to": "station"}, "hash": "905d952cbcc86b77793097cf55bdd836c1c04ba1a7de8eb426436275369e8832", "prev": "0000000000000000000000000000000000000000000000000000000000000000", "seq": 1, "ts": "2026-12-12T03:11:31.398220Z"}
ARBTEST STATION-ACTIONSLOG {"event": {"action": "read_file", "approval": "not asked", "event": "action_denied", "from": "laptop", "id": "687e3520-6967-45a1-999c-ff3981f2dc3f", "reason": "path '/opt/arbiter-pilot/private/secret.txt' is outside read_roots", "session": "pilot", "to": "station"}, "hash": "c04c41c3287034e76f9c9a0664c5cc917e353434a4dda3a6ea7e8f868d55e4a5", "prev": "905d952cbcc86b77793097cf55bdd836c1c04ba1a7de8eb426436275369e8832", "seq": 2, "ts": "2026-12-12T03:11:31.549888Z"}
ARBTEST STATION-STATUSLOG {"event": {"action": "status_probe", "approval": "no", "event": "action_denied", "from": "laptop", "id": "21a16dcf-3861-44ee-b2d6-48215b75002e", "reason": "local operator declined approval", "session": "pilot", "to": "station"}, "hash": "de91c778b1a15da68b94ebc5a5ff12d98617d23bd52d40e787d350bde67ed0c8", "prev": "0000000000000000000000000000000000000000000000000000000000000000", "seq": 1, "ts": "2026-12-12T03:11:30.717946Z"}
ARBTEST STATION-STATUSLOG {"event": {"action": "status_probe", "approval": "yes", "event": "action_allowed", "from": "laptop", "id": "f30fad7b-c451-42ee-b5c8-1ae1c4ff5bd9", "session": "pilot", "to": "station"}, "hash": "db614dee073a7fe92eada001439ecfe4f3eec899255759b23437f2200fc23e1c", "prev": "de91c778b1a15da68b94ebc5a5ff12d98617d23bd52d40e787d350bde67ed0c8", "seq": 2, "ts": "2026-12-12T03:11:31.042588Z"}
ARBTEST T16 PILOT RECEIVER PASS
```
