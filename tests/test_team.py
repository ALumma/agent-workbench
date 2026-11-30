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
