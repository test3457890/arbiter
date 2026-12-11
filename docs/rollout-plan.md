# Rollout plan

Arbiter is a lab prototype and proof of concept. It is not a production product and has not been security reviewed. Use it only on networks you own or are authorized to test.

**Goal:** a local hub that lets the owner's computers and AI agents pass short signed messages, with code-based policy and a human approving anything that changes a machine. Later goals: more machines, then friends who opt in, StudyGOAT tutoring, and two-PC Rescue Link.

## Built and verified

- Phases 0 and 1: hub, signed messages, store, offline queue, CLI chat, wake-on-message stub, kill switch, policy engine, hash-chained log, CI on Ubuntu and Windows.
- Two-node GNS3 functional test with no internet uplink (T11).
- `/status` policy and local approval, verified in GNS3 (recorded lab evidence in docs/stress-test.md): a denied role is refused with an audit entry, a declined approval is refused with an audit entry, and an approved request returns ready.
- T12: real actions `read_file` and `run_readonly_diag` are checked on the receiving node by local policy, protected paths and local approval, with every outcome in a hash-chained audit log. Proven by automated tests (`tests/test_actions.py`) and verified in GNS3 with no uplink (recorded lab evidence in docs/stress-test.md): policy denial, declined and approved prompts, protected keys file, hard-blocked path, link escape, fixed diagnostic, and `lab_scan` refused.

## In progress

- Nothing. T13 is next.

## Planned, not built

Order of work. Each step waits for the one before it.

| Step | Item | Status |
|---|---|---|
| 1 | Finish T12 for real actions beyond `/status` | Built (automated tests and GNS3). `lab_scan` executor planned |
| 2 | T13 rogue node tests: spoof, replay, flood, out-of-scope requests | Planned |
| 3 | T14 stress runs at 2, 6, 12 and 20 nodes | Planned |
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

## Rules

- Nothing is marked built without a test or a recorded lab result.
- A human approves any action that changes a machine.
- Add features only when a real test shows the need.
