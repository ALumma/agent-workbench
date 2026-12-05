# First trial results — December 5, 2026

Completed successfully in one implementation/review round using Studio inference
and the existing Tart macOS guest. The task was the bounded protocol-freeze
utility described in assignment.txt.

Candidate commit: `a98a9ef2edd1028f14e527d22f466ae3e997acf1`.
Exactly three allowed files were added (1,031 lines including tests and docs).
The independent acceptance suite passed all six tests, including a final rerun
after review. The reviewer approved that exact revision in a clean disposable
checkout and recorded 58 worker tests passing plus additional edge-case probes.
The graph completed with no next node and status `accepted_trial_only`.

| Stage | Model calls | Stage wall time | API time | Output tokens |
| --- | ---: | ---: | ---: | ---: |
| Planner | 22 | 220.31s | 218.77s | 15,042 |
| Worker | 34 | 307.46s | 292.87s | 22,370 |
| Reviewer | 16 | 231.84s | 217.87s | 16,191 |
| Total | 72 | 759.61s | 729.51s | 53,603 |

Stage time totals about 12m 40s; it excludes the intentional pause between stages,
setup, compatibility checks, and operator inspection. API time is 96% of stage
time. Aggregate output/API time is about 73.5 tokens/s; this is an end-to-end
response-rate calculation, not a controlled decode-throughput benchmark.

Provider-reported input totals were 1,245,887 tokens across all calls, of which
1,141,624 were reported cached. Repeated context is counted per request. Reported
reasoning tokens totaled 24,441, but that field's accuracy is unverified. Separate
thinking time is unavailable; it is included within API response time.

SQLite recovery was demonstrated by exiting after planning and starting a fresh
process that resumed at implementation without repeating planning. No mid-call
interruption or uncertain-delivery recovery was tested. Initial SDK configuration
errors were corrected before the first planner model call; the successful
compatibility probe used two additional calls, excluded from the table.

Offline validation: repository suite 105 tests passed; two experiment-specific
checks passed for persisted checkpoints and shell write permissions.

Original HoldemAI remained paused and clean at
`8a5ef415260a78e05a0c294eaa41e08474ade8bd`. Nothing was merged or pushed.
The original milestone was not marked complete. Trial runtime evidence is in the
guest at:
`/Users/admin/.local/share/agent-workbench/experiments/deepagents/runs/protocol-freeze-20261205`.
The candidate worktree is its `worker/` subdirectory.

## Interpretation

The framework handled tool calls, sequential stage routing, exact-revision review,
and stage-boundary recovery successfully. There was no handoff deadlock in this
run. One successful small task cannot establish production reliability or a speed
advantage over agent-workbench: this was not a matched comparison.

Planning consumed nearly four minutes and 41 tool invocations for a small utility;
review consumed another four minutes. Most wall time was model inference. A useful
next experiment is the same bounded task and acceptance suite with a shorter
planning/review policy, measuring both correctness and total response tokens.
Avoid replacing the production coordinator until delivery reconciliation,
mid-turn persistence, authorization and observability are explicitly addressed.
