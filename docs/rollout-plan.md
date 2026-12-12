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

- T15 part 1 (D02, approved 2026-12-11): per-node Ed25519 keys. Each node signs with its own private key, kept only in its own data folder. The hub stores only public keys and roles and signs its frames with its own key, and each frame names the one node it is for. Proven by automated tests; disabling any of 10 key controls makes a test fail (mutation check). Verified in GNS3 in T16 stage 1.

- T15 part 2 (D03, approved 2026-12-11): TLS 1.3 by default. The hub makes a self-signed certificate; each node trusts only that pinned certificate and checks the hub's name. Plain WebSocket is refused for anything but loopback, by the CLI, the hub and the node. Proven by automated tests; disabling any of 9 TLS controls makes a test fail (mutation check). Verified in GNS3 in T16 stage 1.

- T15 part 3: guided enrollment. `invite` on the hub writes a public, signed invite; `join` on the new machine checks it, pins the hub, makes the node's own key and writes a signed join request; `approve-join` on the hub enrolls the key. A person compares a safety code on each side. `check-connection` tests TLS and registration without taking over a live session, and respects the kill switch. Proven by automated tests (`tests/test_enroll.py`); disabling any of 16 enrollment controls makes a test fail (mutation check). Verified in GNS3 in T16 stage 1; not yet run on a real machine.

- T16 stage 1 (Gate B approved by Brett 2026-12-11): the owner pilot run on two isolated GNS3 VMs. Enrollment with matching safety codes, chat both ways, `status_probe` with local approval, out-of-scope denial, kill switch, wrong pin and revoke all passed (recorded lab evidence in docs/stress-test.md).

- Audit gap fix after T16 stage 1: every `status_probe` request is now audited, allowed or denied (before, an approved probe wrote nothing), and every `status_probe` and action audit entry records the local operator's answer in an `approval` field (`yes`, `no`, `not asked`, or `error` when the prompt itself fails, which now denies the request with an audit entry instead of dropping it). Proven by automated tests (`tests/test_hub.py`, `tests/test_actions.py`, `tests/test_status_probe_audit.py`); disabling any of 13 audit controls makes a test fail (mutation check). Verified in GNS3 in a rerun of stage 1 on the same isolated VMs (recorded lab evidence in docs/stress-test.md).

## Waiting for Brett

- T16 stage 2: the list of spare PCs (name, OS), the isolated switch and hub IP, backups, a time window, and who answers prompts at each receiving machine. No real machine is touched before that.
- D01 license: Brett chose no license yet (2026-12-11). No LICENSE file is added.

## Planned, not built

Order of work. Each step waits for the one before it.

| Step | Item | Status |
|---|---|---|
| 1 | Finish T12 for real actions beyond `/status` | Built (automated tests and GNS3). `lab_scan` executor planned |
| 2 | T13 rogue node tests: spoof, replay, flood, out-of-scope requests | Built (automated tests) |
| 3 | T14 stress runs at 2, 6, 12 and 20 nodes | Built (local runs recorded). GNS3 and 50 nodes planned |
| 4 | T15 per-node Ed25519 keys, TLS, and guided enrollment for a new machine (D02, D03) | Built (automated tests, and GNS3 in T16 stage 1) |
| 5 | T16 pilot on the owner's own machines, on an isolated network, after T15 | In progress. Stage 1 (GNS3 VMs) passed. Stages 2 and 3 (real machines) planned, waiting for Brett's machine list |
| 6 | T17 security review, with blockers resolved, before inviting friends to opt in | Planned |
| 7 | T18 StudyGOAT tutoring pilot, T19 two-PC Rescue Link pilot with local approval | Planned |

Where steps 7 sits relative to steps 5 and 6 is not decided yet.

## Known limits today

- Recipients trust the hub's signed frame and do not check the sender's own Ed25519 signature, so whoever holds the hub identity key could still hand a node a forged message (it would not verify in the hub's store).
- Hub frames carry no timestamp and chat deliveries have no duplicate check. TLS now stops an outsider on the wire from capturing and replaying frames, but a hub (or anyone with the hub identity key) could resend an old frame.
- The TLS certificate is self-signed and pinned by hand on each node: no revocation, one certificate per hub, and anyone who can write a node's pin files (or its `ARBITER_HUB_CERT` / `ARBITER_HUB_KEY` variables) can repoint it.
- A hash-chained audit log cannot show that its tail was cut off. The audit entry records the answer typed at the prompt (`yes` or `no`), not who typed it.
- Enrollment: invites do not expire and a join request is not tied to one hub; the person comparing safety codes is the real check. `join --force` replaces a node key with no backup. If an enrollment edit crashes, `data/keys.lock` stays behind and must be removed by hand. Any enrolled node can add `connection_check` entries to the hub log without a rate limit.
- `remove-node` takes effect at the next hub restart; a removed node that is already connected stays connected until then.
- Node private keys and the hub identity key are plain hex files, protected only by file permissions. Changing enrollment needs a hub restart. There is no key revocation list beyond `remove-node`.
- Policy and approval cover `/status`, `read_file` and `run_readonly_diag`. `lab_scan` has no client executor yet.
- Rate limit is per connection, so it resets when a node reconnects. Registration has no rate limit of its own, and register ids are still stored while the hub is frozen.
- `DEFENDER READY` unlocks `attack` tasks for the whole session, with no check of who said it or for how long.
- If a connection drops between the hub storing a message and the sender getting the ack, the sender sees a failure but the message is still delivered. A sender that retries can cause a duplicate.
- Ordinary chat deliveries have no client-side freshness or duplicate check (action requests do). The client's list of handled action ids is in memory, so a restart within 300 s resets it.

## Rules

- Nothing is marked built without a test or a recorded lab result.
- A human approves any action that changes a machine.
- Add features only when a real test shows the need.
