# agent-workbench

Reusable, review-gated software engineering with OpenCode 2.0.16 and SQLite. The coordinator enforces workflow; OpenCode supplies agent sessions, tools and model access. Target repositories remain separate.

No third-party Python dependencies. Python 3.11+, Git and the existing OpenCode installation are required. Run commands from this checkout, or install with `python3 -m pip install -e .` in a virtual environment.

Start a project from this checkout with one command:

```sh
./workbench start ~/Desktop/HoldemAI
```

First startup registers the repository and configures an operator, planner, worker and reviewer. Later starts reuse its state and bridge configuration. Keep that terminal open. In a second terminal in this checkout, use `./workbench status ~/Desktop/HoldemAI` to inspect progress. Starting the service leaves dispatch and recovery under your control. For a custom state directory, set `WORKBENCH_STATE_ROOT` to the projects root for both commands.

To start over, stop the running service and use `./workbench fresh-start ~/Desktop/HoldemAI`. This starts the service with empty task, message and execution history. It prints the path to a private SQLite archive containing the previous run. Project settings, role credentials, prompt files, Git branches and worktrees stay available. Dispatch a planner goal when ready. Use ordinary `start` to resume this new run later.

Check a running project with `./workbench health ~/Desktop/HoldemAI`. It probes the coordinator and reports outstanding requests and unfinished tasks. A ten-minute request is flagged for inspection. Request age alone cannot establish whether Studio is still generating. Run the command again to see the latest state.

For manual setup or extra workers, use the underlying CLI:

```sh
python3 -m unittest discover -s tests -v
python3 -m coordinator.cli probe
python3 -m coordinator.cli register /absolute/path/to/target
```

Registration prints a project state directory. Substitute that exact path for `STATE` below (it is not a shell variable):

```sh
python3 -m coordinator.cli issue STATE operator operator
python3 -m coordinator.cli issue STATE planner planner
python3 -m coordinator.cli issue STATE worker1 worker
python3 -m coordinator.cli issue STATE worker2 worker
python3 -m coordinator.cli issue STATE reviewer reviewer
python3 -m coordinator.cli bridge-config STATE planner worker1 worker2 reviewer
python3 -m coordinator.cli start STATE
```

`start` runs a foreground coordinator and a private OpenCode child with project-scoped MCP bridges. It preserves the existing user service and endpoint configuration. Keep that terminal open; Ctrl-C stops only these child processes. Never copy the runtime configuration or capabilities into Git.

In another terminal, create a planner prompt using `agents/planner.md` plus the project's concrete goal, conventions and test commands, then:

```sh
python3 -m coordinator.cli dispatch STATE planner /absolute/path/to/target /absolute/path/to/prompt.txt
python3 -m coordinator.cli status STATE
python3 -m coordinator.cli wait STATE EXECUTION_ID
```

The planner uses coordinator tools to submit its plan, request reviewer turns, accept approved revisions, assign bounded worker tasks and advance them independently. Every mutation uses the current returned task version. Coordinator events wake waiting agents; request capacity defaults to two across all roles. Native idle waits never accept tasks. Planners can run baseline and integration checks directly. Supply their actual evidence through `submit_integration` before candidate approval. Configured low-risk exact patches may use `check_integration`; other candidates require independent review.

Read [operating instructions](docs/operations.md), [architecture/role contracts](docs/architecture.md), [review rubric](docs/review-rubric.md), and [compatibility findings](docs/compatibility.md). Copy `templates/AGENTS.md` into each target repository and replace placeholders. Add project-specific OpenCode overrides only deliberately; the reusable runtime config remains outside Git.

Explicit live checks (use Studio and temporary repositories, never run as part of unit discovery):

```sh
python3 tests/live_probe.py
python3 tests/live_cli_probe.py
python3 tests/live_catalog_probe.py
python3 tests/live_smoke.py
```

Runtime state and worktrees are private local artifacts. No GitHub repository is created and nothing is pushed or published.


The startup team has one planner, three workers (worker1–worker3), and three reviewers
(reviewer, reviewer2, reviewer3), with two concurrent model requests by default. Existing
projects gain missing agents on startup. Requests addressed to reviewer select an
available reviewer. Each reviewer has a separate scratch directory.

Use `./workbench diagnose ~/Desktop/HoldemAI` for recent native session activity.
The coordinator reattaches admitted executions after restart, retains uncertain
delivery leases, and persists planner handoffs. When unfinished work has no active
execution, recovery wakes the planner once per task version. Repeated inactivity
at the same version remains visible for operator inspection.

For isolated Linux execution with automatic guest package installation, see
[the VM workflow](docs/vm.md). The host-side launcher is
`python3 tools/workbench_vm.py`.

### Live dashboard

Run `python3 tools/workbench_vm.py dashboard HoldemAI` on your Mac and open
http://127.0.0.1:8765. The dashboard shows every agent, outstanding requests,
full agent conversations, original specification documents, mapped progress,
task dependencies and review findings. Navigation separates Conversations,
Specification & progress, and Actions & jobs.
It reads the running VM directly, so a coordinator restart or source sync is
unnecessary. Snapshots refresh every five seconds after collection completes.
The server listens on loopback. Its planner chat sends operator instructions through the coordinator and displays planner replies. Messages can start tool execution.

Use `--port 8766` for another local port. For a local runtime instead of a VM,
run `python3 -m coordinator.dashboard /absolute/path/to/project-state`.

Select an agent in the sidebar to browse its read-only prompt and response
history. Select any recorded session and load older messages or the entire session.
Search covers the loaded conversation; Jump to latest returns to recent activity.
Specs and messages render Markdown with an optional source view. Use the prompt
jump menu to find incoming instructions, or inspect recorded inputs on a response
to see its turn prompt and preceding exchanges. This is not an exact inference
payload: hidden system context and runtime transformations are not exposed. Session token totals
and per-response usage distinguish input, cached input, output and thinking.
Per-turn totals combine all loaded response steps following each prompt, including
tool calls. Partial turns and pending usage are labeled. Expand a response step
to see its complete tool arguments and results, status and duration (sensitive
values remain redacted). Request wall time includes server waiting, input
processing, thinking and generation; separate thinking duration is
unavailable in this runtime. Missing usage or timestamps stay unavailable.
Historical sessions may be unavailable after their native server is replaced.

The dashboard also includes an operator inbox, explicit product milestones and
native Mac jobs. The planner's default 32K-token context budget triggers safe
reconstruction from durable state. See [operator controls, context and native
setup](docs/operations.md#operator-requests-and-milestones) for configuration and
start/stop instructions. Native jobs use a pull-only allowlist and the target
project's host runner; the VM receives no arbitrary host shell.

For an always-on Studio with one shared macOS/Xcode guest, see the
[Tart deployment and migration guide](docs/tart.md).
