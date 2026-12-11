# Tasks

Status: TODO / DOING / DONE / BLOCKED. One line each.

## Phase 0
- DONE  T01 Repo scaffold, docs, example configs, JSON schema
- DONE  T02 Policy engine (scope, allowlist, hard blocks) + tests
- DONE  T03 Hash-chained JSONL log + redaction + tests
- DONE  T04 Output compressor + tests
- DONE  T05 CI workflow (ruff + pytest, Windows and Ubuntu)

## Phase 1 (Week 1)
- DONE  T06 Hub over WebSocket, SQLite store, offline queue
- DONE  T07 HMAC-signed envelopes, replay window, spoof check
- DONE  T08 CLI chat between two local clients
- DONE  T09 Wake-on-message stub agent
- DONE  T10 Kill switch (file flag)
- DONE  T11 Run the hub and two nodes in GNS3 with no uplink. [Test results](docs/stress-test.md#two-node-gns3-functional-test)

## Decisions for Brett
- TODO  D01 License. Proposal: MIT (simple, compatible with all current deps).
- TODO  D02 Ed25519 per-node keys instead of shared HMAC secrets (before real hardware).
- TODO  D03 TLS for lab traffic (before real hardware).

## Phase 2 (Week 2, in progress)
- DONE  Status probe checks client policy and writes denials to a hash-chained audit log
- DONE  T12 Policy enforced end to end on the client, approval prompts
  - DONE  `/status` policy and approval verified in GNS3. [Test results](docs/stress-test.md#two-node-gns3-status-approval-test)
  - DONE  `read_file` and `run_readonly_diag` gated by local policy, protected paths and approval. Proven by automated tests (`tests/test_actions.py`).
  - DONE  Real-action cases verified in GNS3. [Test results](docs/stress-test.md#two-node-gns3-real-action-test-t12)
  - TODO  `lab_scan` client executor (planned, denied as not available until then).
- DONE  T13 Rogue node tests (spoof, replay, flood, out-of-scope requests). `tests/test_rogue.py`; disabling any of 14 hub and client controls makes a test fail.
- DONE  T14 simulate_clients.py stress run, 2 / 6 / 12 / 20 nodes, on one machine (localhost), with and without dropped clients. [Results](docs/stress-test.md#t14-local-stress-runs)
  - TODO  Stress run in GNS3 with 10 to 20 nodes, and at 50 nodes (planned, needs Brett's go-ahead for GNS3).
  - TODO  Chaos under load: hub restart mid-run, malformed and oversized messages.

## Planned device rollout
- TODO  T15 Implement per-node Ed25519 keys and TLS (D02, D03), then provide guided setup for a new machine.
- TODO  T16 After T15 is complete, pilot on the owner's own machines first, on an isolated network.
- TODO  T17 Complete a security review and resolve blockers before inviting friends to opt in.

## Planned use cases
- TODO  T18 Pilot StudyGOAT tutoring with a learner's question and an agent reply.
- TODO  T19 Pilot two-PC Rescue Link with local approval on the PC receiving help.
