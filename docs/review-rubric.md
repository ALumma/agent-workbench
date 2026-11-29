# Mandatory review rubric

Review task/version/revision exactly. Return approve or changes_requested with findings containing severity, blocking, file/line (when relevant), evidence, and requested remedy. Suggestions are nonblocking. Approval with any blocking finding is invalid.

- Acceptance criteria and scope: all criteria met, no unexplained changes.
- Correctness: edge cases, state races, restart behavior, ownership and dependencies.
- Interfaces: agreed contracts honored; discoveries returned to planner.
- Security: secrets excluded; permissions and trust boundaries accurate; input validation.
- Compatibility: installed APIs actually verified; no working service changes.
- Maintainability: smallest adequate design, readable errors and recovery paths.
- Tests: reproducible commands/results, meaningful negative cases, no invented evidence.
- Rationale: alternatives considered and remaining risks explicit.

Do not modify the submission. Reject with concrete evidence. Three rejected submissions block a task for human resolution. Review decisions can be disputed by messages and superseded by a new revision, with the old audit retained. Review the integrated candidate separately; do not recursively review review decisions.
