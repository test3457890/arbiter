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
8. Otherwise allowed. Risk `low` needs one click. Risk `high` needs a second confirm.

Default scope is empty, so everything is denied until a human fills it in.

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
- Kill switch: `arbiter kill` freezes the hub. `arbiter unkill` resumes.
- Snapshot every VM before every run.
