# Security

**Status: NOT REVIEWED.** This is a student prototype. Do not run it on a network you
do not control.

## Known gaps (Phase 1)

- **No TLS.** Traffic is plain WebSocket. Anyone on the wire can read it. Messages are
  signed (tamper is detected), not encrypted. Use only on an isolated lab switch.
- **Shared-secret signing (HMAC).** The hub knows every node key. A stolen hub means
  every node can be impersonated. Ed25519 per-node keys are a later task.
- **Keys file.** `data/keys.json` is plain text. Keep it out of git (it is ignored).
- **Log truncation.** The hash chain catches edits and deletions in the middle. It cannot
  catch a deleted tail or a full rewrite unless the last hash is copied somewhere else.
- **Hub binds 127.0.0.1 by default.** Binding to a lab IP prints a warning.
- **Action output is not encrypted.** `read_file` excerpts and diagnostic output
  are redacted and capped, but travel over plain WebSocket until TLS (D03).

Full list: [docs/threat-model.md](docs/threat-model.md).

## Reporting

Personal project. Open a private issue or contact the owner directly. Do not post
working exploits publicly.
