# Roadmap

| Phase | What | Status |
|---|---|---|
| 0 | Scaffold, docs, schema, configs, policy engine, log chain, CI | Built |
| 1 | Hub + client on localhost, signed messages, store, CLI chat, wake stub | Built |
| 2 | Client policy and approval, rogue-node tests, stress runs | In progress. `/status` policy and approval [verified in GNS3](stress-test.md#two-node-gns3-status-approval-test). `read_file` and `run_readonly_diag` gated on the client, proven by automated tests and [verified in GNS3](stress-test.md#two-node-gns3-real-action-test-t12). Rogue-node tests (spoof, replay, flood, out of scope) built as automated tests. [Local stress runs](stress-test.md#t14-local-stress-runs) at 2, 6, 12 and 20 nodes passed with no lost messages; GNS3 and 50-node runs planned. |
| 3 | Compressor in the message path, rolling summary, usage meter, 3-place backups | Planned |
| 4 | Ollama dispatcher (router, summarizer, second reviewer), 50-case test set | Planned |
| 5 | Cloud AI adapters, purple-lab mode, StudyGOAT and Rescue Link pilots | Planned |

## Week plan

1. Hub + 2 GNS3 nodes, short JSON, wake-on-message.
2. Scope file, allowlist, approval prompt. Try to break it from a rogue node.
3. 10 to 20 GNS3 nodes, stress test.
4. Pilot on the owner's machines first, on an isolated switch or VLAN, once the [device rollout prerequisites](#device-rollout) are met.

## Device rollout
Full plan with built and not-built status: [rollout plan](rollout-plan.md).

Before connecting real hardware, complete T15 in [TASKS.md](../TASKS.md).
That covers per-node Ed25519 keys, TLS, and guided enrollment. Each node keeps
its own private key.

| Milestone | Status |
|---|---|
| Give each node its own Ed25519 signing key (D02) and use TLS for lab traffic (D03). | Built (automated tests): Ed25519 keys and TLS 1.3 with a pinned hub certificate. Verified in GNS3 (T16 stage 1) |
| Provide a guided setup for enrolling a new machine and confirming it can connect. | Built (automated tests): `invite`, `join`, `approve-join`, `check-connection`. Verified in GNS3 (T16 stage 1) |
| Try the hardened setup on the owner's machines first. | In progress. [Pilot plan](owner-pilot.md) approved; stage 1 on GNS3 VMs passed. Audit gap it found fixed (automated tests, verified in a GNS3 rerun). Real machines planned |
| Complete a security review and resolve its blockers before inviting friends to opt in. | Planned |

## Later use cases

| Use case | Status |
|---|---|
| StudyGOAT tutoring. Send a learner's question to a tutor agent and return a short explanation. | Planned |
| Two-PC Rescue Link. Use a second PC to help diagnose a problem on the first, with approval on the PC receiving help. | Planned |

Add features only when a real test shows the need.
