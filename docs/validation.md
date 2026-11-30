# Validation evidence

## Real Studio workflow

Result: **PASSED**, 2026-11-29.

- Model: `studio/deepseek-v41-flash`, installed OpenCode 2.0.16.
- Disposable runtime: `/private/tmp/agent-workbench-smoke-8ylb3gmn`.
- Full private report: `/private/tmp/agent-workbench-smoke-8ylb3gmn/report.json`.
- Integrated target revision: `3d0bab21717901d6e0453e41af652bada4ad2ec6`.
- Planner submitted its initial plan through MCP; independent reviewer approved it.
- Worker implemented `greet.py`, ran the target test, committed in its own worktree, and submitted the exact revision.
- Reviewer approved that implementation; combined tests passed on a separate integration candidate.
- Reviewer approved the exact candidate; the coordinator accepted and fast-forwarded it.
- No GitHub push, global config edit, service change, or OpenCode upgrade.

The smoke controller supervised scheduling and integration test execution. This validates the complete role/review path, rather than claiming an unattended arbitrary-project swarm benchmark. Event-driven planner continuation and queue admission are covered by mocked orchestration tests.

Combined test output:

```text
test_greeting (test_greet.Greeting.test_greeting) ... ok

----------------------------------------------------------------------
Ran 1 test in 0.000s

OK
```

Native sessions (no credentials):

- planner: `sesb0409764bf8a42b3b53393c0af6e4f27` / execution `msg_9d70f87b7c234572ad419a5376ad82a9`
- reviewer: `sesadbd16313242436e983e6a4addd84fe4` / execution `msg_180fb1ab7b50443da98326551055de3d`
- worker: `ses7aee1d975edd4af3a75925917f9938da` / execution `msg_8b17813cee6049dfb258caeaf0ea1c1e`
- reviewer: `sesadbd16313242436e983e6a4addd84fe4` / execution `msg_5aa16d90c0c24cf99d4ca76959a2ea03`
- reviewer: `sesadbd16313242436e983e6a4addd84fe4` / execution `msg_eb5686ddef9c4e5089b40555cf912e42`

## Final local checks

- 42 orchestration/adapter tests passed with `python3 -m unittest discover -s tests -q`.
- CLI integration probe passed register/issue/config/start/RPC/online backup, duplicate-start protection, and shutdown secret-file cleanup without inference.
- Credential-content scan passed across repository files; generated runtime evidence remains outside Git.
- Supplemental read-only source review and its explicit dispositions are in [source-review.md](source-review.md). Its old bundle verdict is not approval of changed final source.

## Repeatable checks

`python3 -m unittest discover -s tests -v` covers mandatory reviews, stale revisions, dependencies, authorship, isolated worktrees, bounded failure/review cycles, durable messages and uncertain acknowledgements, restart without duplicate dispatch, request limits across roles, queue wakeups, native-session changes between worktrees, partial-worker recovery, MCP negotiation/authorization and integration crash recovery.

`python3 tests/live_catalog_probe.py` uses a local fake HTTP model to inspect the installed harness's outgoing tool catalog, without sending model requests to Studio. `live_probe.py` checks a private server without inference. `live_smoke.py` explicitly opts into real Studio inference and retains private evidence outside Git.

Earlier disposable attempts were retained privately and were not accepted when tool registration or task submission failed. The adapter was corrected using the installed schema and mocked catalog evidence before the passing run.

## Isolated Linux validation — 2026-11-30

- OrbStack machine agent-workbench, Ubuntu 24.04 ARM64, isolated mode enabled,
  SSH-agent forwarding disabled.
- Passwordless sudo succeeded. Mac home sharing was absent and macctl host
  command execution failed.
- Linux OpenCode 2.0.16 passed the pinned API/schema probe.
- Guest CMake and CTest reported 3.28.3.
- Authenticated Studio model listing returned HTTP 200.
- A disposable native session using studio/deepseek-v41-flash completed two shell
  calls and returned the requested acknowledgement.
- All 47 orchestration tests passed on macOS and Linux.
- HoldemAI source and Git history were copied into VM-local storage. Existing
  host runtime/task state was not migrated.
