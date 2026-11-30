import json
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from coordinator.store import Store, GateError
from coordinator.engine import Engine
from coordinator.git import Worktrees, git, register
from coordinator.dispatch import Dispatcher
from coordinator.service import Server, request, catalog

SPEC = {'acceptance': ['test passes'], 'dependencies': [], 'contracts': ['stable API'], 'risks': [], 'investigations': []}
P = {'id': 'planner', 'role': 'planner'}
W = {'id': 'worker1', 'role': 'worker'}
R = {'id': 'reviewer', 'role': 'reviewer'}


class FakeOpenCode:
    def __init__(self):
        self.inputs = set(); self.creates = []; self.prompts = []; self.lose_ack = False

    def create_session(self, session, directory, role, **kwargs):
        self.creates.append(session)

    def prompt(self, session, mid, text, resume=True):
        self.inputs.add((session, mid)); self.prompts.append((session, mid, resume))
        if self.lose_ack:
            raise OSError('simulated lost acknowledgement')

    def locate_input(self, session, mid):
        return (session, mid) in self.inputs

    def wait(self, session, timeout):
        return {'id': session, 'outcome': 'succeeded'}


class WorkflowFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.repo = root / 'repo'; self.repo.mkdir()
        git(self.repo, 'init', '-q')
        git(self.repo, 'config', 'user.email', 'test@example.invalid')
        git(self.repo, 'config', 'user.name', 'Workbench Test')
        (self.repo / 'base.txt').write_text('base\n')
        git(self.repo, 'add', '.'); git(self.repo, 'commit', '-qm', 'base')
        self.store = Store(root / 'state' / 'state.db')
        self.trees = Worktrees(self.repo, root / 'trees')
        self.e = Engine(self.store, self.trees)
        self.tokens = {a['id']: self.store.issue(a['id'], a['role']) for a in (P, W, R)}
        self.store.issue('worker2', 'worker')

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, who, method, **kw):
        return self.e.call(who, method, kw)

    def task(self, task_id):
        return self.call(P, 'get_task', task_id=task_id)

    def op(self, who, method, task_id, **kw):
        return self.call(who, method, task_id=task_id, expected_version=self.task(task_id)['version'], **kw)

    def plan(self):
        self.call(P, 'create_task', task_id='plan', kind='plan', title='Initial plan', spec=SPEC)
        self.op(P, 'submit_work', 'plan', document=SPEC)
        self.review_accept('plan')

    def review_accept(self, tid):
        self.op(R, 'submit_review', tid, revision=self.task(tid)['revision'], verdict='approve', findings=[])
        self.op(P, 'accept_task', tid)

    def assigned(self, tid='code', worker='worker1', deps=None):
        self.call(P, 'create_task', task_id=tid, kind='implementation', title=tid, spec=SPEC, dependencies=deps)
        self.op(P, 'ready_task', tid)
        return self.op(P, 'assign_task', tid, worker=worker)

    def submit(self, tid='code', worker=W):
        self.op(worker, 'start_task', tid)
        t = self.task(tid)
        (Path(t['worktree']) / (tid + '.txt')).write_text(tid + '\n')
        git(t['worktree'], 'add', '.'); git(t['worktree'], 'commit', '-qm', tid)
        return self.op(worker, 'submit_work', tid, revision=git(t['worktree'], 'rev-parse', 'HEAD'), files=[tid + '.txt'], tests=['actual test command: passes'], rationale='minimal change; alternative rejected', risks=[])



