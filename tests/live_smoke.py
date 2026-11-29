"""Opt-in real Studio workflow. Creates only disposable repositories/private servers.
Run explicitly: python3 tests/live_smoke.py. Uses the user's existing Studio config.
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from coordinator.store import Store
from coordinator.engine import Engine
from coordinator.git import Worktrees, git, register
from coordinator.service import Server, socket_path
from coordinator.private_server import PrivateServer
from coordinator.dispatch import Dispatcher

ROOT = Path(__file__).resolve().parents[1]
P = {'id': 'planner', 'role': 'planner'}
SPEC = {'acceptance': ['greet.greet("Ada") == "Hello, Ada!"', 'python3 -m unittest discover -s tests -v passes'],
        'dependencies': [], 'contracts': ['greet(name: str) -> str in greet.py'],
        'risks': ['Model/API compatibility; use a tiny task and one model request at a time'],
        'investigations': ['Read existing test and AGENTS.md before implementing']}


def main():
    runtime = Path(tempfile.mkdtemp(prefix='agent-workbench-smoke-', dir='/private/tmp'))
    print('Disposable runtime:', runtime, flush=True)
    repo = runtime / 'target'; repo.mkdir()
    git(repo, 'init', '-q'); git(repo, 'config', 'user.email', 'smoke@example.invalid'); git(repo, 'config', 'user.name', 'Workbench Smoke')
    (repo / 'tests').mkdir()
    (repo / 'tests/test_greet.py').write_text('import unittest\nfrom greet import greet\nclass Greeting(unittest.TestCase):\n def test_greeting(self):\n  self.assertEqual(greet("Ada"), "Hello, Ada!")\n')
    (repo / 'AGENTS.md').write_text('Use Python standard library only. Implement greet.py with greet(name: str) -> str. Preserve tests. Test: python3 -m unittest discover -s tests -v. Commit only greet.py, no generated artifacts. Use git -c user.name="Workbench Worker" -c user.email="worker@example.invalid" commit if identity is missing.\n')
    (repo / '.gitignore').write_text('__pycache__/\n*.pyc\n')
    git(repo, 'add', '.'); git(repo, 'commit', '-qm', 'Smoke baseline')
    state = register(repo, runtime / 'projects')
    store = Store(state / 'state.db'); engine = Engine(store, Worktrees(repo, runtime / 'worktrees'))
    caps = state / 'capabilities'; caps.mkdir(mode=0o700)
    config = {'mcp': {'servers': {}}}
    for agent, role in [('planner', 'planner'), ('worker1', 'worker'), ('reviewer', 'reviewer')]:
        cap = caps / agent; cap.write_text(store.issue(agent, role)); cap.chmod(0o600)
        config['mcp']['servers']['workbench_' + agent] = {'type': 'local', 'command': [sys.executable, '-m', 'coordinator.cli', 'mcp', '--socket', str(socket_path(state)), '--token-file', str(cap)], 'cwd': str(ROOT), 'codemode': False}
    cfg = state / 'opencode.json'; cfg.write_text(json.dumps(config)); cfg.chmod(0o600)
    server = Server(socket_path(state), engine)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    report = {'runtime': str(runtime), 'stages': [], 'model': 'studio/deepseek-v41-flash'}
    try:
        with PrivateServer(state, cfg, repo) as native:
            adapter = native.adapter; engine.adapter = adapter
            report['compatibility'] = adapter.probe()
            mcp = adapter.api('GET', '/api/mcp?location[directory]=' + str(repo))
            (state / 'mcp-status.json').write_text(json.dumps(mcp))
            # Only names/status are emitted, never generic OpenCode config.
            print('MCP status saved privately', flush=True)
            d = Dispatcher(engine, adapter)

            def turn(agent, role, directory, instruction, editing=False):
                prompt = (ROOT / 'agents' / (role + '.md')).read_text() + '\n' + instruction
                eid = d.reserve(agent, directory, prompt, editing)
                info = d.send(eid); print('Started', role, info['session'], flush=True)
                for _ in range(12):
                    try:
                        d.wait(eid, timeout=50); break
                    except (RuntimeError, subprocess.TimeoutExpired):
                        print('Still waiting through native session wait:', role, flush=True)
                else: raise RuntimeError('Smoke turn exceeded ten minutes; retained for recovery')
                messages = adapter.messages(info['session'])
                (state / (eid + '.json')).write_text(json.dumps(messages))
                report['stages'].append({'role': role, 'execution': eid, 'session': info['session']})
                return eid

            def task(tid): return engine.get_task(P, tid)
            def op(method, tid, **kwargs): return engine.call(P, method, {'task_id': tid, 'expected_version': task(tid)['version'], **kwargs})
            def review(tid):
                turn('reviewer', 'reviewer', repo, 'Review task ' + tid + '. Use workbench_reviewer_get_task and workbench_reviewer_review_evidence; then submit_review. This is a disposable greeting project. Submit a concrete verdict for the exact current revision. Do not merely describe a review.')
                if task(tid)['state'] != 'approved':
                    raise RuntimeError('Reviewer did not approve ' + tid + '; inspect retained transcript and findings')
                op('accept_task', tid)
                print('Accepted', tid, flush=True)

            turn('planner', 'planner', repo, 'Create initial plan task with task_id="plan", kind="plan", title="Greeting smoke plan", spec=' + json.dumps(SPEC) + '. Then submit_work for plan using document with acceptance, dependencies, contracts, risks, investigations. Include the scope: add greet.py only; test already exists and is failing because greet.py is missing. Goal: greet("Ada") returns "Hello, Ada!". Use your workbench_planner tools. Stop after plan submission, without requesting review; the smoke controller schedules review to keep inference serialized.')
            if task('plan')['state'] != 'awaiting_review': raise RuntimeError('Planner did not submit plan')
            review('plan')
            engine.call(P, 'create_task', {'task_id': 'greeting', 'kind': 'implementation', 'title': 'Implement greeting', 'spec': SPEC})
            op('ready_task', 'greeting'); op('assign_task', 'greeting', worker='worker1')
            worker = task('greeting')
            turn('worker1', 'worker', worker['worktree'], 'Assigned task_id="greeting". Worktree: ' + worker['worktree'] + '. Read task/memory/messages and AGENTS.md. Implement greet.py only, test, commit, submit_work with exact SHA and evidence. Use workbench_worker1 tools for coordination.', True)
            if task('greeting')['state'] != 'awaiting_review': raise RuntimeError('Worker did not submit deliverable')
            review('greeting')
            engine.call(P, 'create_task', {'task_id': 'integration', 'kind': 'integration', 'title': 'Integrate greeting', 'spec': SPEC, 'dependencies': ['greeting']})
            candidate = op('prepare_integration', 'integration', source_task='greeting')
            checks = subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests', '-v'], cwd=candidate['worktree'], capture_output=True, text=True)
            if checks.returncode: raise RuntimeError('Combined tests failed')
            op('submit_integration', 'integration', tests=['python3 -m unittest discover -s tests -v\n' + checks.stderr], risks=[])
            review('integration'); op('integrate', 'integration')
            report['result'] = 'passed'
            report['revision'] = git(repo, 'rev-parse', 'HEAD')
            report['checks'] = checks.stderr
            print('Live Studio workflow PASSED', flush=True)
    except BaseException as e:
        report['result'] = 'failed'; report['failure'] = type(e).__name__ + ': ' + str(e)
        raise
    finally:
        (runtime / 'report.json').write_text(json.dumps(report, indent=2))
        server.shutdown(); server.server_close(); thread.join()
        (socket_path(state)).unlink(missing_ok=True)
        print('Evidence:', runtime / 'report.json', flush=True)


if __name__ == '__main__': main()
