# Roadmap

| Phase | What | Status |
|---|---|---|
| 0 | Scaffold, docs, schema, configs, policy engine, log chain, CI | Built |
| 1 | Hub + client on localhost, signed messages, store, CLI chat, wake stub | Built |
| 2 | Policy end to end, approval prompts, rogue-node tests, stress runs | Next |
| 3 | Compressor in the message path, rolling summary, usage meter, 3-place backups | Later |
| 4 | Ollama dispatcher (router, summarizer, second reviewer), 50-case test set | Later |
| 5 | Cloud AI adapters, purple-lab mode, StudyGOAT and Rescue Link stubs | Later |

## Week plan

1. Hub + 2 GNS3 nodes, short JSON, wake-on-message.
2. Scope file, allowlist, approval prompt. Try to break it from a rogue node.
3. 10 to 20 GNS3 nodes, stress test.
4. Real hardware on an isolated switch or VLAN.

## Before real hardware

- Ed25519 per-node keys (D02)
- TLS (D03)
- Each node gets only its own key, not the whole keys file

Add features only when a real test shows the need.
