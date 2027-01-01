# Arbiter: deferred development plan

Status: proposed backlog only. This is a documentation handoff, not an instruction to start implementation or a claim of availability. Begin only when a maintainer selects this work. Existing repository instructions and accepted work take precedence.

## Objective
Evaluate the local signed-message prototype as a safe fictional communication-integrity teaching environment.

## Suggested sequence
1. Review TASKS.md and docs/roadmap.md; validate existing prototype assumptions first.
2. Create a loopback-only exercise with synthetic messages illustrating provenance, missing information and rejection of invalid inputs. No real operational traffic.
3. Add simple instructor controls and audit review, keeping agent actions bounded and requiring separate approval for any new integration.

## Acceptance and boundaries
Test invalid, replayed and malformed messages with fabricated fixtures. No production security assurance until independent review.

## Contributor handoff
- Re-read the current README, agent instructions, roadmap and open pull requests. Check scope and permissions before reusing any material.
- Propose a small, reviewable implementation with explicit acceptance criteria; record source, tests, limitations and remaining tasks.
- Use synthetic or separately authorized data only. No new external integration, deployment, release, or product claim without separate maintainer review.
