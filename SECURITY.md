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

## Enrollment safety codes

Compare each displayed code with the one printed directly by the machine that
created the invite or join request. This comparison, done by a person, is what
catches a file swapped in transit. The signatures alone do not: an invite is
signed by the key of the certificate it carries, and a join request by the key
it carries, so an attacker who replaces the whole file can re-sign it. The
signatures only show that the file was not edited after it was made.
The codes are the first 10 bytes (80 bits) of the SHA-256 fingerprint, so
making a different certificate or key with the same code is not practical.
Invites do not expire, and a join request is not tied to one hub.
A compromised hub or node can generate its own files and codes or
change its local keys and pins. Keep every private key on its originating machine.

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
