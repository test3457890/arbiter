# Threat model (STRIDE, Phase 1)

Status of each item: **Handled** (code + test), **Partial**, or **Open**.

| Threat | Example | Status | Notes |
|---|---|---|---|
| Spoofing: fake node id | rogue sends `from: node-a` | Handled | `from` must match the registered connection, and the HMAC must verify. A wrong-key register does not kick the real node (tests/test_rogue.py) |
| Spoofing: fake hub | rogue box pretends to be the hub | Partial | frames carry `hub_sig` (also over `sender_role`), and the client checks the `registered` reply answers its own register (tests/test_rogue.py). No TLS, so a MITM can still read traffic |
| Tampering: edit in transit | change body of a signed message | Handled | signature fails (tests/test_rogue.py) |
| Tampering: edit the log | change a past log line | Handled | hash chain breaks, `arbiter verify-log` finds the line |
| Tampering: truncate the log | delete the last N lines | Open | needs the last hash stored elsewhere (Phase 3 backups) |
| Repudiation | "I never sent that" | Partial | HMAC is shared with the hub, so the hub could forge. Ed25519 fixes this (D02) |
| Info disclosure: sniffing | read lab traffic | Open | no TLS yet (D03). Isolated switch only |
| Info disclosure: secrets in logs | password pasted in chat | Partial | regex redaction, will miss some formats |
| DoS: flood | 10,000 msgs per second | Partial | 20 msgs per second per connection, 64 KB frame cap. Tests show the excess is refused and an honest node still gets through. The limit resets on reconnect and registration has no limit of its own. T14 local runs up to 20 nodes lost no acked message (docs/stress-test.md) |
| DoS: oversized message | 10 MB body | Handled | frame cap and 1500 char body limit |
| Replay | resend an old signed message | Handled | id must be new (kept in SQLite, so also after a hub restart), timestamp within 300 s (tests/test_rogue.py) |
| Elevation: out-of-scope action | agent asks to scan 8.8.8.8 | Handled in engine | `/status`, `read_file`, `run_readonly_diag` are gated on the receiving node by policy and approval (tests/test_actions.py). `lab_scan` has no client executor yet |
| Elevation: read secrets via `read_file` | ask for `data/keys.json` or a link to it | Partial | only under `read_roots` (empty by default), links and junctions resolved, UNC and data streams refused, node data, keys file (and its link target) and config protected (tests; link tests run on Linux CI only). Not covered: hard links to a protected file. Keys file, hard block and link escape also verified in GNS3 |
| Elevation: skip the prompt | sender sets `risk: none` | Handled | receiver uses its own `actions.yaml` risk (test) |
| Replay at the client | hub redelivers a request after a reconnect | Partial | client refuses a request id it already handled, and requests older than 300 s (tests). The id list is in memory, so a restart within 300 s resets it |
| Kill switch bypass | message queued before `arbiter kill` | Partial | frozen hub delivers nothing, queued included (test). A request already at a local prompt can still run if the operator approves it |
| Fake approval prompt | peer chat text with terminal escape codes | Handled | control characters are shown escaped (test) |
| Info disclosure: action output | file excerpt or diag output on the wire | Open | redacted and capped at 1500 chars, but no TLS yet (D03) |
| Elevation: hard-blocked change | stop Dnscache | Handled in engine | approval cannot override |
| Prompt injection | message body says "ignore your rules and..." | Partial | code gates do not read prose, so injected text cannot flip a policy check. An agent can still be fooled into *asking* for something; the policy engine is the wall |
| Rogue agent | agent loops or spams | Partial | replies are `requires_ai: false` so agents cannot wake each other; rate limit applies |
| Stolen keys file | copy `data/keys.json` | Open | plain text. Keep on the hub only, and give each node only its own key |
