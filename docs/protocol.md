# Protocol

Schema: [schemas/message.schema.json](../schemas/message.schema.json).
Code: `src/arbiter/protocol.py`.

## Transport

The default transport is WebSocket over TLS 1.3 (`wss://127.0.0.1:8765`).
Each node trusts one self-signed hub certificate, pinned in `data/hub-tls.crt`
or at the path in `ARBITER_HUB_CERT`. The node checks the certificate against
the pin and matches the DNS name or IP in the URL against the certificate's
subject alternative names before sending a registration. System CA roots are
outside this trust store. Nodes still sign envelopes, and the hub still signs
its frames with its separate Ed25519 key.

Plain WebSocket (`ws://`) is available only on loopback with `arbiter hub --no-tls`
and an explicit `ws://` client URL.

## Enrollment files

Owners carry two version 1 JSON files between machines. Both contain a
`version`, a UTC `created_at` timestamp, and a `signature`.

| File | Other fields |
|---|---|
| `invite.json` | `hub_url` (wss), `hub_public` (Ed25519 hex), `tls_cert` (PEM), `tls_fingerprint` (SHA-256 of the certificate DER) |
| `join-NODE.json` | `node`, `node_public` (Ed25519 hex), `key_fingerprint` (SHA-256 of the raw public key) |

Fingerprints use colon-separated hex bytes. A safety code displays the first
10 bytes (80 bits). The invite signature uses the hub TLS key and ECDSA with SHA-256,
encoded in hex. The join request uses the node's Ed25519 signature in the
`ed25519:HEX` format. Each signature covers sorted, compact UTF-8 JSON with
the `signature` field omitted, prefixed with its ASCII context string and a
NUL byte. The context strings are `Arbiter hub invite v1` and
`Arbiter node join request v1`. The files contain public material only.

## Envelope (client to hub)

```json
{
  "id": "uuid4",
  "ts": "2026-12-20T15:04:05.123456Z",
  "from": "node-a",
  "to": "node-b | role:defender | broadcast | hub",
  "session": "lab1",
  "type": "chat | task | result | status | handshake | approval_request | approval | error",
  "intent": "short verb phrase",
  "body": "max 1500 chars",
  "attachments": [{"name": "", "sha256": "", "bytes": 0, "stored_at": ""}],
  "summary_ref": null,
  "reply_to": null,
  "requires_ai": false,
  "risk": "none | low | high",
  "sig": "ed25519:HEX"
}
```

- `reply_to` is new (not in the master prompt). It links a result to its request.
- Node ids: lowercase letters, digits, dashes, max 63 chars.
- The sending node signs the canonical JSON of every field except `sig`
  (sorted keys, no spaces, UTF-8) with its Ed25519 private key. The hub verifies
  the signature with the public key enrolled for the sender. The wire format is
  `ed25519:` followed by the 64-byte signature in hex.

## Frames (hub to client)

```json
{"kind": "registered | ack | deliver | error", "node": "node-b",
 "ref": "envelope id or null", "info": "short text",
 "envelope": {...} or null, "hub_sig": "ed25519:HEX"}
```

The hub signs the canonical JSON of every field except `hub_sig` with its
own Ed25519 private key. Each node verifies with the hub public key pinned in
`data/hub.pub` (or supplied as `ARBITER_HUB_KEY`). The signed `node` field is
the intended recipient's ID. A node rejects a frame for any other node, even
with a valid hub signature.

For `status/status_probe` deliveries, the hub adds `sender_role` from its node
registry before signing the frame. A client started with `--respond-status`
checks that role against its local policy and replies with `result/status_probe`
linked to the request by `reply_to`. It accepts direct requests and uses no
request body or attachments. If policy allows the probe and requires approval,
the receiving chat prompts its local operator before running it. Every request,
allowed (`action_allowed`) or denied (`action_denied`), is recorded in the
receiver's hash-chained audit log before it replies. Each entry has an
`approval` field with the operator's answer: `yes`, `no`, or `not asked` (no
prompt was shown, because the request was denied first or policy did not need
approval), or `error` (the prompt itself failed, and the request is denied).
Action audit entries carry the same field.

## Action requests

A request for a local action on another node is `type: task` with
`intent: action:NAME`, sent to one node (not a role or broadcast). The body is a
JSON object with only that action's fields:

| Action | Body |
|---|---|
| `read_file` | `{"path": "C:/lab/shared/notes.txt"}` (absolute) |
| `run_readonly_diag` | `{"name": "ipconfig"}` (`ipconfig`, `wlan` or `ip_addr`) |

The hub adds `sender_role` to the signed delivery frame, as for status probes.
A client started with `--respond-actions` runs the checks in
[safety.md](safety.md#on-the-receiving-node-client-action-gate) and replies
`type: result` with the same intent and `reply_to` set. The reply body starts
with `ok: `, `denied: ` or `error: `. In chat, `/do ACTION JSON` sends a request.

## Session start

1. Client sends `type: status, intent: register, to: hub`, signed.
2. Hub replies `registered` with `ref` set to the register envelope's id, then sends any
   queued messages. The client checks the hub signature, the recipient ID, and that
   the `ref` matches its current register ID. A captured reply from an earlier
   registration fails the reference check.

The `check-connection` command sends one TLS register with
`body: "check-connection"`. The hub replies with a signed `registered` frame
whose `info` is `check-connection`, or a signed `error` frame if the hub refuses
the check. The error is the same for an unknown node and a wrong node key, so
the reply does not reveal which node ids are enrolled. The check leaves active
sessions and queued messages in place, with or without TLS. A successful check
adds a `connection_check` entry to the hub log; a refused one adds `refused`.

## Hub checks (in order)

| Check | Refusal text |
|---|---|
| kill switch file exists | `hub frozen` |
| more than 20 msgs per second | `rate limited` |
| bad JSON or schema | `malformed` |
| `from` is not the registered node | `from does not match connection` |
| bad signature | `bad signature` |
| timestamp more than 300 s off | `stale or future timestamp` |
| id seen before | `replay` |
| `task` with intent `attack...` and no `DEFENDER READY` handshake in session | `no DEFENDER READY handshake` |
| unknown recipient | `no recipients` |
| status probe or action request not sent to one node | `... requires a direct recipient` |

While the kill switch file exists the hub also delivers nothing, including
messages queued before the freeze.

## Wake rule

An agent wakes only when `requires_ai` is true AND `type` is `chat` or `task`.
Agent replies are `type: result, requires_ai: false`, so two agents cannot loop.
