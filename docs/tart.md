# Shared macOS workbench on a Studio

The Studio provides inference. A single persistent Tart guest provides Xcode,
Safari, Git worktrees and the coordinator. Worker branches and review gates are
the same as on Linux. The Studio serves the private dashboard on loopback.
The client only needs SSH for dashboard access.

On the Studio, install [Tart](https://tart.run/quick-start/) and place this
checkout at ~/agent-workbench. Use macOS 14+ on Apple Silicon for Tart guest
exec. Use a non-vanilla image with the guest agent. The tested layout uses
the image's admin account and VM-local disks. The launcher disables clipboard,
audio and USB sharing. Keep the guest on private NAT.

```sh
cd ~/agent-workbench
export PATH="$HOME/.local/bin:/opt/homebrew/bin:$PATH"
export WORKBENCH_VM_BACKEND=tart
tart clone ghcr.io/cirruslabs/macos-tahoe-xcode:latest agent-workbench
tart set agent-workbench --cpu 8 --memory 16384
python3 tools/tart_services.py install vm
# Wait until this prints /Users/admin.
tart exec agent-workbench printenv HOME
python3 tools/setup_tart.py --opencode /path/to/pinned/opencode --disable-guest-remote-login
```

Setup installs the supplied arm64 executable at ~/.local/bin/opencode and checks version 2.0.16. The optional flag disables guest SSH and Screen Sharing. If the Studio has the intended provider configured, use
`python3 tools/workbench_vm.py studio-config`. Alternatively transfer just that
provider configuration privately into the guest. Verify Studio connectivity and
the native shell with `python3 tools/workbench_vm.py validate`.

For a new project use `python3 tools/workbench_vm.py sync /path/to/project`.
For an existing project stop the original coordinator and native bridge first.
With the migration script available in Linux, export privately from the
original machine, transfer the archive over SSH, and restore on the Studio.

```sh
# Original machine with OrbStack
umask 077
orb -m agent-workbench python3 - export HoldemAI --with-native-history < tools/migrate_vm.py > holdem.tgz
# Studio with archive available locally
tart exec -i agent-workbench /Users/admin/.local/bin/python3 \
  /Users/admin/agent-workbench/tools/migrate_vm.py restore < holdem.tgz
```

The archive contains the project DB, scoped capabilities, project files and live
linked worktrees including uncommitted edits. Keep it private. Restore checks
HEAD and Git status in every checkout and checks database integrity. Historical
submissions remain as recorded. New turns use fresh native sessions. The optional native history flag copies the dedicated VM’s OpenCode database into an empty guest. Omit it if the source VM also serves unrelated projects. Start only one copy of a project.

```sh
tart exec agent-workbench /Users/admin/.local/bin/python3 /Users/admin/agent-workbench/tools/tart_services.py install coordinator HoldemAI
python3 tools/tart_services.py install dashboard HoldemAI
python3 tools/workbench_vm.py health HoldemAI
tart exec agent-workbench /Users/admin/.local/bin/python3 /Users/admin/agent-workbench/tools/validate_tart_desktop.py
```

Connect from a client with `ssh -N -L 8765:127.0.0.1:8765 USER@STUDIO`; open
http://127.0.0.1:8765. Closing the tunnel only disconnects the viewer. The
launch agents start at login in the Studio and guest accounts. An unattended
cold reboot also requires the Studio startup disk to be unlocked and the host
login session available. Keep system sleep disabled while running jobs.

Stop services on the Studio in order:

```sh
python3 tools/tart_services.py stop dashboard
tart exec agent-workbench /Users/admin/.local/bin/python3 /Users/admin/agent-workbench/tools/tart_services.py stop coordinator
python3 tools/tart_services.py stop vm
```

MPS support is workload-specific. Validate the target's actual training and
checkpoint export. For workloads requiring the physical GPU, use a hardware-specific name such as --host-agent native-studio and --template studio-mps. The native host
bridge can use the same Tart guest via WORKBENCH_VM_BACKEND=tart at setup,
service installation and manual launch. Pin the Studio checkout, training
environment and allowed jobs with the native host configuration tool.

## Studio validation on 2026-12-02

Deployment uses adric@100.84.223.112, Tart 2.42.0 and one guest with 8 CPUs and
16 GiB RAM. Image digest is
sha256:f8315a2f627daf64ab2c4e11d29a4d267953902a16151ee28fcdd7185927c317.
The guest has Xcode 27.2 and pinned OpenCode 2.0.16. Migration verified 26
checkouts, including uncommitted fixes, and retained 26 workflow tasks.
Safari navigation/screenshots, CTest (6/6), host-runner tests (86), live Studio
inference/shell and supervised coordinator restart passed.

PyTorch 2.15.0 rejected the guest's paravirtual GPU. A separate bounded native
Studio runner uses template studio-mps and identity native-studio. The
two-episode end-to-end check completed 24 hands, two updates, and produced a
verified checkpoint and model export. The Studio is an M5 Ultra, so this result
does not establish M4 Air performance.

This host required the explicitly approved relay. It binds 192.168.64.1:18443,
accepts only the Tart guest address and passes TLS to the existing Studio
inference endpoint on port 443. Guest provider baseURL uses that hostname with
port 18443 and the guest hosts file resolves it to the gateway. The TLS
certificate and provider authentication remain enforced.

```sh
# Studio
python3 tools/tart_services.py install relay mac-studio.tail24f836.ts.net
# Client
ssh -i ~/.ssh/agent-workbench-studio -N -L 8765:127.0.0.1:8765 adric@100.84.223.112
```

The native bridge runs as com.agent-workbench.native.holdemai. Stop it before
stopping the coordinator with its policy path on the Studio:

```sh
~/.local/share/agent-workbench/native-tools/venv/bin/python tools/native_host.py \
  --policy ~/.local/share/agent-workbench/native/studio/policy.json --uninstall-service
python3 tools/tart_services.py stop relay
```
