# Operating and recovering the workbench

## Install and register

Use this checkout at `/Users/Hoom/Desktop/agent-workbench`; no move to another user's home and no sudo are needed. Run from the checkout with Python 3.11+. Optional packaging uses the console entry point `agent-workbench`; no packages are needed to run directly.

Register an existing clean Git repository with at least one commit. The canonical repository path and a generated UUID identify the project; a private marker is stored in Git's common directory so linked worktrees share identity. Runtime defaults to `/Users/Hoom/.local/share/agent-workbench/projects/<project-id>/`. Worktrees default to `/Users/Hoom/Developer/agent-worktrees/<project-id>/`. `register --state-root PATH --worktrees PATH` supports alternate writable roots. Paths are expanded by Python; never change HOME or assume source and destination users match.

Issue role capabilities, generate bridge config, and start as shown in README. Capability files are 0600, parent directories 0700. The coordinator uses a short, private `/private/tmp/awb-<uid>/<state-hash>.sock` because macOS Unix socket paths have a small length limit. It refuses to replace existing sockets or use unsafe socket directories. Model/service passwords remain private operator data, separate from capability files and the Studio key. Do not print `opencode service` config values or generic `/api/config` responses: the latter can return resolved secrets.

`start` starts a private OpenCode child using `OPENCODE_CONFIG` pointing at the generated MCP config. Global provider definitions are inherited, not copied or edited. All roles can use shell, web fetch and other available OpenCode tools. Coordinator MCP calls use the agent’s own bridge. Schedule work through the coordinator to keep concurrency and review tracking accurate.

Treat worker shell access as trusted code execution under Hoom: a same-user process can read other same-user files. Role capabilities do not provide OS isolation against malicious shell use. For adversarial code, add separate OS/container identities and a restricted test runner before production use.

## Daily flow

1. Start a planner turn with the goal, target conventions and real check commands.
2. Planner creates/submits a complete `plan` deliverable, requests reviewer, accepts exact approval.
3. Planner creates tasks and dependencies; readies/assigns each worker one block and calls `request_agent`. Child turns queue behind the current planner request; the planner ends its turn to release its slot. The service resumes the planner after child idle using a coordinator event. It never infers task acceptance from idle.
4. Worker reads task/memory/messages, starts, implements, tests, commits, submits exact SHA/files/evidence/rationale/risks.
5. Planner schedules reviewer and accepts only approved versions. Changes requested go back to the same owner; each revision uses the existing task ID. Independent workers can advance separately.
6. Planner creates an `integration` task, calls `prepare_integration` with an accepted implementation, and runs combined checks in the candidate worktree. Execute checks in the candidate's recorded worktree. Tests are arbitrary target code, so review commands before execution and use an isolated test environment when needed.
7. Supply actual combined check evidence through `submit_integration`. Planner calls `check_integration` for operator-configured low-risk exact patches, or schedules independent candidate review. Planner accepts approved candidates and calls `integrate`. A changed target HEAD or candidate invalidates integration and requires a fresh candidate/review. No push occurs.

`call STATE planner METHOD --args JSON` can perform operator-supervised planner operations. `call STATE reviewer submit_review` acts as the reviewer and is only for explicit human reviewer operation; never hand the planner the reviewer capability. Raw SQLite is private implementation state, not an agent interface.

Messages are durable and addressed to agent plus optional task/session. `route_messages` delivers queued messages into native inboxes with `resume:false`: it does not consume unaccounted inference slots. Recipients also read shared messages on start/resume, so a notification is not the only copy. A later coordinator-approved turn resumes the inbox. No message changes task ownership or scope.

## Monitor and recover

`status STATE` shows task/version/owner/revision, execution IDs and message state. `wait STATE EXECUTION_ID` waits on the coordinator’s execution events (up to 50 seconds); the background execution waiter uses the native server idle wait. A returned queued/sent state is still running or awaiting reconciliation, never success. `wait_events` uses a durable sequence cursor and a blocking condition wait. Request limits include reviewer/planner; at most three active worker blocks are allowed initially, and default inference concurrency is two. Edit private `settings.json` from the example before startup to tune limits. Large advertised model context is unmeasured; keep deliverables small.

