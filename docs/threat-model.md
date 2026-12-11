# Threat model (STRIDE, Phase 1)

Status of each item: **Handled** (code + test), **Partial**, or **Open**.

| Threat | Example | Status | Notes |
|---|---|---|---|
| Spoofing: fake node id | rogue sends `from: node-a` | Handled | `from` must match the registered connection, and the Ed25519 signature must verify against that node's enrolled public key. A wrong-key register does not kick the real node (tests/test_rogue.py) |
| Spoofing: fake hub | rogue box pretends to be the hub | Handled | TLS 1.3 authenticates the hub using a pinned self-signed certificate and a matching URL host (tests/test_tls.py). Clients also verify the separate Ed25519 hub signature, recipient ID, and registration reply reference (tests/test_rogue.py, tests/test_hub.py). Each node has one pin and replacement is manual, with no revocation mechanism. Anyone who can write the node's pinned `hub-tls.crt` and `hub.pub`, or set `ARBITER_HUB_CERT` / `ARBITER_HUB_KEY` for the node process, can replace the pins, so this holds only while the node machine itself is trusted |
| Tampering: edit in transit | change body of a signed message | Handled | signature fails (tests/test_rogue.py) |
| Tampering: edit the log | change a past log line | Handled | hash chain breaks, `arbiter verify-log` finds the line |
| Tampering: truncate the log | delete the last N lines | Open | needs the last hash stored elsewhere (Phase 3 backups) |
| Repudiation | "I never sent that" | Partial | Each node signs with its own Ed25519 key and the hub holds only public keys, so the hub cannot make a signature that verifies as a node's, and a stored envelope proves who signed it (tests/test_auth.py, tests/test_keys.py). Recipients do not yet check the sender's signature themselves; they trust the hub's signed frame. So whoever holds the hub identity key can still deliver a forged message to a node, even though it would not verify in the hub's store |
| Info disclosure: sniffing | read lab traffic | Handled (off loopback) | TLS 1.3 with a pinned self-signed hub certificate encrypts node-to-hub traffic (tests/test_tls.py). Plain WebSocket is allowed only on loopback: the CLI, the Hub class and the Node all refuse it for other addresses (tests/test_tls.py). Local processes on the same machine can still read loopback traffic when `--no-tls` is used |
| Info disclosure: secrets in logs | password pasted in chat | Partial | regex redaction, will miss some formats |
| DoS: flood | 10,000 msgs per second | Partial | 20 msgs per second per connection, 64 KB frame cap. Tests show the excess is refused and an honest node still gets through. The limit resets on reconnect and registration has no limit of its own. T14 local runs up to 20 nodes lost no acked message (docs/stress-test.md) |
| DoS: oversized message | 10 MB body | Handled | frame cap and 1500 char body limit |
| Replay | resend an old signed message | Handled | id must be new (kept in SQLite, so also after a hub restart), timestamp within 300 s (tests/test_rogue.py) |
| Elevation: out-of-scope action | agent asks to scan 8.8.8.8 | Handled in engine | `/status`, `read_file`, `run_readonly_diag` are gated on the receiving node by policy and approval (tests/test_actions.py). `lab_scan` has no client executor yet |
| Elevation: read secrets via `read_file` | ask for a node private key or a link to it | Partial | Reads are limited to configured roots. The gate resolves links and junctions, refuses UNC paths and data streams, and protects the data folder, node private key, hub identity key, `keys.json`, TLS key and certificate, and config, including their link targets (tests/test_actions.py; link tests run on Linux CI only). Keys file, hard block and link escape were also verified in GNS3 before T15. Hard links to protected files can bypass the path checks |
| Elevation: skip the prompt | sender sets `risk: none` | Handled | receiver uses its own `actions.yaml` risk (test) |
| Replay at the client | hub redelivers a request after a reconnect | Partial | client refuses a request id it already handled, and requests older than 300 s (tests). The id list is in memory, so a restart within 300 s resets it |
| Kill switch bypass | message queued before `arbiter kill` | Partial | frozen hub delivers nothing, queued included (test). A request already at a local prompt can still run if the operator approves it |
| Fake approval prompt | peer chat text with terminal escape codes | Handled | control characters are shown escaped (test) |
| Info disclosure: action output | file excerpt or diag output on the wire | Handled | Redacted, capped at 1500 chars, and encrypted in transit with TLS 1.3 using a pinned self-signed hub certificate. The hub still reads and stores these messages |
| Elevation: hard-blocked change | stop Dnscache | Handled in engine | approval cannot override |
| Prompt injection | message body says "ignore your rules and..." | Partial | code gates do not read prose, so injected text cannot flip a policy check. An agent can still be fooled into *asking* for something; the policy engine is the wall |
| Rogue agent | agent loops or spams | Partial | replies are `requires_ai: false` so agents cannot wake each other; rate limit applies |
| Stolen keys file | copy a node or hub private key | Open | The hub's `data/keys.json` contains only public keys and roles. The node and hub signing keys and the hub TLS key are plain files protected only by filesystem permissions. The public TLS certificate pin also relies on filesystem permissions for integrity |
