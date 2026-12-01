import json
import threading
from unittest.mock import Mock

from test_workflow import WorkflowFixture, P
from coordinator.store import GateError


class WorkerCapacity(WorkflowFixture):
    def test_reviewing_task_does_not_consume_edit_slot_but_keeps_owner(self):
        self.e.max_workers = 1
        self.plan(); self.assigned(); self.submit()
        # An independent worker can edit while worker1's submitted block is reviewed.
        self.assigned('other', worker='worker2')
        self.assertEqual(self.task('other')['state'], 'assigned')
        self.store.issue('worker3', 'worker')
        with self.assertRaisesRegex(GateError, 'concurrency'):
            self.assigned('third', worker='worker3')
        with self.assertRaisesRegex(GateError, 'unfinished block'):
            self.assigned('same-owner', worker='worker1')

    def test_unconfirmed_worker_turn_still_occupies_slot_after_submission(self):
        self.e.max_workers = 1
        self.plan(); self.assigned(); self.submit()
        with self.store.tx() as db:
            db.execute('INSERT INTO executions VALUES(?,?,?,?,?,?)',
                       ('old-worker', 'worker1', 'worker-session', 'uncertain', '{}', 1))
        with self.assertRaisesRegex(GateError, 'concurrency'):
            self.assigned('other', worker='worker2')

    def test_retry_uses_editing_capacity_not_review_backlog(self):
        self.e.max_workers = 2
        self.plan(); self.assigned(); self.submit()
        self.assigned('other', worker='worker2')
        self.op(P, 'set_status', 'other', state='failed', reason='retry test')
        self.e.max_workers = 1
        self.op(P, 'retry_task', 'other')
        self.assertEqual(self.task('other')['state'], 'assigned')


class PlannerYield(WorkflowFixture):
    def test_planner_wait_yields_once_without_releasing_unconfirmed_lease(self):
        closed = threading.Event()
        adapter = Mock()
        adapter.api.side_effect = lambda *args: closed.set()
        self.e.adapter = adapter
        with self.store.tx() as db:
            db.execute('INSERT INTO executions VALUES(?,?,?,?,?,?)', ('planner-run','planner','planner-session','sent','{}',1))
            db.execute('INSERT INTO executions VALUES(?,?,?,?,?,?)', ('child','reviewer','review-session','sent',json.dumps({'parent':'planner'}),0))
        self.e.wait_events(P, timeout=300)
        self.assertTrue(closed.wait(2))
        self.e.wait_events(P, timeout=300)
        adapter.api.assert_called_once_with('POST', '/api/session/planner-session/interrupt')
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT state FROM executions WHERE id='planner-run'").fetchone()[0], 'sent')
        # Wait until the asynchronous event write finishes before fixture teardown.
        for _ in range(10):
            events = self.store.events(timeout=.1)
            if any(r['kind']=='execution.turn_close_requested' for r in events): break
        self.assertTrue(any(r['kind']=='execution.turn_close_requested' for r in events))

    def test_delayed_close_does_not_interrupt_a_later_turn_on_same_session(self):
        adapter = Mock(); self.e.adapter = adapter
        with self.store.tx() as db:
            db.execute('INSERT INTO executions VALUES(?,?,?,?,?,?)', ('old','planner','same-session','idle','{}',1))
            db.execute('INSERT INTO executions VALUES(?,?,?,?,?,?)', ('new','planner','same-session','sent','{}',2))
        self.e._request_turn_close(P, {'id': 'old', 'session': 'same-session'})
        with self.store.condition:
            self.assertTrue(self.store.condition.wait_for(lambda: 'old' not in self.e._closing, timeout=2))
        adapter.api.assert_not_called()

    def test_unrelated_agent_work_does_not_terminate_planner(self):
        adapter = Mock(); self.e.adapter = adapter
        with self.store.tx() as db:
            db.execute('INSERT INTO executions VALUES(?,?,?,?,?,?)', ('planner-run','planner','planner-session','sent','{}',1))
            db.execute('INSERT INTO executions VALUES(?,?,?,?,?,?)', ('child','reviewer','review-session','sent',json.dumps({'parent':'different-planner'}),2))
        self.e.wait_events(P, timeout=0)
        adapter.api.assert_not_called()
