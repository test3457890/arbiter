# Safety

Arbiter never decides what is legal. It only enforces what a human wrote down.

## Order of checks (policy engine)

1. Action not in `actions.yaml`: **deny**.
2. Touches a hard-blocked path or service: **deny** (approval cannot override).
3. Role not allowed that action in `scope.yaml`: **deny**.
4. `authorized_by` empty: **deny**.
5. Now is outside the `window`: **deny**.
6. Offensive action and `lab_mode: false`: **deny**.
7. Action needs a target and the target is not in scope: **deny**.
8. Action needs a path and any path is outside `read_roots`: **deny**.
9. Otherwise allowed. Risk `low` needs one click. Risk `high` needs a second confirm.

Default scope is empty, so everything is denied until a human fills it in.

## On the receiving node (client action gate)

Code: `src/arbiter/client/actions.py`. Before the policy check, the node denies a
request that is not direct, was already handled, is more than 300 s old or new,
has no hub-signed sender role, names an action with no local handler, or has
arguments that fail the strict schema. After the policy check it denies paths
inside its own data folder and config files, even inside `read_roots`. Approval
uses the risk in the node's own `actions.yaml`; the sender's `risk` field is
ignored. Policy is checked again after the operator answers.

- `read_file`: absolute paths only. Network (UNC) and `\\?\` paths, NTFS
  alternate data streams and control characters are refused before anything is
  resolved. Links, junctions and `..` are resolved before the policy check.
  Reads at most 1200 bytes of a regular file. The path is resolved again before
  reading and the read is refused if it changed after approval.
- `read_roots` is enforced for `read_file` by the client itself, so an older
  `actions.yaml` without `needs_path` cannot widen reads. On Linux a backslash
  in a path is refused. The node private key, hub identity key and hub enrollment
  file are protected at their configured paths and at any link targets.
  Peer chat text is printed with control
  characters escaped, so it cannot redraw or fake the approval prompt.
- Known limits: hard links to a protected file are not detected; the list of
  handled request ids lives in memory, so a node restarted within 300 s could
  accept a queued request again; a small race remains between the final path
  check and opening the file; `arbiter kill` stops the hub, not a request that
  is already waiting at a local prompt (the operator can still answer `no`).
- `run_readonly_diag`: one of `ipconfig /all`, `netsh wlan show interfaces`,
  `ip a`. Fixed argument lists, no shell, 10 s timeout.
- `lab_scan`: no executor yet, so it is always denied on the client.
- Output is redacted and cut to one message (1500 chars).

## Hard blocks (default)

- Services: WlanSvc (WLAN AutoConfig), Wcmsvc, WinHttpAutoProxySvc, Dhcp, Dnscache,
  NlaSvc, WinDefend, mpssvc (firewall), BFE.
- Paths: `C:\Windows`, `C:\Program Files`, `/etc`, `/boot`, `/bin`, `/sbin`, `/usr`.
- `..` is resolved first, so `C:\Users\x\..\..\Windows` is still blocked.

## Targets

- IPs and CIDR ranges are checked against scope CIDRs.
- Hostnames must match exactly. No DNS lookups (DNS can lie, and the lab has no uplink).

## Other rules

- No "run any shell command" action in the default allowlist.
- No remote control between peers. Messages only.
- Secrets are redacted before logging.
- Kill switch: `arbiter kill` freezes the hub. A frozen hub refuses new messages and
  delivers nothing, queued messages included. `arbiter unkill` resumes; queued
  messages go out when the recipient next connects. It does not cancel a request
  already waiting at a node's local prompt.
- Snapshot every VM before every run.
