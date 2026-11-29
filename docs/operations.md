# Operating and recovering the workbench

## Install and register

Use this checkout at `/Users/Hoom/Desktop/agent-workbench`; no move to another user's home and no sudo are needed. Run from the checkout with Python 3.11+. Optional packaging uses the console entry point `agent-workbench`; no packages are needed to run directly.

Register an existing clean Git repository with at least one commit. The canonical repository path and a generated UUID identify the project; a private marker is stored in Git's common directory so linked worktrees share identity. Runtime defaults to `/Users/Hoom/.local/share/agent-workbench/projects/<project-id>/`. Worktrees default to `/Users/Hoom/Developer/agent-worktrees/<project-id>/`. `register --state-root PATH --worktrees PATH` supports alternate writable roots. Paths are expanded by Python; never change HOME or assume source and destination users match.

Issue role capabilities, generate bridge config, and start as shown in README. Capability files are 0600, parent directories 0700. The coordinator uses a short, private `/private/tmp/awb-<uid>/<state-hash>.sock` because macOS Unix socket paths have a small length limit. It refuses to replace existing sockets or use unsafe socket directories. Model/service passwords remain private operator data, separate from capability files and the Studio key. Do not print `opencode service` config values or generic `/api/config` responses: the latter can return resolved secrets.

`start` starts a private OpenCode child using `OPENCODE_CONFIG` pointing at the generated MCP config. Global provider definitions are inherited, not copied or edited. This config has one MCP server per agent; each OpenCode session is denied all tools except its own coordinator prefix, and workers additionally receive read/glob/grep/edit/shell. Reviewer tools cannot edit or execute shell. MCP itself also authorizes every call against its role-bound capability. Native subagents are not needed for deterministic coordination.

Treat worker shell access as trusted code execution under Hoom: a same-user process can read other same-user files. Role capabilities do not provide OS isolation against malicious shell use. For adversarial code, add separate OS/container identities and a restricted test runner before production use.

## Daily flow

1. Start a planner turn with the goal, target conventions and real check commands.
2. Planner creates/submits a complete `plan` deliverable, requests reviewer, accepts exact approval.
3. Planner creates tasks and dependencies; readies/assigns each worker one block and calls `request_agent`. Child turns queue behind the current planner request; the planner ends its turn to release its slot. The service resumes the planner after child idle using a coordinator event. It never infers task acceptance from idle.
4. Worker reads task/memory/messages, starts, implements, tests, commits, submits exact SHA/files/evidence/rationale/risks.
5. Planner schedules reviewer and accepts only approved versions. Changes requested go back to the same owner; the third rejection blocks for operator resolution. Independent workers can advance separately.
6. Planner creates an `integration` task, calls `prepare_integration` with an accepted implementation, and requests combined checks from the operator. Execute checks in the candidate's recorded worktree. Tests are arbitrary target code, so review commands before execution and use an isolated test environment when needed.
7. Supply actual combined check evidence through `submit_integration`. Reviewer reviews the candidate; planner accepts and calls `integrate`. A changed target HEAD or candidate invalidates integration and requires a fresh candidate/review. No push occurs.

`call STATE planner METHOD --args JSON` can perform operator-supervised planner operations. `call STATE reviewer submit_review` acts as the reviewer and is only for explicit human reviewer operation; never hand the planner the reviewer capability. Raw SQLite is private implementation state, not an agent interface.

Messages are durable and addressed to agent plus optional task/session. `route_messages` delivers queued messages into native inboxes with `resume:false`: it does not consume unaccounted inference slots. Recipients also read shared messages on start/resume, so a notification is not the only copy. A later coordinator-approved turn resumes the inbox. No message changes task ownership or scope.

## Monitor and recover

`status STATE` shows task/version/owner/revision, execution IDs and message state. `wait STATE EXECUTION_ID` waits on the coordinator’s execution events (up to 50 seconds); the background execution waiter uses the native server idle wait. A returned queued/sent state is still running or awaiting reconciliation, never success. `wait_events` uses a durable sequence cursor and a blocking condition wait. Request limits include reviewer/planner; at most two active worker blocks are allowed initially, and default inference concurrency is one. Edit private `settings.json` from the example before startup to tune limits. Large advertised model context is unmeasured; keep deliverables small.

After coordinator restart, SQLite retains assignments, sessions, revisions, reviews, events, outbox and executions. It does not redispatch any existing reservation automatically. `reconcile STATE EXECUTION_ID` searches the native durable inbox and complete message history. A found uncertain request becomes sent; then use `call STATE operator resume_execution --args '{"execution":"EXECUTION_ID"}'` to restart its native waiter. Absence stays uncertain. Never blindly resend. An operator must inspect server/session state before deciding to interrupt or replace a failed run. Retained `reserved` records can be sent by the Python Dispatcher after inspection; a `sent` idle wait must be repeated explicitly if its previous waiter was lost.

A private OpenCode process restart invalidates its transient password and live connections. Sessions persist in OpenCode's database; start a new private child with the same runtime config, then reconcile known session IDs. Do not treat a newly observed idle session as completed task work. If a stale socket remains after an unclean kill, first verify no coordinator process owns it, then remove only that stale socket. Never stop adric's service.

Failed workers: after reconciling/interruption of native execution, planner marks failed with reason. Operator interruption is `call STATE operator interrupt_execution --args '{"execution":"EXECUTION_ID","reason":"explanation"}'`; it cancels the specific pending input, interrupts the native session, confirms idle (or a missing session), then releases capacity. Incomplete worker turns are marked failed automatically, never accepted. `retry_task` keeps the same isolated worktree and owner for diagnosis and is bounded by max_revisions. Exhausted retries/review disagreements require human scope or plan decisions; they cannot be silently reset by workers. Cancellation retains evidence. Orphaned worktrees/branches after a failed Git/database operation are retained for operator inspection, never removed automatically. Use `git worktree list` and remove only clean, no-longer-needed worktrees explicitly.

A crash during final fast-forward may leave Git ahead of the SQLite transaction. Inspect candidate, target HEAD and review audit before recovery; do not create a new implementation or force-reset Git. The integration operation can reconcile the exact approved candidate HEAD, provided branch identity and cleanliness still match.

## Backup and restore

`backup STATE /absolute/path/to/new-backup.db` uses SQLite's online backup API, including committed WAL content. Back up project.json, settings.json, generated MCP config, capability files (encrypted at rest), the target Git repository with task branches, and working-tree files separately. Restrict backup permissions. Runtime logs may contain transient service passwords and model-produced source; treat them as private. Do not check them into Git.

Stop this workbench before restore. Restore state.db from the backup into the original project directory, restore matching project.json and Git common-directory identity marker, and recover the task branches/worktrees before resuming. Discard stale WAL/SHM only while all database connections are stopped. Reissue role capabilities if exposure is suspected; tokens rotate without changing role identity. Start and reconcile all uncertain executions/messages before new dispatch. Never restore a copied project identity at a different canonical repository path without an explicit migration.

No GitHub remote, repository creation, push, account service change, OpenCode upgrade or secret rotation is part of local startup.
