import json
import time
from unittest.mock import Mock
from test_workflow import WorkflowFixture,P,FakeOpenCode
from coordinator.dispatch import Dispatcher
from coordinator.context import input_package
from coordinator.telemetry import project

class ContextTiming(WorkflowFixture):
    def test_rollover_reconstructs_scope_and_checked_task_versions(self):
        fake=FakeOpenCode();d=Dispatcher(self.e,fake)
        first=d.reserve('planner',self.repo,'Scope',operator_scope='Only finish this bounded pilot.')
        d.send(first);d.wait(first)
        self.plan();self.e.save_context_brief(P,{'next':'inspect plan'},['plan'])
        with self.store.tx() as db:
            db.execute('INSERT INTO native_steps VALUES(?,?,?,?,?,?,?,?,?,?,?)',('s','m',first,'planner',time.time(),40000,2,3,39000,1,0))
        second=d.reserve('planner',self.repo,'Next event')
        with self.store.connect() as db:
            row=db.execute('SELECT * FROM executions WHERE id=?',(second,)).fetchone();payload=json.loads(row['payload'])
        self.assertTrue(payload['new_session']);self.assertIn('Only finish this bounded pilot.',payload['text'])
        self.assertIn('checked_brief',payload['text'])
        with self.store.tx() as db:db.execute("UPDATE tasks SET version=version+1 WHERE id='plan'")
        self.assertIn('"checked_brief": null',input_package(self.e,'planner'))

    def test_queue_excludes_maintenance_and_request_time_starts_on_admission(self):
        with self.store.tx() as db:
            db.execute("INSERT INTO executions VALUES('run','planner','session','idle','{}',100)")
            db.execute("INSERT INTO execution_timing VALUES('run',200,230,'admission')")
            db.execute("INSERT INTO pause_intervals VALUES('pause',120,180,'draining')")
        with self.store.connect() as db:result=project(db,{'id':'run','created':100},now=250)
        self.assertEqual(result['queue_seconds'],40)
        self.assertEqual(result['maintenance_seconds'],60)
        self.assertEqual(result['request_seconds'],30)

    def test_native_usage_is_deduplicated_and_model_tool_intervals_are_distinct(self):
        from coordinator.telemetry import collect
        self.e.adapter=Mock()
        self.e.adapter.messages.return_value={'data':[{'id':'step','type':'assistant','time':{'created':101000,'streamed':105000,'completed':107000},'tokens':{'input':10,'output':5,'reasoning':6,'cache':{'read':90}},'content':[{'type':'tool','state':{'status':'completed'},'time':{'created':105000,'completed':107000}}]}]}
        with self.store.tx() as db:
            db.execute("INSERT INTO executions VALUES('run','planner','session','sent','{}',90)")
            db.execute("INSERT INTO execution_timing VALUES('run',100,NULL,'admission')")
        row={'id':'run','session':'session','agent':'planner','created':90}
        self.assertEqual(collect(self.e,row)['context_tokens'],100)
        collect(self.e,row)
        with self.store.connect() as db:usage=project(db,row,now=108)['usage']
        self.assertEqual(usage['steps'],1)
        self.assertEqual(usage['output_tokens'],5)
        self.assertEqual(usage['reasoning_tokens'],6)
        self.assertEqual(usage['model_seconds'],4)
        self.assertEqual(usage['tool_seconds'],2)

    def test_model_rpc_pages_large_results_without_losing_exact_evidence(self):
        result={'id':'large','version':7,'document':'exact evidence '*5000}
        envelope=self.e._bounded_result(P,result)
        self.assertEqual(envelope['summary']['version'],7)
        cursor=0;text=''
        while cursor is not None:
            page=self.e.read_tool_result(P,envelope['paged_result'],cursor)
            text+=page['text'];cursor=page['next_cursor']
        self.assertEqual(json.loads(text),result)

    def test_page_cursor_survives_context_reconstruction_without_skipping(self):
        self.e.set_planner_scope({'id':'operator','role':'operator'},'planner','Bounded task')
        envelope=self.e._bounded_result(P,{'document':'evidence '*5000})
        self.e.call(P,'read_tool_result',{'result_id':envelope['paged_result'],'cursor':2000})
        package=input_package(self.e,'planner')
        self.assertIn('"cursor": 2000',package)
        self.assertIn(envelope['paged_result'],package)

    def test_operator_instruction_survives_rotation_and_invalidates_older_brief(self):
        self.plan();self.e.set_planner_scope({'id':'operator','role':'operator'},'planner','Only complete the pilot')
        self.e.save_context_brief(P,{'next':'old step'},['plan'])
        d=Dispatcher(self.e,FakeOpenCode())
        d.reserve('planner',self.repo,'Current instruction',queue=True,operator_note='[Workbench operator chat id]\n\nValidate MPS before any further training.')
        text=input_package(self.e,'planner')
        self.assertIn('Validate MPS before any further training.',text)
        self.assertIn('"checked_brief": null',text)
        notes=self.e.read_operator_context(P)['notes'];self.assertEqual(len(notes),1)
