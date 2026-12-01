"""Opt-in native submission/turn-close smoke in a disposable repository."""
import json
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from coordinator.dispatch import Dispatcher
from coordinator.git import git
from coordinator.private_server import PrivateServer
from coordinator.service import Server, socket_path
from test_workflow import WorkflowFixture, P, W


def main():
    fixture = WorkflowFixture()
    fixture.setUp()
    try:
        fixture.plan()
        fixture.assigned()
        fixture.op(W, 'start_task', 'code')
        task = fixture.task('code')
        worktree = Path(task['worktree'])
        (worktree / 'code.txt').write_text('verified implementation\n')
        git(worktree, 'add', 'code.txt')
        git(worktree, 'commit', '-qm', 'implement')
        revision = git(worktree, 'rev-parse', 'HEAD')
        with tempfile.TemporaryDirectory(prefix='awb-native-terminal-') as tmp:
            root = Path(tmp)
            capability = root / 'worker.cap'
            capability.write_text(fixture.store.issue('worker1', 'worker'))
            capability.chmod(0o600)
            socket = socket_path(fixture.store.path.parent)
            rpc = Server(socket, fixture.e)
            thread = threading.Thread(target=rpc.serve_forever, daemon=True)
            thread.start()
            config = {'providers': {'studio': {'models': {'deepseek-v41-flash': {
                'limit': {'output': 2048}, 'body': {'temperature': 0, 'reasoning_effort': 'none',
                    'chat_template_kwargs': {'enable_thinking': False}, 'max_tokens': 2048}}}}},
                'mcp': {'servers': {'workbench_worker1': {'type': 'local',
                    'command': [sys.executable, '-m', 'coordinator.cli', 'mcp', '--socket', str(socket), '--token-file', str(capability)],
                    'cwd': str(Path(__file__).resolve().parents[1]), 'codemode': False}}}}
            cfg = root / 'opencode.json'
            cfg.write_text(json.dumps(config))
            try:
                with PrivateServer(root, cfg, root) as native:
                    adapter = native.adapter
                    def create(session, directory, role, **kwargs):
                        adapter.ensure_mcp(directory, 'worker1')
                        return adapter.api('POST', '/api/session', {'id': session, 'agent': 'build',
                            'location': {'directory': str(directory)},
                            'model': {'providerID': 'studio', 'id': 'deepseek-v41-flash'},
                            'permissions': [{'action': '*', 'resource': '*', 'effect': 'deny'},
                                {'action': 'workbench_worker1_submit_work', 'resource': '*', 'effect': 'allow'}]})
                    adapter.create_session = create
                    fixture.e.adapter = adapter
                    payload = {'task_id': 'code', 'expected_version': task['version'], 'revision': revision,
                               'files': ['code.txt'], 'tests': ['Verified test fixture'],
                               'rationale': 'Complete tiny deliverable', 'risks': []}
                    prompt = 'Call workbench_worker1_submit_work exactly once with these arguments. End after submission. ' + json.dumps(payload)
                    dispatcher = Dispatcher(fixture.e, adapter)
                    execution = dispatcher.reserve('worker1', worktree, prompt, editing=True, queue=True, task_id='code')
                    fixture.e._run_execution(dispatcher, execution)
                    deadline = time.monotonic() + 120
                    cursor = 0
                    while time.monotonic() < deadline:
                        events = fixture.store.events(cursor, timeout=5)
                        if events:
                            cursor = events[-1]['seq']
                        with fixture.store.connect() as db:
                            row = db.execute('SELECT state FROM executions WHERE id=?', (execution,)).fetchone()
                        if row[0] == 'idle':
                            break
                    else:
                        raise RuntimeError('Native turn did not reach confirmed idle')
                    assert fixture.task('code')['state'] == 'awaiting_review'
                    with fixture.store.connect() as db:
                        closes = db.execute("SELECT count(*) FROM events WHERE kind='execution.turn_close_requested'").fetchone()[0]
                        active = db.execute("SELECT count(*) FROM executions WHERE state IN ('queued','reserved','sent','uncertain')").fetchone()[0]
                    assert closes == 1 and active == 0
                    print(json.dumps({'submission': 'persisted', 'task': 'awaiting_review',
                                      'native_idle': 'confirmed', 'active_requests': active,
                                      'turn_close_requests': closes}), flush=True)
            finally:
                rpc.shutdown()
                rpc.server_close()
                socket.unlink(missing_ok=True)
    finally:
        fixture.tearDown()


if __name__ == '__main__':
    main()
