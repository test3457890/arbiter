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
- DOING T12 Policy enforced end to end on the client, approval prompts
  - DONE  `/status` policy and approval verified in GNS3. [Test results](docs/stress-test.md#two-node-gns3-status-approval-test)
- TODO  T13 Rogue node tests (spoof, replay, flood, out-of-scope requests)
- TODO  T14 simulate_clients.py stress run, 2 / 6 / 12 / 20 nodes
