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
- DONE  D01 License. Brett decided 2026-12-11: no license yet (all rights reserved). No LICENSE file until he chooses.
- DONE  D02 Ed25519 per-node keys instead of shared HMAC secrets. Approved by Brett 2026-12-11 (built in T15).
- DONE  D03 TLS for lab traffic. Approved by Brett 2026-12-11 (built in T15).

## Phase 2 (Week 2, in progress)
- DONE  Status probe checks client policy and writes every outcome to a hash-chained audit log
- DONE  T12 Policy enforced end to end on the client, approval prompts
  - DONE  `/status` policy and approval verified in GNS3. [Test results](docs/stress-test.md#two-node-gns3-status-approval-test)
  - DONE  `read_file` and `run_readonly_diag` gated by local policy, protected paths and approval. Proven by automated tests (`tests/test_actions.py`).
  - DONE  Real-action cases verified in GNS3. [Test results](docs/stress-test.md#two-node-gns3-real-action-test-t12)
  - DONE  `lab_scan` client executor: strictly read-only static inspection (SHA-256, size, magic, entropy, capped directory scan), gated by local policy, protected paths and approval, audited to hash-chained log. Proven by automated tests (`tests/test_lab_scan.py`).
- DONE  T13 Rogue node tests (spoof, replay, flood, out-of-scope requests). `tests/test_rogue.py`; disabling any of 14 hub and client controls makes a test fail.
- DONE  T14 simulate_clients.py stress run, 2 / 6 / 12 / 20 nodes, on one machine (localhost), with and without dropped clients. [Results](docs/stress-test.md#t14-local-stress-runs)
  - TODO  Stress run in GNS3 with 10 to 20 nodes, and at 50 nodes (planned, needs Brett's go-ahead for GNS3).
  - DONE  Chaos under load: hub restart mid-run with reconnect, malformed JSON frames, and oversized frames/bodies. Proven by automated tests (`tests/test_chaos.py`).

## Planned device rollout
- DONE  T15 Implement per-node Ed25519 keys and TLS (D02, D03), then provide guided setup for a new machine. Proven by automated tests and verified in GNS3 (T16 stage 1).
  - DONE  Per-node Ed25519 keys: each node signs with its own private key, the hub holds only public keys, hub frames signed with the hub's own key and addressed to one node. Proven by automated tests (`tests/test_keys.py`, `tests/test_auth.py`, `tests/test_cli.py`, updated hub and rogue tests).
  - DONE  TLS 1.3 with a pinned self-signed hub certificate, on by default; plain ws only on loopback. Proven by automated tests (`tests/test_tls.py`).
  - DONE  Guided enrollment: `invite`, `join`, `approve-join`, `check-connection`, with safety codes compared by a human on both sides. Proven by automated tests (`tests/test_enroll.py`).
  - DONE  GNS3 lab harness updated to the new keys, TLS and enrollment (`tools/gns3-pilot`), run in T16 stage 1.
- DOING T16 Pilot on the owner's own machines first, on an isolated network. Brett approved [the pilot plan](docs/owner-pilot.md) (Gate B) on 2026-12-11.
  - DONE  Stage 1: two isolated GNS3 VMs, all 7 pilot tests passed. [Results](docs/stress-test.md#t16-owner-pilot-stage-1-gns3-vms-2026-12-11)
  - DONE  Audit gap from stage 1 fixed: allowed `status_probe` requests are audited and every audit entry records the operator's answer (`approval`). Proven by automated tests (`tests/test_hub.py`, `tests/test_actions.py`, `tests/test_status_probe_audit.py`) and verified in GNS3 (stage 1 rerun). [Results](docs/stress-test.md#t16-stage-1-rerun-audit-fix-in-gns3-2026-12-11)
  - BLOCKED Stage 2: Brett's spare PCs on a separate switch. Needs the machine list, network, hub IP, backups, window and operators.
  - TODO  Stage 3: this PC and the other own machines, after stage 2.
- TODO  T17 Complete a security review and resolve blockers before inviting friends to opt in.

## Planned use cases
- TODO  T18 Pilot StudyGOAT tutoring with a learner's question and an agent reply.
- TODO  T19 Pilot two-PC Rescue Link with local approval on the PC receiving help.

## Standalone UI, Installer, Opensky, Clustering & Routing
- DONE  T20 Windows one-click installer/updater (`Install-Arbiter.cmd`, `START HERE Arbiter.bat`) preserving `data/`, `.venv/`, and local YAML configs.
- DONE  T21 Standalone loopback web control plane (`arbiter ui`, `src/arbiter/ui/`) with session token auth, approvals, verified audit feed, kill switch, and AI setup snippet (`tests/test_ui.py`).
- DONE  T22 Policy-gated, paced Opensky desktop adapter (`src/arbiter/client/opensky.py`, `opensky_action`) with app/hotkey blocks and mid-run `KILL` check (`tests/test_opensky.py`). Live desktop Opensky run pending hardware test.
- DONE  T23 GPU-aware hardware scoring, single Green Light primary election, failover (`src/arbiter/cluster.py`), and signed UDP LAN discovery beacon (`src/arbiter/discovery.py`) (`tests/test_cluster.py`, `tests/test_discovery.py`). Live two-PC switch test pending hardware.
- DONE  T24 Load shedding, 10% token-budget checkpoint handover (`src/arbiter/handover.py`), and evidence-based AI model capability router (`src/arbiter/router.py`) (`tests/test_handover.py`, `tests/test_router.py`).
- DONE  T25 Loopback-only synthetic communication-integrity teaching exercise (`src/arbiter/exercise.py`, `arbiter exercise` CLI, `tests/test_exercise.py`, `docs/communication-integrity-exercise.md`). Draft PR pending CI and cross-check.

## Reference orchestration
- DOING T26 Local Jarvis reference plan review; independent AI cross-check and CI required before merge.
