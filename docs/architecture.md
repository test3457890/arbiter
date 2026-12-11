# Architecture

```mermaid
flowchart LR
  subgraph Lab switch, no uplink
    H[Hub<br/>routing, auth, store, log]
    A[node-a client]
    B[node-b client]
    G[agent-1<br/>sleeps until needed]
  end
  A <-- signed JSON over WebSocket --> H
  B <-- signed JSON --> H
  G <-- signed JSON --> H
  H --> S[(SQLite store)]
  H --> L[[hash-chained log]]
  P[Policy engine<br/>scope + allowlist + hard blocks] -.-> A
  P -.-> B
```

## Parts

| Part | Folder | Job |
|---|---|---|
| Hub | `src/arbiter/hub` | accept, verify, store, route, ack |
| Client | `src/arbiter/client` | connect, sign, send, receive, approval prompt |
| Policy | `src/arbiter/policy` | yes/no on actions, by code, never by a model |
| Agents | `src/arbiter/agents` | adapters, wake-on-message runner |
| Summarize | `src/arbiter/summarize` | shrink big output before any AI sees it |
| Log | `src/arbiter/log` | hash-chained JSONL, redaction, backups |

## Message path

1. Client builds an envelope, signs it with its key, sends it.
2. Hub checks: valid shape, signature, sender matches the connection, fresh timestamp,
   id not seen before, not rate limited, kill switch off, handshake gate.
3. Hub stores it, then acks the sender. An ack means "stored", so it is not lost.
4. Hub delivers to online recipients. Offline recipients get it when they reconnect.
5. Every accept and refuse goes to the hash-chained log.

## Why the hub does not run actions

The hub only moves messages. Any action that changes a machine runs on that machine's
own client after a local human approves it (Phase 2).