After coordinator restart, SQLite retains assignments, sessions, revisions, reviews, events, outbox and executions. It does not redispatch any existing reservation automatically. `reconcile STATE EXECUTION_ID` searches the native durable inbox and complete message history. A found uncertain request becomes sent; then use `call STATE operator resume_execution --args '{"execution":"EXECUTION_ID"}'` to restart its native waiter. Absence stays uncertain. Never blindly resend. An operator must inspect server/session state before deciding to interrupt or replace a failed run. Retained `reserved` records can be sent by the Python Dispatcher after inspection; a `sent` idle wait must be repeated explicitly if its previous waiter was lost.

A private OpenCode process restart invalidates its transient password and live connections. Sessions persist in OpenCode's database; start a new private child with the same runtime config, then reconcile known session IDs. Do not treat a newly observed idle session as completed task work. If a stale socket remains after an unclean kill, first verify no coordinator process owns it, then remove only that stale socket. Never stop adric's service.

Failed workers: after reconciling/interruption of native execution, planner marks failed with reason. Operator interruption is `call STATE operator interrupt_execution --args '{"execution":"EXECUTION_ID","reason":"explanation"}'`; it cancels the specific pending input, interrupts the native session, confirms idle (or a missing session), then releases capacity. Incomplete worker turns are marked failed automatically, never accepted. `retry_task` keeps the same isolated worktree and owner for diagnosis. Existing max_revisions settings are ignored. Ask for a human decision when a disagreement prevents progress. Cancellation retains evidence. Orphaned worktrees/branches after a failed Git/database operation are retained for operator inspection, never removed automatically. Use `git worktree list` and remove only clean, no-longer-needed worktrees explicitly.

A crash during final fast-forward may leave Git ahead of the SQLite transaction. Inspect candidate, target HEAD and review audit before recovery; do not create a new implementation or force-reset Git. The integration operation can reconcile the exact approved candidate HEAD, provided branch identity and cleanliness still match.

## Backup and restore

`backup STATE /absolute/path/to/new-backup.db` uses SQLite's online backup API, including committed WAL content. Back up project.json, settings.json, generated MCP config, capability files (encrypted at rest), the target Git repository with task branches, and working-tree files separately. Restrict backup permissions. Runtime logs may contain transient service passwords and model-produced source; treat them as private. Do not check them into Git.

Stop this workbench before restore. Restore state.db from the backup into the original project directory, restore matching project.json and Git common-directory identity marker, and recover the task branches/worktrees before resuming. Discard stale WAL/SHM only while all database connections are stopped. Reissue role capabilities if exposure is suspected; tokens rotate without changing role identity. Start and reconcile all uncertain executions/messages before new dispatch. Never restore a copied project identity at a different canonical repository path without an explicit migration.

No GitHub remote, repository creation, push, account service change, OpenCode upgrade or secret rotation is part of local startup.

Worker capacity counts assigned/editing blocks and unresolved native worker
requests. Submitted blocks awaiting review or acceptance retain their owner but
release editing capacity after native idle is confirmed. The same worker cannot
be assigned another unfinished block. Planner wait_events calls with child work
request native turn closure instead of polling. Confirmed idle releases its
model slot; durable child handoffs resume the planner without resending input.

For a maintenance restart, operator `drain_workflow` persists the admission pause
without cancelling existing native turns. Wait until reserved/sent/uncertain
executions are resolved, back up state, restart the service, then explicitly call
`resume_workflow`. Queued work remains durable. This differs from `pause_workflow`,
which also attempts to interrupt existing requests.

## Operator requests and milestones

`request_operator` records a durable action request. Messages addressed to the
operator are projected into the same inbox, including pre-upgrade messages.
The dashboard shows the complete request and offers acknowledgement, resolution,
and **Resolve and resume planner**. Decisions require the displayed version and
a note. A normal resolution records evidence without starting model work; the
explicit resume option creates a durable planner handoff. Both web mutations use
the existing loopback Host, same-origin and CSRF checks.

