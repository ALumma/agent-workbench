import argparse
import json
import os
import sys
from pathlib import Path
from .store import Store, GateError
from .engine import Engine
from .git import register, Worktrees
from .opencode import OpenCode
from . import service, mcp

DEFAULT_STATE = '~/.local/share/agent-workbench/projects'


def load(state):
    state = Path(state).expanduser().resolve()
    identity = json.loads((state / 'project.json').read_text())
    config_path = state / 'settings.json'
    config = json.loads(config_path.read_text()) if config_path.exists() else {}
    connection = state / 'connection.json'
    if connection.exists():
        config.update(json.loads(connection.read_text()))
    store = Store(state / 'state.db')
    trees = Worktrees(identity['repository'], config.get('worktrees', str(Path.home() / 'Developer/agent-worktrees' / identity['id'])))
    engine = Engine(store, trees, config.get('max_workers', 3), config.get('max_requests', 2))
    engine.planner_context_budget = config.get('planner_context_budget', 32768)
    engine.integration_checks = config.get('integration_checks', [])
    engine.mechanical_integration_paths = config.get('mechanical_integration_paths', [])
    engine.adapter = OpenCode(server=config.get('opencode_server'), password_file=config.get('opencode_password_file'), mcp_config_file=state / 'opencode.json' if (state / 'opencode.json').exists() else None)
    return state, engine


