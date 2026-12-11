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

| Check | Observed result |
|---|---|
| `/status` from the authorized `operator` role | `ready` |
| `/status` from the unauthorized `guest` role | `denied: role 'guest' may not use 'status_probe'` |
| Receiver audit log | One `action_denied` entry for `status_probe`, attributed to `denied-sender` |
| `arbiter verify-log` on the receiver audit log | Passed for the one-entry hash chain |

The receiver stalled during its first boot. Both VMs were restored and
snapshotted before the successful retry. Both were stopped after verification.
