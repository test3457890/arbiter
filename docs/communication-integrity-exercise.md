# Communication-Integrity Teaching Exercise

Arbiter includes an isolated, loopback-only teaching exercise (`src/arbiter/exercise.py`) using real Ed25519 signing, strict `Envelope` schema validation, replay/staleness rejection, bounded instructor policy controls, and hash-chained JSONL audit logging (`ChainLog` / `verify_chain`).

> Prototype teaching exercise on loopback fixtures only; not a production security assurance.

## Synthetic Teaching Cases

1. `case-01-verified-provenance`: Valid Ed25519-signed message with observation window and unit (`accepted`).
2. `case-02-missing-context-uncertainty`: Valid signature whose body omits timestamp/unit (`accepted_needs_clarification`, demonstrating that valid cryptographic provenance does not guarantee complete content).
3. `case-03-invalid-signature-tamper`: Altered body after signing (`rejected_bad_signature`).
4. `case-04-replay-and-stale-timestamp`: Replayed envelope ID (`rejected_replay`) and expired timestamp (`rejected_stale_timestamp`).
5. `case-05-malformed-and-bounded-action`: Malformed JSON/extra-field envelope (`rejected_malformed`) and unapproved `action:run_shell` request (`rejected_bounded_policy`).

## Usage

List synthetic cases:

```bash
arbiter exercise --list
```

Run the exercise inside an isolated workspace directory (loopback only; agent actions remain disabled):

```bash
arbiter exercise --run --workspace /tmp/arbiter-lab --host 127.0.0.1
```

The workspace must be a new or empty folder, or one an earlier exercise created. The command refuses any other folder, and a rerun replaces only the exercise's own three files.

Verify and summarize an existing exercise audit log:

```bash
arbiter exercise --audit-review /tmp/arbiter-lab/audit.jsonl
```

## Boundaries

- Refuses any non-loopback `--host` value.
- Refuses `allow_actions=True` inside communication-integrity exercises and never executes shell commands.
- Uses ephemeral in-memory synthetic keys only; never reads or modifies live `data/` keys unless explicitly pointed there.
- No production security, compliance, or hardware assurance claim is made.