def main():
    p = argparse.ArgumentParser(description='Review-gated OpenCode workbench; no global service changes')
    sub = p.add_subparsers(dest='command', required=True)
    r = sub.add_parser('register'); r.add_argument('repository'); r.add_argument('--state-root', default=DEFAULT_STATE); r.add_argument('--worktrees')
    r = sub.add_parser('issue'); r.add_argument('state'); r.add_argument('agent'); r.add_argument('role', choices=['planner', 'worker', 'reviewer', 'operator', 'host'])
    r = sub.add_parser('start'); r.add_argument('state'); r.add_argument('--fresh', action='store_true')
    r = sub.add_parser('call'); r.add_argument('state'); r.add_argument('agent'); r.add_argument('method'); r.add_argument('--args', default='{}')
    r = sub.add_parser('mcp'); r.add_argument('--socket', required=True); r.add_argument('--token-file', required=True)
    r = sub.add_parser('diagnose'); r.add_argument('state'); r.add_argument('--execution')
    r = sub.add_parser('health'); r.add_argument('state')
    r = sub.add_parser('status'); r.add_argument('state')
    sub.add_parser('probe')
    r = sub.add_parser('backup'); r.add_argument('state'); r.add_argument('destination')
    r = sub.add_parser('bridge-config'); r.add_argument('state'); r.add_argument('agents', nargs='+')
    r = sub.add_parser('dispatch'); r.add_argument('state'); r.add_argument('agent'); r.add_argument('directory'); r.add_argument('prompt_file'); r.add_argument('--editing', action='store_true'); r.add_argument('--fresh-session', action='store_true')
    for name in ('wait', 'reconcile', 'deliver-message', 'reconcile-message'):
        r = sub.add_parser(name); r.add_argument('state'); r.add_argument('id')
    a = p.parse_args()
    try:
        if a.command == 'health':
            from .health import report
            print(report(a.state)); return
        if a.command == 'mcp':
            mcp.run(a.socket, a.token_file); return
        if a.command == 'probe':
            print(json.dumps(OpenCode().probe(), indent=2)); return
        if a.command == 'register':
            state = register(a.repository, a.state_root)
            if a.worktrees:
                (state / 'settings.json').write_text(json.dumps({'worktrees': str(Path(a.worktrees).expanduser().resolve())}))
            Store(state / 'state.db')
            print(state); return
        state, engine = load(a.state)
        if a.command == 'diagnose':
            from .diagnostics import report
            print(report(engine, a.execution))
            return
        if a.command == 'issue':
            token = engine.store.issue(a.agent, a.role)
            caps = state / 'capabilities'; caps.mkdir(mode=0o700, exist_ok=True)
            target = caps / a.agent
            # Restrict agent identifier before filesystem write.
            import re
            if not re.fullmatch(r'[A-Za-z0-9_-]+', a.agent):
                raise GateError('Unsafe agent ID')
            fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, 'w') as f:
                f.write(token)
            print(json.dumps({'agent': a.agent, 'role': a.role, 'capability_file': str(target)}))
        elif a.command == 'start':
            from .private_server import PrivateServer
            cfg = state / 'opencode.json'
            if not cfg.is_file():
                raise GateError('Run bridge-config first')
            with PrivateServer(state, cfg, engine.worktrees.repo) as native:
                service.recover_socket(service.socket_path(state))
                if a.fresh:
                    if service.socket_path(state).exists():
                        raise GateError("Existing coordinator socket; check for a stale or active service first")
                    print("Archived previous run at", engine.store.archive_run(), flush=True)
                engine.adapter = native.adapter
                connection = state / 'connection.json'
                connection.write_text(json.dumps({'opencode_server': native.url, 'opencode_password_file': str(native.adapter.password_file)}))
                connection.chmod(0o600)
                print(json.dumps({'coordinator_socket': str(service.socket_path(state)), 'opencode_server': native.url}), flush=True)
                try:
                    import signal
                    def stop(signum, frame):
                        raise KeyboardInterrupt
                    previous = signal.signal(signal.SIGTERM, stop)
                    try:
                        service.serve(service.socket_path(state), engine)
                    finally:
                        signal.signal(signal.SIGTERM, previous)
                finally:
                    connection.unlink(missing_ok=True)
        elif a.command == 'call':
            token = (state / 'capabilities' / a.agent).read_text().strip()
            print(json.dumps(service.request(service.socket_path(state), token, a.method, json.loads(a.args)), indent=2))
        elif a.command == 'status':
            with engine.store.connect() as db:
                print(json.dumps({'tasks': [dict(r) for r in db.execute('SELECT id,kind,state,version,owner,revision FROM tasks')],
                                  'executions': [dict(r) for r in db.execute('SELECT id,agent,session,state FROM executions')],
                                  'messages': [dict(r) for r in db.execute('SELECT id,sender,recipient,status FROM messages')]}, indent=2))
        elif a.command == 'backup':
            import sqlite3
            from contextlib import closing
            destination = Path(a.destination).expanduser()
            if destination.exists():
                raise GateError('Backup destination already exists')
            with engine.store.connect() as source, closing(sqlite3.connect(destination)) as target:
                source.backup(target)
            destination.chmod(0o600)
            print(destination)
        elif a.command == 'bridge-config':
            root = Path(__file__).resolve().parent.parent
            configs = {}
            for agent in a.agents:
                cap = state / 'capabilities' / agent
                if not cap.is_file():
                    raise GateError('Issue agent capability first')
                configs['workbench_' + agent] = {'type': 'local', 'command': [sys.executable, '-m', 'coordinator.cli', 'mcp', '--socket', str(service.socket_path(state)), '--token-file', str(cap)], 'cwd': str(root), 'codemode': False}
            target = state / 'opencode.json'
            target.write_text(json.dumps({'mcp': {'servers': configs}}, indent=2))
            target.chmod(0o600)
            print(target)
        else:
            if a.command == 'dispatch':
                token = (state / 'capabilities' / 'operator').read_text().strip()
                value = service.request(service.socket_path(state), token, 'launch_agent', {'agent': a.agent, 'directory': a.directory, 'text': Path(a.prompt_file).read_text(), 'editing': a.editing, 'fresh_session': a.fresh_session})
            else:
                token = (state / 'capabilities' / 'operator').read_text().strip()
                if a.command == 'wait':
                    method, args = 'wait_execution', {'execution': a.id}
                elif a.command == 'reconcile':
                    method, args = 'reconcile_execution', {'execution': a.id}
                else:
                    method, args = 'deliver_message', {'message_id': a.id, 'reconcile': a.command == 'reconcile-message'}
                value = service.request(service.socket_path(state), token, method, args)
            print(json.dumps(value, indent=2))
    except KeyboardInterrupt:
        sys.exit(130)
    except (GateError, OSError, ValueError, RuntimeError) as e:
        print(str(e), file=sys.stderr); sys.exit(1)


if __name__ == '__main__':
    main()