class Workflow(WorkflowFixture):
    def test_unreviewed_cannot_accept(self):
        self.plan(); self.assigned(); self.submit()
        with self.assertRaisesRegex(GateError, 'Mandatory review'):
            self.op(P, 'accept_task', 'code')

    def test_changed_revision_invalidates_approval(self):
        self.plan(); self.assigned(); self.submit()
        self.op(R, 'submit_review', 'code', revision=self.task('code')['revision'], verdict='approve', findings=[])
        t = self.task('code'); (Path(t['worktree']) / 'code.txt').write_text('changed\n')
        git(t['worktree'], 'commit', '-qam', 'changed')
        with self.assertRaises(GateError): self.op(P, 'accept_task', 'code')
        self.op(W, 'submit_work', 'code', revision=git(t['worktree'], 'rev-parse', 'HEAD'), files=['code.txt'], tests=['pass'], rationale='revision', risks=[])
        with self.assertRaises(GateError): self.op(P, 'accept_task', 'code')

    def test_dependency_enforced(self):
        self.plan(); self.assigned('first')
        self.call(P, 'create_task', task_id='second', kind='implementation', title='Second', spec=SPEC, dependencies=['first'])
        with self.assertRaisesRegex(GateError, 'Dependency not accepted'): self.op(P, 'ready_task', 'second')

    def test_missing_dependency_and_cycle(self):
        self.plan()
        for dep in ('unknown', 'new'):
            with self.assertRaises(GateError): self.call(P, 'create_task', task_id='new', kind='implementation', title='x', spec=SPEC, dependencies=[dep])

    def test_plan_mandatory_and_revision_closes_gate(self):
        with self.assertRaises(GateError): self.assigned()
        self.plan()
        self.op(P, 'submit_work', 'plan', document={**SPEC, 'risks': ['new risk']})
        self.call(P, 'create_task', task_id='code', kind='implementation', title='Code', spec=SPEC)
        with self.assertRaises(GateError): self.op(P, 'ready_task', 'code')

    def test_roles_and_stale_versions(self):
        self.plan()
        with self.assertRaisesRegex(GateError, 'Role'): self.call(W, 'create_task', task_id='x', kind='plan', title='x', spec=SPEC)
        with self.assertRaisesRegex(GateError, 'Role'): self.call(P, 'submit_review', task_id='plan', expected_version=0, revision='a', verdict='approve', findings=[])
        self.assigned()
        with self.assertRaisesRegex(GateError, 'Stale'): self.call(W, 'start_task', task_id='code', expected_version=0)

    def test_exact_owner(self):
        self.plan(); self.assigned()
        with self.assertRaisesRegex(GateError, 'owner'): self.op({'id': 'worker2', 'role': 'worker'}, 'start_task', 'code')

    def test_worktrees_are_isolated_and_worker_bounded(self):
        self.plan(); a = self.assigned('one'); b = self.assigned('two', 'worker2')
        self.assertNotEqual(a['worktree'], b['worktree']); self.assertNotEqual(a['branch'], b['branch'])
        (Path(a['worktree']) / 'private.txt').write_text('one')
        self.assertFalse((Path(b['worktree']) / 'private.txt').exists())
        self.call(P, 'create_task', task_id='three', kind='implementation', title='three', spec=SPEC)
        self.op(P, 'ready_task', 'three')
        with self.assertRaises(GateError): self.op(P, 'assign_task', 'three', worker='worker1')

    def test_review_continues_after_five_rejections(self):
        self.plan(); self.assigned(); self.submit()
        for n in range(5):
            self.op(R, 'submit_review', 'code', revision=self.task('code')['revision'], verdict='changes_requested', findings=[{'severity': 'high', 'blocking': True, 'evidence': 'missing case'}])
            if n < 4:
                self.op(W, 'start_task', 'code')
                t = self.task('code')
                self.op(W, 'submit_work', 'code', revision=t['revision'], files=['code.txt'], tests=['pass'], rationale='explanation', risks=[])
        self.assertEqual(self.task('code')['state'], 'changes_requested')

    def test_blocking_findings_prevent_approval(self):
        self.plan(); self.assigned(); self.submit()
        with self.assertRaises(GateError): self.op(R, 'submit_review', 'code', revision=self.task('code')['revision'], verdict='approve', findings=[{'severity': 'high', 'blocking': True, 'evidence': 'bug'}])

    def test_repeated_worker_recovery(self):
        self.plan(); self.assigned()
        for n in range(5):
            self.op(P, 'set_status', 'code', state='failed', reason='worker failed')
            if n < 4: self.op(P, 'retry_task', 'code')
        self.op(P, 'retry_task', 'code')

    def test_rejected_plan_requires_changed_document_on_same_id(self):
        self.call(P, 'create_task', task_id='plan', kind='plan', title='Plan', spec=SPEC)
        self.op(P, 'submit_work', 'plan', document=SPEC)
        self.op(R, 'submit_review', 'plan', revision=self.task('plan')['revision'],
                verdict='changes_requested', findings=[])
        with self.assertRaisesRegex(GateError, 'Revise current plan'):
            self.call(P, 'create_task', task_id='plan2', kind='plan', title='Replacement', spec=SPEC)
        with self.assertRaisesRegex(GateError, 'Change the plan document'):
            self.op(P, 'submit_work', 'plan', document=SPEC)
        self.op(P, 'submit_work', 'plan', document={**SPEC, 'risks': ['updated']})
        self.review_accept('plan')

    def test_large_review_and_fresh_run_archive(self):
        import sqlite3
        doc = {**SPEC, 'contracts': ['abcdef' * 12000]}
        self.call(P, 'create_task', task_id='plan', kind='plan', title='Large', spec=doc)
        task = self.op(P, 'submit_work', 'plan', document=doc)
        args = {'task_id': 'plan', 'revision': task['revision']}
        chunks = []
        while True:
            page = self.call(R, 'read_submission', **args)
            self.assertLessEqual(len(page['text']), 2400)
            chunks.append(page['text'])
            if page['next_cursor'] is None:
                break
            args.update(cursor=page['next_cursor'], submission_version=page['submission_version'])
        self.assertEqual(json.loads(''.join(chunks))['document'], doc)
        with self.store.tx() as db:
            db.execute("UPDATE agents SET session='old'")
        path = self.store.archive_run()
        with sqlite3.connect(path) as archived:
            self.assertEqual(archived.execute('SELECT artifact FROM submissions').fetchone()[0], ''.join(chunks))
        self.assertEqual(self.call(P, 'get_task'), [])
        self.assertEqual(self.store.auth(self.tokens['reviewer']), R)
        with self.store.connect() as db:
            self.assertFalse(db.execute('SELECT 1 FROM agents WHERE session IS NOT NULL').fetchone())

    def test_memory_provenance(self):
        mid = self.call(W, 'propose_memory_update', body='contract proposal', kind='contract')['id']
        with self.assertRaises(GateError): self.call(W, 'accept_memory', memory_id=mid)
        self.call(P, 'accept_memory', memory_id=mid)
        row = self.call(R, 'read_memory')[0]
        self.assertEqual(row['author'], W['id']); self.assertEqual(row['accepted'], 1)

    def test_durable_message_and_lost_ack(self):
        fake = FakeOpenCode(); d = Dispatcher(self.e, fake)
        with self.store.tx() as db: db.execute("UPDATE agents SET session='ses_peer' WHERE id='worker1'")
        mid = self.call(P, 'send_message', recipient='worker1', body='information')['id']
        fake.lose_ack = True
        with self.assertRaises(OSError): d.deliver_message(mid)
        d2 = Dispatcher(Engine(Store(self.store.path), self.trees), fake)
        with self.assertRaises(GateError): d2.deliver_message(mid)
        self.assertEqual(d2.reconcile_message(mid), 'delivered')
        self.assertEqual(len(fake.prompts), 1)
        self.assertFalse(fake.prompts[0][2])
        self.assertEqual(self.call(W, 'read_messages')[0]['body'], 'information')

    def test_no_duplicate_dispatch_after_restart(self):
        fake = FakeOpenCode(); d = Dispatcher(self.e, fake)
        eid = d.reserve('worker1', self.repo, 'bounded task', editing=True)
        fake.lose_ack = True
        with self.assertRaises(OSError): d.send(eid)
        d = Dispatcher(Engine(Store(self.store.path), self.trees), fake)
        with self.assertRaises(GateError): d.send(eid)
        self.assertEqual(d.reconcile(eid), 'sent')
        d.wait(eid)
        self.assertEqual(len(fake.prompts), 1)
        self.assertEqual(len(fake.creates), 1)

    def test_total_request_limit_includes_reviewer(self):
        d = Dispatcher(self.e, FakeOpenCode()); d.reserve('worker1', self.repo, 'x', True)
        with self.assertRaisesRegex(GateError, 'concurrency'): d.reserve('reviewer', self.repo, 'review')
        with self.assertRaises(GateError): d.reserve('reviewer', self.repo, 'bad', True)

    def test_idle_never_completes_task(self):
        self.plan(); self.assigned()
        d = Dispatcher(self.e, FakeOpenCode()); eid = d.reserve('worker1', self.repo, 'x', True)
        d.send(eid); d.wait(eid)
        self.assertEqual(self.task('code')['state'], 'assigned')

    def test_wait_events_wakes_and_recovers_cursor(self):
        rows = self.store.events(); after = rows[-1]['seq'] if rows else 0
        result = []
        t = threading.Thread(target=lambda: result.extend(self.store.events(after, 2))); t.start()
        self.call(P, 'propose_memory_update', body='wake'); t.join(3)
        self.assertTrue(result)
        self.assertEqual(Store(self.store.path).events(after)[0]['seq'], result[0]['seq'])

    def test_service_auth_and_mcp_catalog(self):
        sock = Path(self.tmp.name) / 'rpc.sock'
        with Server(sock, self.e) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
            try:
                tools = request(sock, self.tokens['reviewer'], 'catalog')
                self.assertIn('submit_review', [t['name'] for t in tools])
                self.assertNotIn('submit_work', [t['name'] for t in tools])
                with self.assertRaises(GateError): request(sock, 'bad', 'catalog')
                with self.assertRaises(GateError): request(sock, self.tokens['worker1'], 'create_task', {})
            finally: server.shutdown(); thread.join()

    def test_project_identity_is_stable(self):
        root = Path(self.tmp.name) / 'projects'
        a = register(self.repo, root); b = register(self.repo, root)
        self.assertEqual(a, b)
        self.assertNotIn(str(a), str(self.repo))

    def test_reviewed_integration(self):
        self.plan(); self.assigned(); self.submit(); self.review_accept('code')
        self.call(P, 'create_task', task_id='merge', kind='integration', title='Integrate', spec=SPEC, dependencies=['code'])
        self.op(P, 'prepare_integration', 'merge', source_task='code')
        with self.assertRaises(GateError): self.op(P, 'integrate', 'merge')
        self.op(P, 'submit_integration', 'merge', tests=['combined test passes'], risks=[])
        self.review_accept('merge')
        self.op(P, 'integrate', 'merge')
        self.assertTrue((self.repo / 'code.txt').exists())
        self.assertEqual(self.task('code')['state'], 'integrated')

    def test_changed_integration_base_is_rejected(self):
        self.plan(); self.assigned(); self.submit(); self.review_accept('code')
        self.call(P, 'create_task', task_id='merge', kind='integration', title='Integrate', spec=SPEC)
        self.op(P, 'prepare_integration', 'merge', source_task='code')
        self.op(P, 'submit_integration', 'merge', tests=['combined pass'], risks=[]); self.review_accept('merge')
        (self.repo / 'other').write_text('new base'); git(self.repo, 'add', '.'); git(self.repo, 'commit', '-qm', 'new base')
        with self.assertRaisesRegex(GateError, 'Target HEAD changed'): self.op(P, 'integrate', 'merge')


if __name__ == '__main__': unittest.main()
