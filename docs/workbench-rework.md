# Workbench rework after the HoldemAI audit

Status is a measured redesign draft with a small set of local, tested fixes.
The project workflow is stopped. Benchmark sessions are separate from project
sessions. Existing task records, commits and unfinished worktrees are preserved.

## Problems observed

1. Persistent planner and reviewer sessions accumulated hundreds of thousands of
   context tokens. Repeated get_task responses contain entire historical
   submissions and reviews. Context growth is currently unmanaged.
2. A submitted worker continued calling wait_events while its planner handoff
   depended on native idle. Eight unnecessary waits delayed one review handoff
   by approximately eight minutes. Other workers continued during that delay.
3. The requested worker/reviewer pool size was treated as an inference-concurrency
   recommendation. Startup also overwrote settings.json request limits with seven.
4. Each code block has separate implementation and integration model reviews,
   even when an integration is a mechanical application of an unchanged reviewed
   patch. This multiplies planning and review latency.
5. The dashboard counts implementation, integration and investigation records
   together. Cancelled records and later, uncreated roadmap tasks obscure
   progress toward the actual neural-player deliverable.
6. Hardware feasibility was scheduled behind infrastructure work. No measured
   end-to-end native neural-learning run existed at the time of the audit.

## Changes prepared locally

- Startup respects configured request limits instead of forcing seven. The CLI
  default and example request budget are two, with the same seven model-agent
  identities available. This is a conservative pilot setting, not a claim that
  two maximizes bulk throughput.
- Each reviewer turn gets a fresh native session. Reviewers retrieve exact task
  and previous findings from durable state rather than a growing cross-task chat.
- An explicit --fresh-session dispatch flag starts a new planner conversation
  without deleting prior native sessions or workflow evidence. A resumed pilot
  should use the role prompt and current accepted scope in that fresh session.
- task_status supplies compact state/version/dependency/review metadata, with
  paginated task lists. Existing get_task behavior stays available for callers
  needing complete requirements and evidence. Role prompts prefer compact status.
- After a worker submission or review is committed, the coordinator requests
  native turn closure. Existing native idle confirmation still releases capacity
  and triggers the durable handoff. An unsuccessful closure emits an explicit
  event and does not fabricate completion or release an unresolved lease.
- Persistent operator pause blocks admission and recovery scheduling across restarts.
- Streaming benchmark tools record actual usage, first-token and total latency,
  synchronized aggregate throughput, cache counters, errors and repeat counts.

These changes are uncommitted. The source is deployed to the VM with the project persistently paused.
They are an incremental correction, not the whole proposed architecture below.

## Proposed execution model

Keep agent identities separate from inference capacity. The scheduler admits a
measured number of model requests. The role pool can remain one planner, three
workers and three reviewers, while only one or two requests are admitted when
critical-path latency matters. Increase concurrency for genuinely independent
backlog using measured throughput/latency curves.

Make ordinary task transitions deterministic. Python creates durable work items,
checks prerequisites, requests code/review turns, runs mechanical combined tests,
and records completion. The planner handles scope, decomposition, design choices
and ambiguous failures. It does not need to narrate every mechanical transition.

Worker submission and reviewer decision are terminal turn actions. The system
closes the native turn and confirms idle, then advances the durable workflow.
If native cancellation or delivery is uncertain, retain the lease and expose the
failure. Recovery must be idempotent and must respect an operator pause flag.
Persistent pause/resume and restart regression tests now cover this admission guard. Starting a web observer must not resume project work.

Long-running training and evaluation are durable external jobs. Python observes
heartbeats and progress. Jobs can run while model agents are idle. A model turn is
started for a decision or a completed-job event, not each heartbeat or wait timeout.

## Context policy

Define an explicit task input package containing current goal, accepted plan
revision, task spec, relevant interfaces, latest findings and artifact pointers.
Keep transcripts and raw logs in durable storage. Retrieve evidence in pages.

Use fresh reviewer sessions for each assigned revision. Worker context is scoped
to its task. The planner is reconstructed or compacted from a checked durable
summary before exceeding a measured context budget. A proposed starting budget
is 32k tokens with explicit exceptions; the benchmark report must validate it.
Summaries retain source revisions, outstanding decisions and acceptance gates.
They do not replace immutable evidence.

Separate the user's durable chat transcript from ephemeral planning sessions.
A fresh workflow session should not erase the visible operator conversation.
Record per-request prompt, cached, generated/reasoning tokens, time to first token,
model elapsed time, tool time and queue time where measurable. Mark inferred
metrics distinctly from server-provided telemetry.

## Operator-approved risk-based integration policy

Retain independent review of every substantive code revision. Integration can be
mechanical when the exact approved patch is applied without conflict to a
compatible current base and combined checks pass. Require another model review
when conflict resolution, changed interfaces, material interactions or a
predeclared risk class warrants it. Preserve source-to-candidate provenance.

The operator approved this policy during the benchmark. The implementation adds
check_integration, which runs operator-configured command arrays and verifies
source approval, exact patch identity, target freshness, clean state and absence
of an assigned reviewer before recording approval as coordinator:checks.
Public interfaces, dependencies, schemas, security/runner/migration paths,
declared integration risks and unconfigured paths retain independent review.
Automatic checks have a total 45-second RPC budget; longer checks use the
independent review path until durable asynchronous checks are implemented.

The HoldemAI specification and next accepted plan must reflect this operator
instruction before workflow resumption. Source-code review remains mandatory.
The code and settings are deployed while the coordinator remains stopped.

## Progress and sequencing

Create the product milestone ledger upfront, including blocked future phases.
Show accepted deliverables separately from cancelled attempts and bookkeeping
records. Update the plan title and authoritative current document consistently.

For HoldemAI, the next feasibility milestone is a minimal native loop combining
C++ simulator access, a small neural policy, actual parameter updates, placement
reward, checkpoint/resume and exported inference on the M4. Measure throughput
and memory before expanding the population, UI and large-scale training system.
The full strength-validation requirement stays explicit and unmet until supported
by the preregistered evidence.

## Deployment acceptance

- All current tests plus regression tests for config limits, session isolation,
  compact-state pagination, terminal submission and no duplicate handoff pass.
- Disposable native smoke confirms submission closes a turn after persistence,
  releases capacity only after confirmed idle, and produces one planner handoff.
- Pause while work is queued/running, restart, and verify no automatic resume.
- A short isolated pilot delivers one meaningful feature with one primary worker
  and one reviewer before increasing active parallelism.
- Compare feature completion time, generated/context tokens, review rework and
  failure recovery against the current workflow. Token throughput alone is not
  an acceptance metric for delivery quality.
- Resume the preserved HoldemAI work only after the chosen redesign and review
  policy are approved. Keep its existing commits and unfinished worktrees.
