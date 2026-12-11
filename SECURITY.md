# Security

**Status: NOT REVIEWED.** This is a student prototype. Do not run it on a network you
do not control.

## Signing keys

- Each node keeps its Ed25519 private key in `data/node-keys/NODE.key` and
  pins the hub public key in `data/hub.pub`. Copy that public file over a
  trusted channel. The hub stores node public keys and roles in `data/keys.json`.
- The hub signs its own frames with `data/hub-identity.key`. Anyone holding
  this private key can forge hub frames. The hub's key cannot sign envelopes
  that verify against an enrolled node's public key.
- Private keys are plain hex on disk, protected by filesystem permissions.
  Arbiter attempts mode `0600` on private files. Windows access is controlled
  by the folder's ACLs. Keep runtime data out of git.

## Known gaps (Phase 1)

- **No TLS.** Traffic is plain WebSocket. Anyone on the wire can read it. Messages are
  signed (tamper is detected), not encrypted. Use only on an isolated lab switch.
- **Log truncation.** The hash chain catches edits and deletions in the middle. It cannot
  catch a deleted tail or a full rewrite unless the last hash is copied somewhere else.
- **Hub binds 127.0.0.1 by default.** Binding to a lab IP prints a warning.
- **Action output is not encrypted.** `read_file` excerpts and diagnostic output
  are redacted and capped, but travel over plain WebSocket until TLS (D03).

Full list: [docs/threat-model.md](docs/threat-model.md).

## Reporting

Personal project. Open a private issue or contact the owner directly. Do not post
working exploits publicly.
