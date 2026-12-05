import json
import tempfile
import unittest
from pathlib import Path
from coordinator.store import Store
from coordinator.dashboard_checklist import checklist
from coordinator.dashboard_history import tool_action


class ChecklistTest(unittest.TestCase):
    def test_live_status_explicit_mapping_and_revision_binding(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = Store(root/'state.db')
            artifact = {'document': {'acceptance_matrix':[{'id':'spec-ui','requirement':'Play poker','task_ids':['ui']}],
                                     'blocks':[{'id':'ui','deliverable':'Tournament UI','owner':'worker1'}]}}
            with store.tx() as db:
                db.execute("INSERT INTO meta VALUES('current_plan',?)",(json.dumps('plan'),))
                db.execute("INSERT INTO tasks(id,kind,title,spec,state,revision,artifact) VALUES('plan','plan','Plan','{}','accepted','abc',?)",(json.dumps(artifact),))
                db.execute("INSERT INTO tasks(id,kind,title,spec,state,owner) VALUES('ui','implementation','UI','{}','awaiting_review','worker2')")
            with store.connect() as db:
                projected = checklist(db,root)
                item = projected['requirements'][0]['items'][0]
                self.assertEqual((item['state'],item['owner']),('awaiting_review','worker2'))
                self.assertEqual(projected['unmapped'],[])
            artifact['document']['acceptance_matrix'][0].pop('task_ids')
            with store.tx() as db:
                db.execute("UPDATE tasks SET artifact=? WHERE id='plan'",(json.dumps(artifact),))
            (root/'dashboard-checklist.json').write_text(json.dumps({'revision':'stale','links':{'spec-ui':['ui']}}))
            with store.connect() as db:
                self.assertEqual(checklist(db,root)['requirements'][0]['items'],[])
                self.assertEqual(len(checklist(db,root)['unmapped']),1)

    def test_output_visible_complete_and_secrets_redacted(self):
        result = tool_action({'name':'shell','state':{'input':{'command':'pytest'},'output':'password=bad\npassed'}})
        self.assertIn('passed',result['output'])
        self.assertNotIn('bad',result['output'])
        hidden = tool_action({'name':'shell','state':{'input':{'command':'cat private-server.log'},'output':'secret log'}})
        self.assertNotIn('secret log',hidden['output'])

    def test_full_tool_content_and_spec_before_plan(self):
        text = 'complete output\n' * 2000
        result = tool_action({'name':'shell','state':{'input':{'command':'pytest'},
            'content':[{'type':'text','text':text}]}})
        self.assertEqual(result['output'],text)
        self.assertFalse(result['output_truncated'])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root/'finish-project.txt').write_text('Original assignment')
            store = Store(root/'state.db')
            with store.connect() as db:
                self.assertEqual(checklist(db,root)['specifications'],
                                 [{'name':'finish-project.txt','text':'Original assignment'}])
