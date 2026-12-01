# agent-workbench contributor instructions

This repository implements reusable coordination. Target projects and runtime state remain separate.

- Use Python 3.11+ standard library unless a concrete requirement justifies a dependency.
- Keep workflow authorization in Engine and transactional state in Store. Prompts are not enforcement.
- Preserve installed OpenCode and account-level configuration/services. The adapter is pinned to 2.0.16; schema drift fails closed.
- Never print generic OpenCode config responses, credentials, authentication headers or private-server logs.
- Provision three worker identities, three reviewers and one planner. Default to two in-flight model requests across all roles, honor configured limits, and use measured throughput/latency before increasing concurrency.
- Submission/review approval binds the task version and exact revision; retain immutable audit history.
- Do not infer accepted completion from idle, prose success or partial output.
- Reconcile uncertain network delivery before retrying. Retain unresolved leases rather than risking duplicate work.
- Editing workers require separate branches/worktrees. All roles have native tools. Reviewers must preserve the submitted files and run checks in a disposable checkout.
- Run `python3 -m unittest discover -s tests -v` for meaningful orchestration changes. Socket tests require local socket access.
- Live scripts are explicit opt-in checks, never unit-discovery imports. `tests/live_smoke.py` spends Studio inference in disposable repositories. `live_cli_probe.py` and `live_catalog_probe.py` use private children/local mocks without Studio inference.
- Keep databases, messages, capabilities, generated configs and logs out of Git. Do not push, publish or upgrade without explicit user authorization.
