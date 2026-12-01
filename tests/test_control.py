import json
import unittest
from test_workflow import WorkflowFixture,P,W,SPEC
from coordinator.store import Store,GateError

O={'id':'operator','role':'operator'}

class ControlTests(WorkflowFixture):
    def test_operator_message_migration_and_explicit_decision(self):
        self.store.issue('operator','operator')
        self.e.send_message(P,'operator','Run the native MPS validation')
        Store(self.store.path)
        rows=self.e.operator_requests(O)['requests'];self.assertEqual(len(rows),1)
        rid=rows[0]['id']
        with self.assertRaises(GateError):self.e.call(P,'resolve_operator_request',{'request_id':rid,'expected_version':0,'state':'resolved','note':'done'})
        self.e.resolve_operator_request(O,rid,0,'acknowledged','Preparing hardware run')
        with self.assertRaises(GateError):self.e.resolve_operator_request(O,rid,0,'resolved','stale')
        self.e.resolve_operator_request(O,rid,1,'resolved','Verified MPS evidence',resume=True)
        self.assertEqual(self.e.operator_requests(O)['requests'],[])
        with self.store.connect() as db:self.assertEqual(db.execute("SELECT count(*) FROM handoffs WHERE execution LIKE 'operator:%'").fetchone()[0],1)

    def test_milestone_needs_accepted_deliverables_and_supersession_keeps_gates(self):
        self.plan();self.assigned();self.submit()
        self.e.define_milestone(P,'pilot','Working pilot',['code'])
        with self.assertRaises(GateError):self.e.update_milestone(P,'pilot',0,'complete','Not reviewed')
        self.review_accept('code');self.e.update_milestone(P,'pilot',0,'complete','Reviewed revision')
        self.e.create_task(P,'obsolete','investigation','Old attempt',SPEC)
        self.e.set_task_disposition(O,'obsolete',0,'superseded','Reviewed replacement','code')
        self.assertEqual(self.e.task_status(P,'obsolete')['state'],'planned')
        self.assertEqual(self.e.task_status(P,'obsolete')['disposition']['replacement'],'code')
        with self.assertRaisesRegex(GateError,'deferred or superseded'):
            self.e.ready_task(P,'obsolete',self.e.task_status(P,'obsolete')['version'])
        self.e.create_task(P,'dependent','investigation','Dependency gate',SPEC,['obsolete'])
        with self.assertRaises(GateError):self.e.ready_task(P,'dependent',0)

    def test_archive_clears_run_control_and_handoffs(self):
        self.e.define_milestone(P,'future','Future deliverable',[])
        self.e.request_operator(P,'Need evidence','Run the test')
        with self.store.tx() as db:db.execute("INSERT INTO handoffs VALUES('old','planner',NULL,0)")
        archive=self.store.archive_run()
        self.assertTrue(archive.exists())
        with self.store.connect() as db:
            for table in ('milestones','operator_requests','handoffs'):
                self.assertEqual(db.execute('SELECT count(*) FROM '+table).fetchone()[0],0)

    def test_health_prioritizes_operator_actions_and_explicit_blocked_milestones(self):
        import threading
        from coordinator.health import report
        from coordinator.service import Server,socket_path
        state=self.store.path.parent
        self.e.define_milestone(P,'native','Native evidence',[])
        self.e.update_milestone(P,'native',0,'blocked','Need the M4 result')
        request=self.e.request_operator(P,'Run MPS smoke','Provide the measured result')
        with Server(socket_path(state),self.e) as server:
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                self.assertIn('OPERATOR ACTION',report(state))
                self.e.resolve_operator_request(O,request['request_id'],0,'resolved','Evidence supplied')
                self.assertIn('BLOCKED MILESTONE',report(state))
                self.assertIn('Need the M4 result',report(state))
            finally:server.shutdown();thread.join()
