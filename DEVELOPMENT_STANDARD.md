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
- **Workflow:** small commits, tasks in TASKS.md, draft PRs, no merge to main without Brett.
  A second AI cross-checks before merge.
