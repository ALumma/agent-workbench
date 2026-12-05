# Isolated Deep Agents + LangGraph trial

Explicit opt-in experiment, separate from the production Engine/Store/OpenCode workflow.
It does not resume, approve, integrate, or push the original HoldemAI project.
Dependencies belong in a dedicated virtual environment. `requirements.txt` pins direct
packages; `requirements.lock.txt` records the complete environment used on the guest.

The graph runs one planner, one worker, and one independent reviewer sequentially:
plan → implement → fixed acceptance → review → final acceptance. Failed checks or
requested changes return to implementation. Review approval binds an exact commit.
The worker has a separate branch/worktree; review uses a disposable checkout.
The bounded assignment is a protocol-freeze utility, not the complete validation milestone.

## Run inside the macOS guest

The runner reads the existing Studio provider credential privately from the guest's
OpenCode configuration. It never changes that configuration. This particular prototype
is macOS-specific: shell tools use `sandbox-exec` with network denied and constrained
writes. Filesystem tools are rooted in the trial checkout; reviewers cannot write.
This is defense in depth inside the existing disposable VM, not a general hostile-code sandbox.

```sh
PY="$HOME/.local/share/agent-workbench/experiments/deepagents/venv/bin/python"
SCRIPT="$HOME/agent-workbench/experiments/deepagents_trial/runner.py"
RUN="$HOME/.local/share/agent-workbench/experiments/deepagents/runs/my-trial"
"$PY" "$SCRIPT" probe --root "${RUN}-probe"
"$PY" "$SCRIPT" init --root "$RUN" --source "$HOME/projects/HoldemAI"
"$PY" "$SCRIPT" run --root "$RUN"
# Intentionally exits after planning, leaving next=('implement',).
"$PY" "$SCRIPT" status --root "$RUN"
"$PY" "$SCRIPT" resume --root "$RUN"
"$PY" "$HOME/agent-workbench/experiments/deepagents_trial/report.py" "$RUN"
```

From Studio, prefix guest commands with `~/.local/bin/tart exec agent-workbench`.
From the MacBook, SSH to Studio first. The example is a foreground process; it does
not install a persistent service or promise survival of disconnects.

## Evidence and limits

Runtime files stay outside Git: SQLite checkpoints, private prompt/response and tool
activity in `events.jsonl`, per-round acceptance output, exact-revision review records,
and `result.json`. Model time includes the whole API response, including thinking.
Separate thinking seconds are unavailable. Token counts are provider-reported;
reasoning-token accuracy has not been verified. Input totals count repeated context.
Local tool execution time is recorded separately.

Checkpoint recovery is tested at a completed stage boundary. Do not automatically
resume after killing an in-flight model call or side effect: inspect/reconcile first.
This prototype does not implement the production coordinator's delivery leases,
mid-turn durable state, comprehensive authorization, dashboard, or parallel scheduler.
Its graph recursion safeguard is 10,000 steps and each agent invocation has 150 steps;
these are runtime safeguards, not a fixed review-iteration policy.

A passing result accepts only the isolated trial commit. Inspect that diff before
cherry-picking anything into the real project. No cloud inference/tracing is enabled.
