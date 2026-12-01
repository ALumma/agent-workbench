from test_workflow import WorkflowFixture,P
from coordinator.store import GateError

H={'id':'native-m4','role':'host'}
O={'id':'operator','role':'operator'}
T={'mps-smoke':{'policy_hash':'a'*64,'parameters':{'episodes':{'type':'integer','min':1,'max':20,'default':2}}}}

class HostJobs(WorkflowFixture):
    def setUp(self):
        super().setUp();self.store.issue(H['id'],'host');self.e.call(H,'register_native_templates',{'templates':T})
    def test_bounded_parameters_idempotent_claim_and_result(self):
        with self.assertRaises(GateError):self.e.request_host_job(P,'mps-smoke',{'command':'rm'},'bad')
        with self.assertRaises(GateError):self.e.request_host_job(P,'mps-smoke',{'episodes':21},'bad')
        a=self.e.request_host_job(P,'mps-smoke',{},'stable')
        self.assertEqual(a['id'],self.e.request_host_job(P,'mps-smoke',{},'stable')['id'])
        claim=self.e.claim_host_job(H);self.assertEqual(claim,self.e.claim_host_job(H))
        with self.assertRaises(GateError):self.e.report_host_job(H,a['id'],'wrong','succeeded',{})
        self.e.report_host_job(H,a['id'],claim['lease'],'succeeded',{'hands':12})
        self.e.report_host_job(H,a['id'],claim['lease'],'succeeded',{'hands':12})
        with self.store.connect() as db:self.assertEqual(db.execute("SELECT count(*) FROM handoffs WHERE execution LIKE 'host:%'").fetchone()[0],1)
        with self.assertRaises(GateError):self.e.call(H,'accept_task',{})
    def test_drain_holds_claim_and_operator_smoke_does_not_wake_planner(self):
        self.e.request_host_job(O,'mps-smoke',{},'operator-smoke')
        self.e.drain_workflow(O,'maintenance');self.assertIsNone(self.e.claim_host_job(H))
        self.e.resume_workflow(O);claim=self.e.claim_host_job(H)
        self.e.report_host_job(H,claim['id'],claim['lease'],'succeeded',{})
        with self.store.connect() as db:self.assertEqual(db.execute('SELECT count(*) FROM handoffs').fetchone()[0],0)

    def test_fresh_run_cannot_erase_an_unresolved_native_lease(self):
        self.e.request_host_job(O,'mps-smoke',{},'archive-guard')
        self.e.claim_host_job(H)
        with self.assertRaisesRegex(GateError,'Reconcile native jobs'):
            self.store.archive_run()
