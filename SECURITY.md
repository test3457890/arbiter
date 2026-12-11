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

## TLS transport

- The hub uses TLS 1.3 and binds `127.0.0.1` by default. TLS encrypts messages,
  including file excerpts and diagnostic output, between each node and the hub.
- Nodes trust one self-signed hub certificate and check the URL host against
  the certificate's subject alternative names. Distribute `data/hub-tls.crt`
  over a trusted channel and compare its SHA-256 fingerprint. Keep the
  unencrypted PEM private key, `data/hub-tls.key`, on the hub. Filesystem
  permissions protect the key and prevent unauthorized changes to the pin.
- An explicit `--no-tls` hub and `ws://` node URL allow plaintext on loopback only.

## Known gaps (Phase 1)

- **Certificate replacement is manual.** Each node has one hub certificate and
  there is no revocation mechanism. If the TLS key is compromised or the certificate
  expires, generate a replacement pair, restart the hub, and replace the pin on
  every node.
- **TLS ends at the hub.** The hub reads and stores messages. On-disk contents
  depend on filesystem access controls.
- **Log truncation.** The hash chain catches edits and deletions in the middle. It cannot
  catch a deleted tail or a full rewrite unless the last hash is copied somewhere else.

Full list: [docs/threat-model.md](docs/threat-model.md).

## Reporting

Personal project. Open a private issue or contact the owner directly. Do not post
working exploits publicly.