Use `define_milestone` to declare product phases before assigning tasks. Link
accepted deliverables and use `update_milestone` with evidence to record explicit
completion. An empty or unaccepted task list cannot be marked complete. Deferred
future phases stay visible. `set_task_disposition` can defer an attempt or identify
an accepted replacement without changing its original state or waiving dependency
and review gates. Health and recovery ignore those inactive attempts; task history
still exposes them.

## Planner context and timing

`planner_context_budget` defaults to 32768 prompt tokens. The coordinator checks
native input usage before session reuse, watches active steps, and checks at MCP
tool boundaries. At a safe boundary it closes the current turn and reconstructs a
fresh planner session from the exact operator scope, live task versions, accepted
decision references, operator decisions and plan/scope-bound navigation briefs. Operator chat instructions and visible
conversation history are durable across session rotation. New operator notes
invalidate older briefs; current instructions remain available verbatim.
One in-flight model/tool step can exceed the threshold before its usage is
reported; the setting is a rollover budget, not a claim of exact GPU admission
control. No review acceptance is inferred from rotation.

Model-facing coordinator responses larger than 12000 bytes are immutable paged
results. Mutation acknowledgements retain their IDs, states and versions. Use
`read_tool_result`; page cursors survive context rotation and re-read the last
requested page so an interrupted response cannot silently skip evidence. Briefs
are invalidated when their bound task/plan version or operator scope changes.

Queue time ends at recorded admission and excludes maintenance pauses. Request
wall time begins at admission. Native usage records separately report model time
(including prefill, thinking and generation), thinking/output/input/cache tokens,
and the sum of tool-step durations. Tool and model intervals can overlap, so they
must not be added to infer total wall time. Old sent-event timing is identified
as historical; missing native metrics remain unavailable. Native jobs have their
own progress and do not consume model request slots.

## Native Mac job bridge

The bridge pulls jobs through OrbStack. There is no host TCP listener or VM shell
access. The `host` role can register templates, claim its own job and report it;
it cannot edit or accept software tasks. Its capability stays inside the VM.
Both sides validate bounded parameters. The Mac pins its source snapshot and
runner configuration, validates job IDs, and delegates execution to the project's
existing `host_runner`. New source/configuration requires explicit reconfiguration.
Only sanitized progress and verified in-job artifact hashes return to the VM.

For HoldemAI, configure the existing native checkout and venv once:

```sh
python3 tools/configure_native_host.py \
  --project-root /Users/Hoom/Desktop/HoldemAI-M4-pilot \
  --python /Users/Hoom/Desktop/HoldemAI-M4-pilot/.venv-m4/bin/python \
  --vm-project HoldemAI \
  --state-dir /Users/Hoom/.local/share/agent-workbench/native/HoldemAI
python3 tools/native_host.py \
  --policy /Users/Hoom/.local/share/agent-workbench/native/HoldemAI/policy.json \
  --install-service
```

The installed user launch agent is `com.agent-workbench.native.holdemai`.
OrbStack discovery does not require a login-shell PATH. This user-requested job
service uses the Interactive process class so macOS does not silently throttle
its CPU/I/O. The default template allows 1–20 episodes, bounded seeds, a 180-second
deadline, and at most six completed jobs per hour. More training requires an
operator-defined policy rather than a command string supplied by the VM.

Stop the bridge with the same command and `--uninstall-service`. Existing native
jobs remain owned by the host runner, not by the bridge process. Its private
journal reattaches by job ID after a restart, and freezes terminal result bodies
before sending them, so a lost response retries reporting rather than training.
Uncertain claims require explicit `reconcile_host_job`; fresh-start refuses to
erase unresolved native leases. Inspect native job/host heartbeat panels or
`host_jobs` when a bridge is unavailable.

Planner-origin jobs create a durable planner handoff on completion. Operator
smoke-test jobs report results without starting a model. A VM restart/disconnect
does not stop a native job; reporting retries after reconnect. Each configured
host is intended for one Mac account and one bridge instance, enforced by its
local journal lock. The runner and policy are trusted operator code, not an OS
sandbox for untrusted projects.
