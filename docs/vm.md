# Isolated Linux execution

The OrbStack machine `agent-workbench` runs Ubuntu 24.04 ARM64 under the
`workbench` account. It was created with the following command.

```sh
orb create --isolated --user workbench ubuntu:24.04 agent-workbench
```

Isolation disables Mac file sharing and host command integration. SSH-agent
forwarding is disabled. Outbound networking remains enabled for downloads and
Studio inference. OrbStack Linux machines share its Linux VM kernel. This setup
provides a boundary from the Mac filesystem, with shared-kernel isolation limits.

Inside the machine, passwordless sudo permits package installation. The initial
packages are python3, git, build-essential, cmake, curl, ca-certificates and unzip.
OpenCode is pinned to 2.0.16 and linked at /usr/local/bin/opencode. The coordinator
discovers it through PATH or WORKBENCH_OPENCODE_BINARY.

The Studio-only provider configuration is stored with mode 0600 at
/home/workbench/.config/opencode/opencode.json. It contains the credential required
for inference. Agents with guest administrator privileges can access this credential.
The Mac configuration and its other providers stay on the Mac.

From the Mac checkout, use the following commands.

```sh
# Refresh workbench code only while its guest coordinator is stopped.
python3 tools/workbench_vm.py sync

# Import a target once. Refuses to overwrite an existing guest target.
python3 tools/workbench_vm.py sync ~/Desktop/HoldemAI

# Refresh the selected Studio provider and credential when needed.
python3 tools/workbench_vm.py studio-config

# Explicit live inference probe. Uses a disposable session and scratch directory.
python3 tools/workbench_vm.py validate

# Run the coordinator in the foreground inside Linux.
python3 tools/workbench_vm.py start HoldemAI

# Inspect it from another Mac terminal.
python3 tools/workbench_vm.py health HoldemAI
python3 tools/workbench_vm.py diagnose HoldemAI
python3 tools/workbench_vm.py status HoldemAI
```

The target lives at /home/workbench/projects/HoldemAI. Runtime state and worker
worktrees are created inside the guest. The existing Mac runtime remains on the
Mac. This is a fresh Linux workflow, so prior review state and task records do not
automatically migrate. Import excludes build/, node_modules, .venv and Python
caches. Git history and uncommitted source files are copied.

To dispatch a planner, enter the guest and use the regular workbench commands
with the Linux target path.

```sh
orb -m agent-workbench -w /home/workbench/agent-workbench bash
STATE=$(python3 -m coordinator.cli register /home/workbench/projects/HoldemAI)
# Create the task prompt in $STATE, then dispatch it through coordinator.cli.
```

The guest has a separate Git identity. Configure it inside the guest before
implementation commits. Guest tests validate Linux behavior. macOS-specific
behavior requires separate macOS verification.

VM files persist when the machine stops. Host disk loss also loses the guest disk,
so snapshot/export and backup policy should be configured before relying on it
for the only copy of project work.

## Live dashboard

From the Mac checkout, run the following command and keep that terminal open.

```sh
python3 tools/workbench_vm.py dashboard HoldemAI
```

Open http://127.0.0.1:8765. The web server runs on the Mac and collects projected
snapshots through OrbStack. The overview reads existing SQLite state and native session
activity. The planner chat sends operator instructions through the coordinator. It works with the currently running guest
code and does not require a VM sync.

The page includes task filters and selectable task details with dependencies and
latest review findings. Agent cards distinguish outstanding request state from
the last recorded tool or reasoning activity. A sent request alone does not prove
that inference is currently running.

Collection runs every five seconds after the previous collection finishes. Slow
native activity calls can extend that interval. Failed refreshes keep the last
successful snapshot with a visible warning. Coordinator availability is probed
independently from saved state. Credentials, execution prompt payloads, raw tool
output and private-server logs are excluded from dashboard responses.

## Planner chat

Open Chat with planner in the local dashboard. It displays recent planner replies
and your chat messages. Sending a message uses the existing operator capability
inside the guest to call launch_agent. The existing planner session is reused,
with its conversation history and coordinator concurrency gates. A planner with
an outstanding request must finish before another chat turn is sent.

The UI keeps a pending message identifier in session storage until the coordinator
acknowledges it. Repeating the same pending request reconciles its saved execution
instead of starting another turn. Keep the pending message unchanged after an
ambiguous connection failure. Planner replies refresh automatically. Reasoning,
raw tool output and credentials are excluded from the conversation projection.

The local send endpoint requires a same-origin request and a per-server CSRF token.
Any instructions you send may trigger the planner's available tools. For pre-merge
validation, explicitly request testing and explanations if you want to preserve
the submitted source revision.
