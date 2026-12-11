# Protocol

Schema: [schemas/message.schema.json](../schemas/message.schema.json).
Code: `src/arbiter/protocol.py`.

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
  "sig": "hmac-sha256:HEX"
}
```

- `reply_to` is new (not in the master prompt). It links a result to its request.
- Node ids: lowercase letters, digits, dashes, max 63 chars.
- Signature: HMAC-SHA256 over the canonical JSON of every field except `sig`
  (sorted keys, no spaces, UTF-8).

## Frames (hub to client)

```json
{"kind": "registered | ack | deliver | error", "ref": "envelope id or null",
 "info": "short text", "envelope": {...} or null, "hub_sig": "hmac-sha256:HEX"}
```

`hub_sig` is signed with the receiving node's own key, so each client can check
that a frame came from the hub.

For `status/status_probe` deliveries, the hub adds `sender_role` from its node
registry before signing the frame. A client started with `--respond-status`
checks that role against its local policy and replies with `result/status_probe`
linked to the request by `reply_to`. It accepts direct requests and uses no
request body or attachments. If policy allows the probe and requires approval,
the receiving chat prompts its local operator before running it. Policy denials
and operator declines are recorded in the receiver's hash-chained audit log
before it replies.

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
   queued messages. The client refuses a `registered` frame whose `hub_sig` fails or whose
   `ref` is not its own register id, so an old captured reply cannot be replayed.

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
