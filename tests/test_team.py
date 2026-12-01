import tempfile
import unittest
from pathlib import Path

from coordinator.dispatch import Dispatcher
from coordinator.engine import Engine
from coordinator.store import Store, GateError


class Team(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / 'state.db')
        self.engine = Engine(self.store, max_workers=3, max_requests=7)
        self.dispatcher = Dispatcher(self.engine, None)

    def test_all_seven_roles_can_reserve_concurrently(self):
        for agent, role in [('planner', 'planner')] + [
            (f'{role}{i}', role) for role in ('worker', 'reviewer') for i in range(1, 4)
        ]:
            self.store.issue(agent, role)
            self.dispatcher.reserve(agent, '/tmp', 'task')
        self.store.issue('extra', 'worker')
        with self.assertRaisesRegex(GateError, 'concurrency'):
            self.dispatcher.reserve('extra', '/tmp', 'task')

    def test_handoff_is_consumed_atomically_and_once(self):
        self.store.issue('planner', 'planner')
        with self.store.tx() as db:
            db.execute("INSERT INTO handoffs VALUES('child','planner','task',0)")
        first = self.dispatcher.reserve('planner', '/tmp', 'continue', queue=True, handoff='child')
        second = self.dispatcher.reserve('planner', '/tmp', 'continue', queue=True, handoff='child')
        self.assertIsNotNone(first)
        self.assertIsNone(second)

    def test_two_reviewers_cannot_review_same_task_concurrently(self):
        for agent in ('reviewer', 'reviewer2'):
            self.store.issue(agent, 'reviewer')
        self.dispatcher.reserve('reviewer', '/tmp', 'review', task_id='task', queue=True)
        with self.assertRaisesRegex(GateError, 'active review'):
            self.dispatcher.reserve('reviewer2', '/tmp', 'review', task_id='task', queue=True)

    def test_review_turns_use_fresh_contexts(self):
        from test_workflow import FakeOpenCode
        self.store.issue('reviewer', 'reviewer')
        fake = FakeOpenCode()
        dispatcher = Dispatcher(self.engine, fake)
        first = dispatcher.reserve('reviewer', '/tmp', 'Review first task')
        dispatcher.send(first)
        dispatcher.wait(first)
        second = dispatcher.reserve('reviewer', '/tmp', 'Review second task')
        dispatcher.send(second)
        dispatcher.wait(second)
        self.assertEqual(len(fake.creates), 2)
        self.assertNotEqual(fake.creates[0], fake.creates[1])

    def test_start_preserves_configured_request_limit(self):
        import contextlib
        import io
        from types import SimpleNamespace
        from unittest.mock import patch
        from coordinator.cli import main
        self.engine.max_requests = 2
        self.engine.worktrees = SimpleNamespace(repo=Path(self.tmp.name))
        (Path(self.tmp.name) / 'opencode.json').write_text('{}')
        with patch('sys.argv', ['workbench', 'start', self.tmp.name]), \
             patch('coordinator.cli.load', return_value=(Path(self.tmp.name), self.engine)), \
             patch('coordinator.private_server.PrivateServer', side_effect=GateError('test stop')), \
             contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                main()
        self.assertEqual(self.engine.max_requests, 2)

    def test_compact_status_excludes_historical_payloads_and_paginates(self):
        import json
        from test_workflow import SPEC
        actor = {'id': 'planner', 'role': 'planner'}
        for index in range(27):
            self.engine.create_task(actor, f'plan-{index}', 'plan', 'Plan', SPEC)
            with self.store.tx() as db:
                db.execute("UPDATE tasks SET state='accepted',artifact=? WHERE id=?",
                           (json.dumps({'document': 'LARGE PRIVATE HISTORICAL DOCUMENT'}), f'plan-{index}'))
        first = self.engine.task_status(actor)
        self.assertEqual(len(first['tasks']), 25)
        second = self.engine.task_status(actor, cursor=first['next_cursor'])
        self.assertEqual(len(second['tasks']), 2)
        self.assertIsNone(second['next_cursor'])
        single = self.engine.task_status(actor, 'plan-0')
        self.assertEqual(single['version'], 0)
        self.assertNotIn('artifact', single)
        self.assertNotIn('HISTORICAL', json.dumps(single))

    def test_explicit_fresh_dispatch_preserves_previous_execution(self):
        from test_workflow import FakeOpenCode
        self.store.issue('planner', 'planner')
        fake = FakeOpenCode()
        dispatcher = Dispatcher(self.engine, fake)
        first = dispatcher.reserve('planner', '/tmp', 'Old conversation')
        dispatcher.send(first)
        dispatcher.wait(first)
        second = dispatcher.reserve('planner', '/tmp', 'Current scope', fresh_session=True)
        dispatcher.send(second)
        dispatcher.wait(second)
        self.assertNotEqual(fake.creates[0], fake.creates[1])
        with self.store.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM executions').fetchone()[0], 2)

    def test_pause_survives_engine_restart_and_blocks_admission(self):
        from test_workflow import FakeOpenCode
        operator = {'id': 'operator', 'role': 'operator'}
        self.store.issue('planner', 'planner')
        self.engine.pause_workflow(operator, 'Benchmarking')
        restored = Engine(Store(self.store.path), max_workers=3, max_requests=2)
        dispatcher = Dispatcher(restored, FakeOpenCode())
        with self.assertRaisesRegex(GateError, 'paused'):
            dispatcher.reserve('planner', '/tmp', 'Start')
        restored.resume_workflow(operator)
        self.assertIsNotNone(dispatcher.reserve('planner', '/tmp', 'Explicitly resumed'))

    def test_maintenance_drain_preserves_existing_native_turns(self):
        from unittest.mock import Mock
        operator = {'id': 'operator', 'role': 'operator'}
        self.store.issue('planner', 'planner')
        self.engine.adapter = Mock()
        with self.store.tx() as db:
            db.execute('INSERT INTO executions VALUES(?,?,?,?,?,?)', ('running','planner','native-session','sent','{}',1))
        result = self.engine.call(operator, 'drain_workflow', {'reason': 'Maintenance after active turns'})
        self.assertEqual(result['draining'][0]['id'], 'running')
        self.engine.adapter.api.assert_not_called()
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT state FROM executions WHERE id='running'").fetchone()[0], 'sent')
        with self.assertRaisesRegex(GateError, 'paused'):
            self.dispatcher.reserve('planner', '/tmp', 'new request')
        self.engine.resume_workflow(operator)
        with self.store.connect() as db:
            self.assertFalse(self.engine.workflow_paused(db))
