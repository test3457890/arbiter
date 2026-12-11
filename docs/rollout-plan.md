# Rollout plan

Arbiter is a lab prototype and proof of concept. It is not a production product and has not been security reviewed. Use it only on networks you own or are authorized to test.

**Goal:** a local hub that lets the owner's computers and AI agents pass short signed messages, with code-based policy and a human approving anything that changes a machine. Later goals: more machines, then friends who opt in, StudyGOAT tutoring, and two-PC Rescue Link.

## Built and verified

- Phases 0 and 1: hub, signed messages, store, offline queue, CLI chat, wake-on-message stub, kill switch, policy engine, hash-chained log, CI on Ubuntu and Windows.
- Two-node GNS3 functional test with no internet uplink (T11).
- `/status` policy and local approval, verified in GNS3 (recorded lab evidence in docs/stress-test.md): a denied role is refused with an audit entry, a declined approval is refused with an audit entry, and an approved request returns ready.
- T12: real actions `read_file` and `run_readonly_diag` are checked on the receiving node by local policy, protected paths and local approval, with every outcome in a hash-chained audit log. Proven by automated tests (`tests/test_actions.py`) and verified in GNS3 with no uplink (recorded lab evidence in docs/stress-test.md): policy denial, declined and approved prompts, protected keys file, hard-blocked path, link escape, fixed diagnostic, and `lab_scan` refused.

- T13: rogue node tests in `tests/test_rogue.py`, run in CI on Ubuntu and Windows. A registered rogue node or an outsider tries spoofing (wrong key, unknown node, stale register, forged or altered hub frames, replayed `registered` reply), replay (captured register, another node's message, an action request, after a hub restart, stale or future timestamps), flood (rate limit, honest traffic still delivered, action flood only ever prompts one at a time and runs nothing when declined, nothing stored while frozen) and out-of-scope requests (no role grant, unknown action, bad diagnostic, outside `read_roots`, hard-blocked path, indirect routing). Disabling any of the 14 controls these exercise makes a test fail (mutation check).

- T14: local stress runs at 2, 6, 12 and 20 nodes on one machine, also with clients dropped and reconnected mid-run. Zero acknowledged messages lost, hub log chain intact, no errors (recorded results in docs/stress-test.md). GNS3 runs with 10 to 20 nodes and 50 nodes are not run yet.

## In progress

- Nothing. Waiting at Gate A (D01, D02, D03) before T15.

## Planned, not built

Order of work. Each step waits for the one before it.

| Step | Item | Status |
|---|---|---|
| 1 | Finish T12 for real actions beyond `/status` | Built (automated tests and GNS3). `lab_scan` executor planned |
| 2 | T13 rogue node tests: spoof, replay, flood, out-of-scope requests | Built (automated tests) |
| 3 | T14 stress runs at 2, 6, 12 and 20 nodes | Built (local runs recorded). GNS3 and 50 nodes planned |
| 4 | T15 per-node Ed25519 keys, TLS, and guided enrollment for a new machine (D02, D03) | Planned |
| 5 | T16 pilot on the owner's own machines, on an isolated network, after T15 | Planned |
| 6 | T17 security review, with blockers resolved, before inviting friends to opt in | Planned |
| 7 | T18 StudyGOAT tutoring pilot, T19 two-PC Rescue Link pilot with local approval | Planned |

Where steps 7 sits relative to steps 5 and 6 is not decided yet.

## Known limits today

- Nodes share HMAC secrets, so the hub holds every key and could forge a message.
- No TLS, so lab traffic is readable on the wire.
- The keys file is stored in plain text.
- Policy and approval cover `/status`, `read_file` and `run_readonly_diag`. `lab_scan` has no client executor yet.
- File excerpts and diagnostic output travel over plain WebSocket until TLS (D03).
- Rate limit is per connection, so it resets when a node reconnects. Registration has no rate limit of its own, and register ids are still stored while the hub is frozen.
- `DEFENDER READY` unlocks `attack` tasks for the whole session, with no check of who said it or for how long.
- If a connection drops between the hub storing a message and the sender getting the ack, the sender sees a failure but the message is still delivered. A sender that retries can cause a duplicate.
- Ordinary chat deliveries have no client-side freshness or duplicate check (action requests do). The client's list of handled action ids is in memory, so a restart within 300 s resets it.

## Rules

- Nothing is marked built without a test or a recorded lab result.
- A human approves any action that changes a machine.
- Add features only when a real test shows the need.
