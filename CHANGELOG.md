# Changelog

Unreleased engineering changes are recorded below.

- Development candidate: bounded local review of Jarvis reference route plans (no hub dispatch, external access or task execution). See docs/reference-routing.md.

## Unreleased (branch `feat/communication-integrity-exercise`)

- Added `src/arbiter/exercise.py`: loopback-only synthetic communication-integrity teaching exercise with 5 deterministic cases (verified provenance, valid signature missing operational context, tampered signature rejection, replay/stale timestamp rejection, malformed schema and unbounded `action:run_shell` policy block).
- Added bounded `ExerciseConfig` instructor controls (`allow_actions` locked `False`, loopback check via `is_loopback`), workspace reset, hash-chained audit verification (`review_exercise_audit`), and ASCII-only Markdown debrief export.
- Added `arbiter exercise` CLI subcommand (`--list`, `--run --workspace`, `--host`, `--audit-review`) in `src/arbiter/cli.py`.
- Added `tests/test_exercise.py`, `docs/communication-integrity-exercise.md`, `docs/ai-handoff.md`, and `T25` in `TASKS.md`.
- Kept all rights reserved with no `LICENSE` file per `D01` and zero em dashes per `DEVELOPMENT_STANDARD.md`.
- Changed `arbiter exercise --run` to refuse a folder that already holds files it did not create. It previously deleted everything in the named folder.
- Fixed a test certificate that newer Python versions rejected before the exact-certificate pin was reached.
