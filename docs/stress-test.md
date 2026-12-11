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
