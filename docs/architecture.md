# Architecture and acceptance contract

Status: initial implementation contract; every target project's plan must separately pass reviewer approval before assignment.

Use installed OpenCode 2.0.16, without upgrade, as a session/model harness. Use Python 3.11+ standard library for SQLite transactions, a local Unix socket service, MCP stdio, subprocess Git, and an OpenCode API adapter. No dependency installation is required to run from this checkout.

## Roles and authority

Planner owns plans, task creation, dependencies, accepted decisions, assignments, and integration. It submits initial plans and significant revisions as `plan` tasks. Reviewer approval of that exact plan is required before implementation tasks become ready. Plans must include acceptance criteria, dependencies, interface contracts, risks, and investigations. Updating a plan creates a new revision and closes the assignment gate until reviewed again.

Workers receive one bounded deliverable at a time in a dedicated branch/worktree. They read task memory on start/resume, append findings/proposals with provenance, and submit a commit SHA, changed file list, test evidence, rationale/alternatives, and risks. They cannot assign, accept, or review. Peer messages convey information, never scope changes.

Reviewer uses the written rubric, cannot approve its own work, and must preserve reviewed code. All roles have shell, web fetch and other configured tools. Reviewers run tests in a disposable checkout; test output is evidence, not a claim of filesystem sandboxing. Review decisions carry the exact task version and revision. No recursive review of review. Review iterations and explicit worker retries have no numerical limit.

A block is a coherent deliverable: a plan, implementation commit, or integration candidate. Approval never follows from session idle, a partial response, or a success claim.

## Lifecycle and invariants

planned -> ready -> assigned -> working -> awaiting_review -> approved -> accepted
                                      ^          |
                                      | changes_requested
accepted -> integrated (implementation only, after approved integration candidate)

blocked, failed and cancelled release worker ownership; retry is explicit and bounded. Recovery does not infer completion. State changes use BEGIN IMMEDIATE plus expected version checks; all mutations append auditable events. Dependency cycles and unknown dependencies are rejected at creation. Dependencies must be accepted or integrated. Every implementation depends on the accepted current plan. A worker owns at most one active task. Default worker limit three; default in-flight model request limit two, counting planner and reviewer too. Increase only after measuring Studio.

## Interfaces and storage

One private SQLite WAL database per UUID project identity, outside source/worktrees. Registration stores canonical repository path and a persistent ID file in Git's common directory. Copying repositories requires explicit new identity. Agent access is through role-bound capability files and the Unix socket (0600); capabilities are never Studio/service credentials. SQLite is not exposed as a model tool. Same-OS-user shell access is not a hostile-agent security boundary; deployments requiring adversarial isolation need distinct OS/container identities. Reviewer independence depends on trusted use of the shell.

Task submission fields: task_id, expected_version, revision, files, tests, rationale, risks. Review fields: task_id, expected_version, revision, verdict, findings; blocking findings prevent approval. Findings distinguish severity and blocking status. Memory stores proposals separately from planner-accepted decisions, with author/task provenance. Durable messages bind sender, recipient, optional task, and a stable OpenCode msg_ ID. An outbox persists before network delivery; uncertain delivery is reconciled before retry.

Events wake waiting clients through a condition variable; durable event cursors survive reconnects. OpenCode SSE is volatile: reconnect reconciles session/inbox state. Exact network-once semantics are not assumed. Dispatch session IDs are preallocated durably; ambiguous prompts remain uncertain until found in inbox/history, never blindly dispatched twice.

Git operations are coordinator-owned: clean base, isolated worktree/branch, verify commit belongs to task branch and actual changed paths match submission, reject uncommitted changes. Integration uses a separate candidate branch based on the recorded target HEAD, approved as a separate task. Operator-configured low-risk exact patches may pass combined checks through check_integration; material integration risk retains independent model review. Final integration only fast-forwards the same unchanged target to the approved candidate. No automatic merge conflict resolution or force push.

## Stages and acceptance

1. Inspect installed CLI, served schema and permissions; record exact findings without secrets.
2. Implement transactional store and gates; test unreviewed acceptance, stale revisions, dependencies, bounded failures and restart.
3. Implement role-bound service, MCP memory/message tools, API adapter and event wakeups; test authorization, durable deliveries and uncertain dispatch recovery.
4. Implement worktree isolation and candidate integration; test exact revision and changed-target rejection.
5. Supply roles, project templates, monitoring and backup/recovery instructions.
6. Only then run a tiny disposable Studio workflow: reviewed plan, worker commit, reviewer decision, reviewed candidate and integration. Record actual evidence and limitations.

Risks: API is experimental/version-specific; capability probe must fail closed. Model context advertised as 1M is not a measured working budget. Start with small task contexts and serialized inference. Same-user workers are trusted local collaborators, not sandboxed principals. A stalled or disconnected model holds its execution lease until explicit reconciliation/abort; correctness takes priority over unattended duplicate work.
