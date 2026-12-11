# Stress test plan

Tool: `tools/simulate_clients.py` (basic version exists now).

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
