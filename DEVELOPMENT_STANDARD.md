# Development standard

This repo follows Brett's **Universal AI Development Standard v1.0**. Short version:

- **Truth:** never invent results, test passes or stats. Never call this "secure",
  "unhackable" or "compliant" without evidence. Mark unverified items.
- **Security:** current OWASP guidance. Check for secrets, injection, broken auth,
  sensitive logs, vulnerable dependencies. Test only systems you own or are authorized for.
- **Privacy:** no telemetry, no trackers. Disclose anything that sends data off the machine.
- **Accessibility:** any UI targets WCAG 2.2 AA.
- **Licensing:** verify every dependency and asset license. Flag anything uncertain.
- **Release:** never publish without Brett's approval. Before release, write
  `RELEASE_AUDIT.md` with one status: NOT REVIEWED / BLOCKED / REMEDIATION REQUIRED /
  HUMAN REVIEW REQUIRED / TECHNICALLY READY FOR RELEASE.
- **Style:** no em dashes anywhere. Short, scannable docs.
- **Workflow:** small commits, tasks in TASKS.md. A second AI (a different model) cross-checks
  every task before it lands. Brett approved on 2026-12-11 that a finished task may be pushed
  straight to main once ruff and pytest pass and the cross-check is done; CI on Ubuntu and
  Windows is checked after each push and red CI is fixed first. Never force-push.
