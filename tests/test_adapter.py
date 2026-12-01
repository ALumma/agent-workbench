import json
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from coordinator.store import Store, GateError
from coordinator.engine import Engine
from coordinator.git import git
from coordinator.dispatch import Dispatcher
from coordinator.opencode import OpenCode
from coordinator.service import Server, socket_path
from test_workflow import FakeOpenCode, P, W, R, WorkflowFixture


class Adapter(unittest.TestCase):
    def test_roles_can_use_native_tools_and_only_their_own_bridge(self):
        from fnmatch import fnmatchcase
        class Capture(OpenCode):
            def api(self, method, path, body=None, timeout=40):
                return body
        for role, agent in [('reviewer', 'reviewer'), ('planner', 'planner'), ('worker', 'worker1')]:
            rules = Capture().create_session('sesx', '/tmp', role, agent_id=agent)['permissions']
            for action in ['shell', 'webfetch', 'edit', 'read', 'execute', 'custom_plugin',
                           f'workbench_{agent}_read_memory', 'workbench_operator_launch_agent']:
                effects = [r['effect'] for r in rules if fnmatchcase(action, r['action'])]
                self.assertEqual(effects[-1], 'deny' if action.startswith('workbench_operator_') else 'allow')

    def test_schema_probe_fails_closed(self):
        class Capture(OpenCode):
            def api(self, *args, **kwargs): return {'version': '2.3.0'}
        with self.assertRaisesRegex(GateError, 'pinned'): Capture().probe()

    def test_history_reconciliation_follows_pages(self):
        class Capture(OpenCode):
            def api(self, method, path, body=None, timeout=40):
                if path.endswith('/inbox'): return {'data': []}
                if 'cursor=' in path: return {'data': [{'id': 'msg_target'}], 'cursor': {}}
                return {'data': [{'id': 'msg_other'}], 'cursor': {'next': 'page 2'}}
        self.assertTrue(Capture().locate_input('sesx', 'msg_target'))

    def test_socket_short_and_project_specific(self):
        a = socket_path('/a/' + 'long-project-name' * 30)
        b = socket_path('/b/' + 'long-project-name' * 30)
        self.assertLess(len(str(a).encode()), 104); self.assertNotEqual(a, b)

    def test_mcp_bridge_negotiates_and_authorizes(self):
        with tempfile.TemporaryDirectory(dir=tempfile.gettempdir()) as tmp:
            root = Path(tmp); store = Store(root / 'state.db'); cap = root / 'cap'
            cap.write_text(store.issue('reviewer', 'reviewer')); cap.chmod(0o600)
            path = socket_path(root)
            server = Server(path, Engine(store))
            thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
            try:
                messages = [
                    {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-11-25'}},
                    {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
                    {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'},
                    {'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call', 'params': {'name': 'create_task', 'arguments': {}}}]
                p = subprocess.run([sys.executable, '-m', 'coordinator.cli', 'mcp', '--socket', str(path), '--token-file', str(cap)], input='\n'.join(map(json.dumps, messages)) + '\n', capture_output=True, text=True, timeout=10)
                self.assertEqual(p.returncode, 0)
                replies = [json.loads(line) for line in p.stdout.splitlines()]
                self.assertEqual(len(replies), 3)
                self.assertEqual(replies[0]['result']['protocolVersion'], '2025-11-25')
                names = [t['name'] for t in replies[1]['result']['tools']]
                self.assertIn('submit_review', names); self.assertNotIn('accept_task', names)
                self.assertTrue(replies[2]['result']['isError'])
            finally:
                server.shutdown(); server.server_close(); thread.join(); path.unlink(missing_ok=True)

    def test_duplicate_start_preserves_active_password(self):
        import fcntl
        from coordinator.private_server import PrivateServer
        with tempfile.TemporaryDirectory(dir=tempfile.gettempdir()) as tmp:
            root = Path(tmp); password = root / 'private-server.password'; password.write_text('sentinel')
            with (root / 'private-server.lock').open('w') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with self.assertRaisesRegex(GateError, 'already owns'):
                    PrivateServer(root, root / 'config.json', root).__enter__()
                self.assertEqual(password.read_text(), 'sentinel')


class QueueRecovery(WorkflowFixture):
    # Reuse real Git/state fixtures and core workflow helper methods.
    def test_child_queued_until_planner_slot_released(self):
        fake = FakeOpenCode(); d = Dispatcher(self.e, fake)
        planner = d.reserve('planner', self.repo, 'plan')
        child = d.reserve('worker1', self.repo, 'implement', True, queue=True)
        with self.assertRaisesRegex(GateError, 'concurrency'): d.send(child)
        d.send(planner); d.wait(planner)
        d.send(child); d.wait(child)
        self.assertEqual(len(fake.prompts), 2)

    def test_queued_dispatch_is_durable_and_not_duplicated(self):
        fake = FakeOpenCode(); d = Dispatcher(self.e, fake)
        child = d.reserve('worker1', self.repo, 'implement', True, queue=True)
        d = Dispatcher(Engine(Store(self.store.path), self.trees), fake)
        d.send(child)
        with self.assertRaises(GateError): d.send(child)
        self.assertEqual(len(fake.prompts), 1)

    def test_service_queue_wakes_after_idle_event(self):
        fake = FakeOpenCode(); d = Dispatcher(self.e, fake)
        planner = d.reserve('planner', self.repo, 'plan')
        child = d.reserve('worker1', self.repo, 'work', True, queue=True)
        self.e._run_execution(d, child)
        d.send(planner); d.wait(planner)
        # Event-driven wait for child's idle, never a sleep/polling loop.
        after = 0
        for _ in range(10):
            rows = self.store.events(after, timeout=2)
            if rows: after = rows[-1]['seq']
            if any(r['kind'] == 'execution.idle' and child in r['body'] for r in rows): break
        else: self.fail('Queued child did not run after planner released capacity')
        self.assertEqual(len(fake.prompts), 2)

    def test_new_worktree_gets_new_session(self):
        fake = FakeOpenCode(); d = Dispatcher(self.e, fake)
        first = d.reserve('worker1', self.repo, 'first', True); d.send(first); d.wait(first)
        second = d.reserve('worker1', self.repo / 'different', 'second', True); d.send(second); d.wait(second)
        self.assertEqual(len(fake.creates), 2)
        self.assertNotEqual(fake.creates[0], fake.creates[1])

    def test_same_worktree_resumes_existing_session(self):
        fake = FakeOpenCode(); d = Dispatcher(self.e, fake)
        first = d.reserve('worker1', self.repo, 'first', True); d.send(first); d.wait(first)
        second = d.reserve('worker1', self.repo, 'revision', True); d.send(second); d.wait(second)
        self.assertEqual(len(fake.creates), 1)

    def test_partial_worker_idle_is_failed_not_accepted(self):
        self.plan(); self.assigned()
        fake = FakeOpenCode(); d = Dispatcher(self.e, fake)
        child = d.reserve('worker1', self.repo, 'work', True, queue=True, task_id='code')
        self.e._run_execution(d, child)
        after = 0
        for _ in range(10):
            rows = self.store.events(after, timeout=2)
            if rows: after = rows[-1]['seq']
            if any(r['kind'] == 'execution.incomplete' for r in rows): break
        else: self.fail('Incomplete worker did not produce recovery event')
        self.assertEqual(self.task('code')['state'], 'failed')

    def test_resume_does_not_duplicate_live_runner(self):
        self.plan(); self.assigned()
        fake = FakeOpenCode(); d = Dispatcher(self.e, fake)
        planner = d.reserve('planner', self.repo, 'hold slot')
        child = d.reserve('worker1', self.repo, 'work', True, queue=True, task_id='code')
        self.e._run_execution(d, child); self.e._run_execution(d, child)
        d.send(planner); d.wait(planner)
        after = 0
        for _ in range(10):
            rows = self.store.events(after, timeout=2)
            if rows: after = rows[-1]['seq']
            if any(r['kind'] == 'execution.incomplete' for r in rows): break
        self.assertEqual(self.task('code')['failures'], 1)
        self.assertEqual(len(fake.prompts), 2)

    def test_worker_capacity_does_not_block_reviewer_queue(self):
        fake = FakeOpenCode(); self.e.adapter = fake; self.e.max_workers = 1; self.e.max_requests = 2
        d = Dispatcher(self.e, fake)
        first = d.reserve('worker1', self.repo, 'first worker', True)
        d.send(first)
        second = d.reserve('worker2', self.repo, 'second worker', True, queue=True)
        reviewer = d.reserve('reviewer', self.repo, 'independent review', queue=True)
        with self.assertRaisesRegex(GateError, 'Worker concurrency'):
            d.send(second)
        self.e._run_execution(d, second)
        self.e._run_execution(d, reviewer)
        def state(eid):
            with self.store.connect() as db:
                return db.execute('SELECT state FROM executions WHERE id=?', (eid,)).fetchone()[0]
        with self.store.condition:
            self.assertTrue(self.store.condition.wait_for(lambda: state(reviewer)=='idle', timeout=2))
        self.assertEqual(state(second), 'queued')
        d.wait(first)
        with self.store.condition:
            self.assertTrue(self.store.condition.wait_for(lambda: second not in self.e._running and reviewer not in self.e._running, timeout=2))
        self.assertEqual(state(second), 'idle')

    def test_operator_can_cancel_queued_turn_before_dispatch(self):
        fake = FakeOpenCode(); self.e.adapter = fake; d = Dispatcher(self.e, fake)
        eid = d.reserve('worker1', self.repo, 'work', True, queue=True)
        result = self.e.call({'id':'operator','role':'operator'}, 'interrupt_execution', {'execution': eid, 'reason': 'cancel queued turn'})
        self.assertEqual(result['state'], 'interrupted')
        self.e._run_execution(d, eid)
        with self.store.condition:
            self.assertTrue(self.store.condition.wait_for(lambda: eid not in self.e._running, timeout=2))
        self.assertEqual(fake.prompts, [])

    def test_resubmission_keeps_immutable_artifact_history(self):
        self.plan(); self.assigned(); self.submit()
        first = self.task('code')['submissions'][0]
        self.op(R, 'submit_review', 'code', revision=self.task('code')['revision'], verdict='approve', findings=[])
        t = self.task('code')
        self.op(W, 'submit_work', 'code', revision=t['revision'], files=['code.txt'], tests=['new test evidence'], rationale='new rationale', risks=[])
        rows = self.task('code')['submissions']
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0], first)
        self.assertNotEqual(rows[0]['artifact'], rows[1]['artifact'])
        with self.assertRaises(GateError): self.op(P, 'accept_task', 'code')

    def test_integration_changes_requested_has_bounded_revision_path(self):
        self.plan(); self.assigned(); self.submit(); self.review_accept('code')
        spec = {'acceptance': ['combined passes'], 'dependencies': [], 'contracts': [], 'risks': [], 'investigations': []}
        self.call(P, 'create_task', task_id='merge', kind='integration', title='Integrate', spec=spec)
        self.op(P, 'prepare_integration', 'merge', source_task='code')
        self.op(P, 'submit_integration', 'merge', tests=['combined passes'], risks=[])
        self.op(R, 'submit_review', 'merge', revision=self.task('merge')['revision'], verdict='changes_requested', findings=[{'severity':'high','blocking':True,'evidence':'need a second combined check'}])
        self.op(P, 'prepare_integration', 'merge', source_task='code')
        self.op(P, 'submit_integration', 'merge', tests=['second combined check passes'], risks=[])
        self.review_accept('merge')
        self.assertEqual(len(self.task('merge')['submissions']), 2)

    def test_child_idle_resumes_planner_through_event(self):
        self.plan(); t = self.assigned()
        fake = FakeOpenCode(); d = Dispatcher(self.e, fake)
        original = d.reserve('planner', self.repo, 'initial planner turn')
        child = d.reserve('worker1', t['worktree'], 'work', True, queue=True, task_id='code', parent='planner')
        self.e._run_execution(d, child)
        d.send(original); d.wait(original)
        after = 0
        for _ in range(15):
            rows = self.store.events(after, timeout=2)
            if rows: after = rows[-1]['seq']
            if any(r['kind'] == 'execution.idle' and r['author'] == 'planner' and json.loads(r['body'])['execution'] != original for r in rows): break
        else: self.fail('Planner did not resume after child completion event')
        self.assertEqual(len(fake.prompts), 3)
        self.assertEqual(self.task('code')['state'], 'failed')

    def test_unrelated_integration_ancestry_is_rejected(self):
        self.plan(); self.assigned(); self.submit(); self.review_accept('code')
        tree = git(self.repo, 'rev-parse', 'HEAD^{tree}')
        unrelated = subprocess.check_output(['git', '-C', str(self.repo), 'commit-tree', tree, '-m', 'unrelated root'], text=True).strip()
        git(self.repo, 'checkout', '--detach', unrelated)
        spec = {'acceptance': ['combined passes'], 'dependencies': [], 'contracts': [], 'risks': [], 'investigations': []}
        self.call(P, 'create_task', task_id='merge', kind='integration', title='Integrate', spec=spec)
        with self.assertRaises(subprocess.CalledProcessError): self.op(P, 'prepare_integration', 'merge', source_task='code')
        self.assertEqual(self.task('merge')['state'], 'planned')

    def test_idle_wait_timeout_reattaches_without_redispatch(self):
        from coordinator.opencode import RequestTimeout
        class SlowFake(FakeOpenCode):
            waits = 0
            def wait(self, session, timeout):
                self.waits += 1
                if self.waits == 1: raise RequestTimeout('still running')
                return {'id': session, 'outcome': 'succeeded'}
        fake = SlowFake(); d = Dispatcher(self.e, fake)
        eid = d.reserve('worker1', self.repo, 'work', True, queue=True)
        self.e._run_execution(d, eid)
        after = 0
        for _ in range(10):
            rows = self.store.events(after, timeout=2)
            if rows: after = rows[-1]['seq']
            if any(r['kind'] == 'execution.idle' and eid in r['body'] for r in rows): break
        else: self.fail('Native waiter did not reattach after timeout')
        self.assertEqual(fake.waits, 2)
        self.assertEqual(len(fake.prompts), 1)

    def test_review_approval_cannot_be_self_authored(self):
        self.plan(); self.assigned(); self.submit()
        with self.assertRaises(GateError): self.op(W, 'submit_review', 'code', revision=self.task('code')['revision'], verdict='approve', findings=[])

    def test_integration_recovery_after_git_fast_forward(self):
        self.plan(); self.assigned(); self.submit(); self.review_accept('code')
        self.call(P, 'create_task', task_id='merge', kind='integration', title='Integrate', spec={'acceptance': [], 'dependencies': [], 'contracts': [], 'risks': [], 'investigations': []})
        self.op(P, 'prepare_integration', 'merge', source_task='code')
        self.op(P, 'submit_integration', 'merge', tests=['combined passes'], risks=[]); self.review_accept('merge')
        self.trees.integrate(self.task('merge'))  # simulate Git success + DB crash
        self.op(P, 'integrate', 'merge')
        self.assertEqual(self.task('merge')['state'], 'integrated')


if __name__ == '__main__': unittest.main()

class TerminalSubmission(WorkflowFixture):
    def test_worker_submission_requests_native_turn_end_after_commit(self):
        import threading
        import time
        self.plan()
        self.assigned()
        self.op(W, 'start_task', 'code')
        task = self.e.get_task(P, 'code')
        branch = task['worktree']
        Path(branch, 'change.txt').write_text('implementation\n')
        git(branch, 'add', 'change.txt')
        git(branch, 'commit', '-qm', 'implement')
        revision = git(branch, 'rev-parse', 'HEAD')
        completed = threading.Event()
        observed = []
        class Adapter:
            def api(adapter, method, path):
                with self.store.connect() as db:
                    state = db.execute("SELECT state FROM tasks WHERE id='code'").fetchone()[0]
                observed.append((method, path, state))
                completed.set()
        self.e.adapter = Adapter()
        with self.store.tx() as db:
            db.execute('INSERT INTO executions VALUES(?,?,?,?,?,?)',
                       ('run', 'worker1', 'native-session', 'sent',
                        json.dumps({'task_id':'code','role':'worker'}), time.time()))
        result = self.e.submit_work(W, 'code', task['version'], revision=revision,
                                    files=['change.txt'], tests=['passed'],
                                    rationale='Complete tested change', risks=[])
        self.assertTrue(completed.wait(2))
        self.assertEqual(observed, [('POST','/api/session/native-session/interrupt','awaiting_review')])
        self.assertEqual(result['state'], 'awaiting_review')
        cursor = 0
        for _ in range(10):
            events = self.store.events(cursor, timeout=.2)
            if events:
                cursor = events[-1]['seq']
            if any(event['kind'] == 'execution.turn_close_requested' for event in events):
                break
        else:
            self.fail('Native turn-close acknowledgement was not recorded')
