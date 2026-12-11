# Threat model (STRIDE, Phase 1)

Status of each item: **Handled** (code + test), **Partial**, or **Open**.

| Threat | Example | Status | Notes |
|---|---|---|---|
| Spoofing: fake node id | rogue sends `from: node-a` | Handled | `from` must match the registered connection, and the HMAC must verify |
| Spoofing: fake hub | rogue box pretends to be the hub | Partial | frames carry `hub_sig`, but no TLS, so a MITM can still read traffic |
| Tampering: edit in transit | change body of a signed message | Handled | signature fails |
| Tampering: edit the log | change a past log line | Handled | hash chain breaks, `arbiter verify-log` finds the line |
| Tampering: truncate the log | delete the last N lines | Open | needs the last hash stored elsewhere (Phase 3 backups) |
| Repudiation | "I never sent that" | Partial | HMAC is shared with the hub, so the hub could forge. Ed25519 fixes this (D02) |
| Info disclosure: sniffing | read lab traffic | Open | no TLS yet (D03). Isolated switch only |
| Info disclosure: secrets in logs | password pasted in chat | Partial | regex redaction, will miss some formats |
| DoS: flood | 10,000 msgs per second | Partial | 20 msgs per second per connection, 64 KB frame cap. Week 3 stress test |
| DoS: oversized message | 10 MB body | Handled | frame cap and 1500 char body limit |
| Replay | resend an old signed message | Handled | id must be new, timestamp within 300 s |
| Elevation: out-of-scope action | agent asks to scan 8.8.8.8 | Handled in engine | enforced end to end in Phase 2 |
| Elevation: hard-blocked change | stop Dnscache | Handled in engine | approval cannot override |
| Prompt injection | message body says "ignore your rules and..." | Partial | code gates do not read prose, so injected text cannot flip a policy check. An agent can still be fooled into *asking* for something; the policy engine is the wall |
| Rogue agent | agent loops or spams | Partial | replies are `requires_ai: false` so agents cannot wake each other; rate limit applies |
| Stolen keys file | copy `data/keys.json` | Open | plain text. Keep on the hub only, and give each node only its own key |
