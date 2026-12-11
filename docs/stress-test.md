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

The following event payloads came from the original JSONL logs, recovered by
replaying the filesystem journal on a copy of the stopped receiver's disk.
For each denial, the hub's `routed` event is followed by the receiver's
`action_denied` event. The last event is the hub's `routed` record for the
approved request.

```jsonl
{"body_excerpt":"","event":"routed","from":"denied-sender","id":"d594626f-1af4-4662-a4da-ff49d7924753","intent":"status_probe","recipients":["receiver"],"requires_ai":false,"session":"policy-deny","to":"receiver","type":"status"}
{"action":"status_probe","event":"action_denied","from":"denied-sender","id":"d594626f-1af4-4662-a4da-ff49d7924753","reason":"role 'guest' may not use 'status_probe'","session":"policy-deny","to":"receiver"}
{"body_excerpt":"","event":"routed","from":"allowed-sender","id":"df7adff5-b00e-42ed-93a8-4bfe5f3cf8d0","intent":"status_probe","recipients":["receiver"],"requires_ai":false,"session":"approval-decline","to":"receiver","type":"status"}
{"action":"status_probe","event":"action_denied","from":"allowed-sender","id":"df7adff5-b00e-42ed-93a8-4bfe5f3cf8d0","reason":"local operator declined approval","session":"approval-decline","to":"receiver"}
{"body_excerpt":"","event":"routed","from":"allowed-sender","id":"0091e22d-786d-4308-b9d2-9d5c90646335","intent":"status_probe","recipients":["receiver"],"requires_ai":false,"session":"approval-accept","to":"receiver","type":"status"}
```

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

The receiver disconnect and hub shutdown added these two records.

```jsonl
{"event": {"event": "disconnect", "node": "receiver"}, "hash": "50afa2714a3a27cbaf5aa4e848bf98677936b69004c3c1b43b30ef4af9c22997", "prev": "a4849863c60b53048a2e8df0273a8721be0663878da1b23eaf15acbf1f45b29e", "seq": 15, "ts": "2026-12-11T20:54:25.549041Z"}
{"event": {"event": "hub_stop"}, "hash": "6db3c7ecd06f4cc4f914421920eb234d12b50845f1f3ca2d6ddaf0f0380a61a7", "prev": "50afa2714a3a27cbaf5aa4e848bf98677936b69004c3c1b43b30ef4af9c22997", "seq": 16, "ts": "2026-12-11T20:54:25.762306Z"}
```
