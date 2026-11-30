# agent-workbench

Reusable, review-gated software engineering with OpenCode 2.0.16 and SQLite. The coordinator enforces workflow; OpenCode supplies agent sessions, tools and model access. Target repositories remain separate.

No third-party Python dependencies. Python 3.11+, Git and the existing OpenCode installation are required. Run commands from this checkout, or install with `python3 -m pip install -e .` in a virtual environment.

Start a project from this checkout with one command:

```sh
./workbench start ~/Desktop/HoldemAI
```

First startup registers the repository and configures an operator, planner, worker and reviewer. Later starts reuse its state and bridge configuration. Keep that terminal open. In a second terminal in this checkout, use `./workbench status ~/Desktop/HoldemAI` to inspect progress. Starting the service leaves dispatch and recovery under your control. For a custom state directory, set `WORKBENCH_STATE_ROOT` to the projects root for both commands.

To start over, stop the running service and use `./workbench fresh-start ~/Desktop/HoldemAI`. This starts the service with empty task, message and execution history. It prints the path to a private SQLite archive containing the previous run. Project settings, role credentials, prompt files, Git branches and worktrees stay available. Dispatch a planner goal when ready. Use ordinary `start` to resume this new run later.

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

The planner uses coordinator tools to submit its plan, request reviewer turns, accept approved revisions, assign bounded worker tasks and advance them independently. Every mutation uses the current returned task version. Coordinator events wake waiting agents; request capacity defaults to one across all roles. Native idle waits never accept tasks. Integration combined checks are operator-run; supply their actual evidence through `submit_integration` before independent candidate review.

Read [operating instructions](docs/operations.md), [architecture/role contracts](docs/architecture.md), [review rubric](docs/review-rubric.md), and [compatibility findings](docs/compatibility.md). Copy `templates/AGENTS.md` into each target repository and replace placeholders. Add project-specific OpenCode overrides only deliberately; the reusable runtime config remains outside Git.

Explicit live checks (use Studio and temporary repositories, never run as part of unit discovery):

```sh
python3 tests/live_probe.py
python3 tests/live_cli_probe.py
python3 tests/live_catalog_probe.py
python3 tests/live_smoke.py
```

Runtime state and worktrees are private local artifacts. No GitHub repository is created and nothing is pushed or published.
