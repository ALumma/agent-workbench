# Local compatibility findings — 2026-11-29

Verified under Hoom on macOS. No sudo, user switch, service modification or installation upgrade was used.

## Installation and preserved configuration

- Binary `/opt/homebrew/bin/opencode` resolves to `/opt/homebrew/Cellar/opencode-v2/2.0.16/bin/opencode`.
- `opencode --version` returns `opencode v2.0.16`.
- User config `/Users/Hoom/.config/opencode/opencode.jsonc` exists. Default is `studio/deepseek-v41-flash`, provider package is `@opencode/ai/providers/openai-compatible`, server model is `DeepSeek-V4.1-Flash-1017`.
- Studio base URL remains `https://mac-studio.tail24f836.ts.net/v1`. Advertised context/output are 1,048,576/32,768; these are configuration values, not measured working limits.
- Tool capability, reasoning_content compatibility, requireReasoning, medium effort, thinking enabled, parallel_tool_calls false, and the listed effort variants are configured. Spark/Qwen is also configured but was not used for the live workflow.
- Separate Studio credential file exists and is nonempty. Credential contents are excluded from repository/runtime examples. A generic config diagnostic accidentally printed a resolved Studio credential during development; its temporary dump was deleted. Rotate that credential separately. No rotation or global config edit was performed.
- Hoom's `service status` and `/api/info` report the existing service at `http://127.0.0.1:49374`; served version is 2.0.16. No assumption about 49375 was made. adric's service was not touched.

## Installed interfaces actually checked

CLI help: root, api, service, run, plugin, debug, mcp, serve. `run` supports sessions, JSON output, explicit agents/model, private server mode. `serve` supports hostname/port/stdio. `api` can use operation IDs or method/path. Existing CLI authentication works for the user service. A standalone child prints its own generated password; the workbench captures it privately and uses Basic authentication internally. It is unrelated to the Studio key or Mac login.

The actual installed OpenAPI document is served at `/openapi.json`; `/api/openapi.json` returns 404. It describes experimental HttpApi, schema version 0.0.1. Required operations were verified:

- POST `/api/session`: explicit ID, location directory, model reference and permission rules.
- POST `/api/session/{id}/prompt`: caller-supplied msg_ ID, durable inbox admission, queue delivery, resume flag.
- GET inbox and paginated message history for uncertain-delivery reconciliation.
- POST `/api/experimental/session/{id}/wait`: blocking native idle wait, used instead of busy polling.
- GET `/api/event`: SSE, explicitly volatile; not treated as durable completion.
- PUT `/api/experimental/mcp/{server}` with location and `{config: ...}`: runtime-scoped bridge registration.

The installed config schema uses `mcp.servers`, `type: local`, command arrays, cwd, and `codemode:false`. MCP status is nested as `{status:{status:"connected"}}`. MCP connection is asynchronous. Inspection of the installed bundled source and a local mocked HTTP model exposed a 100ms catalog-change debounce: a newly connected bridge can precede usable tools. The adapter performs a bounded startup settling check before dispatch. Task completion always uses native wait/events, not this startup check.

Native MCP tools use `<server>_<tool>` permission actions. A mocked-model catalog probe verified the restricted session receives only its bridge tools. Worker permissions add native read/glob/grep/edit/shell; reviewer has only coordinator tools. The Python MCP bridge negotiated the legacy stdio initialize/tools protocol with the installed client. No external plugin package or evolving server-plugin interface is required. `/api/plugin` reported no installed plugins at inspection time; plugin CLI capabilities were checked. The project deliberately avoids coding against unverified `Plugin.define` interfaces.

## Live validation

A raw Studio request with a harmless probe tool returned an actual structured OpenAI-compatible tool call. The full disposable workflow then passed using the OpenCode harness and the real Studio model: planner plan submission, reviewer approval, worker branch/worktree implementation/test/commit, implementation review, combined candidate check, candidate review, acceptance and integration. All model requests were serialized. Native idle and prose-only attempts never became accepted task work.

See `docs/validation.md` for retained evidence. This does not benchmark 1M context or concurrent inference. Start with max_requests=1 and at most two assigned workers.

## Upgrade decision

No upgrade is required for the tested small workflow. Current public documentation describes newer behavior; in particular the [2.3.0 changelog](https://opencode.ai/changelog/v2.3.0) makes background subagents the default. This implementation uses explicit sessions, durable inboxes and native wait from the installed schema instead. It does not assume 2.3 background-subagent semantics.

The adapter fails closed if served version changes. Before an upgrade, revalidate config normalization, permission filtering, MCP handshake/catalog readiness, prompt identity/delivery, history pagination and idle-wait races with the mocked catalog probe and orchestration tests, then repeat the disposable live workflow. Upgrading the working installation is a separate user-authorized action.

References consulted: [API](https://opencode.ai/docs/api), [server plugins](https://opencode.ai/docs/build/plugins/server/), [tools](https://opencode.ai/docs/tools/), [2.3.0](https://opencode.ai/changelog/v2.3.0). Installed help, served schema and observed behavior take precedence over those current docs for this version.
