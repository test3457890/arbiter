# Jarvis reference routing review

Status: development candidate. This local adapter reviews one small, non-executable
JSON route plan. It does not replace the existing hub, policy engine, agent capability
router or signed messaging. It does not access private reference repositories, call
AI services, start agents, assign tasks, open a listener, change the KILL flag or
write hub data.

Generate an explicit local plan using a Jarvis build containing the route command:

```text
python -m jarvis route cap --scope UNIT_PROJECT > route.json
arbiter reference-plan route.json
```

In Windows PowerShell 5.1, redirect using Command Prompt to avoid its UTF-16 file default: `cmd.exe /d /c "python -m jarvis route cap --scope UNIT_PROJECT > route.json"`. The plan must be UTF-8.

For generic external AI work, use an unscoped writing, accessibility or technical
route with an explicit destination label. For finance, health, wellness, CAP,
school, Cyber Team, updater and orchestration work, the exact project scope is
mandatory and the destination must be local.

The review reports the suggested assistant, route IDs and whether a scope was
selected. It does not echo arbitrary advice or the scope name. A successful review
is not a grant of access or an approval. The operator must verify the current
owner-approved manifest and select the exact scope in Jarvis before retrieval.
External AI labels, including Meta AI, are not configured integrations or
permission to share content. Keep identity, organization records and sensitive
data out of the hub and outside cloud notices.

The CLI reads only explicitly selected bounded regular files. The adapter validates
route/assistant pairs and rejects unexpected fields, duplicate JSON fields, invalid
scope and protected external routes. It never consumes model outputs as commands.
Keep this mapping synchronized with the Jarvis route contract; incompatible new
routes are blocked until reviewed. Do not automate sending an accepted plan.

Actual local-hub routing, authenticated task dispatch and model capability scoring
are separate work. Any future dispatch must use the existing signed node protocol,
policy and human approval, honor KILL, and explicitly restrict data and permissions.
