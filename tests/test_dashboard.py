import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from coordinator.dashboard import Server, Snapshot
from coordinator.dashboard_snapshot import collect
from coordinator.store import Store


class Dashboard(unittest.TestCase):
    def test_snapshot_projects_events_and_never_exposes_capabilities(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            store = Store(state / 'state.db')
            token = store.issue('worker1', 'worker')
            with store.tx() as db:
                store.event(db, 'task.changed', 'worker1', task='block', state='working',
                            token=token, body='PRIVATE TOOL OUTPUT')
                db.execute('INSERT INTO executions VALUES(?,?,?,?,?,?)',
                           ('execution', 'worker1', 'private-session', 'idle',
                            json.dumps({'task_id': 'block', 'text': 'PRIVATE PROMPT'}), 1))
            data = collect(state)
            serialized = json.dumps(data)
            self.assertNotIn(token, serialized)
            self.assertNotIn('PRIVATE TOOL OUTPUT', serialized)
            self.assertNotIn('token_hash', serialized)
            self.assertNotIn('PRIVATE PROMPT', serialized)
            self.assertNotIn('private-session', serialized)
            self.assertEqual(data['executions'][0]['task_id'], 'block')
            self.assertEqual(data['events'][0]['details'], {'task': 'block', 'state': 'working'})
            with store.connect() as db:
                self.assertEqual(db.execute('SELECT count(*) FROM events').fetchone()[0], 1)

    def test_failed_refresh_preserves_last_successful_snapshot(self):
        state = Snapshot('/does/not/exist', False)
        state.data = {'tasks': []}
        state.refresh()
        self.assertEqual(state.read()['snapshot'], {'tasks': []})
        self.assertIsNotNone(state.read()['error'])

    def test_http_serves_assets_and_rejects_other_hosts(self):
        snapshot = Snapshot('/unused', False)
        snapshot.data = {'tasks': []}
        with Server(('127.0.0.1', 0), snapshot) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = f'http://127.0.0.1:{server.server_port}'
                with urllib.request.urlopen(base + '/api/snapshot') as response:
                    self.assertEqual(json.load(response)['snapshot'], {'tasks': []})
                    self.assertIn("default-src 'self'", response.headers['Content-Security-Policy'])
                from unittest.mock import Mock
                snapshot.history = Mock(return_value={'agent': 'worker1', 'messages': []})
                with urllib.request.urlopen(base + '/api/history?agent=worker1&cursor=older%26page') as response:
                    self.assertEqual(json.load(response)['agent'], 'worker1')
                snapshot.history.assert_called_once_with({'agent': 'worker1', 'cursor': 'older&page'})
                with urllib.request.urlopen(base + '/') as response:
                    self.assertIn(b'Agent activity', response.read())
                with urllib.request.urlopen(base + '/workspace.js') as response:
                    self.assertIn(b'chooseConversation', response.read())
                request = urllib.request.Request(base, headers={'Host': 'unexpected.example'})
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(request)
                self.assertEqual(error.exception.code, 403)
            finally:
                server.shutdown()
                thread.join()

    def test_chat_send_requires_same_origin_and_csrf(self):
        from unittest.mock import Mock
        snapshot = Snapshot('/unused', False)
        snapshot.chat = Mock(return_value={'execution': 'request'})
        with Server(('127.0.0.1', 0), snapshot) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = f'http://127.0.0.1:{server.server_port}'
                body = json.dumps({'request_id': 'id', 'text': 'Run tests'}).encode()
                request = urllib.request.Request(base + '/api/chat', data=body,
                    headers={'Content-Type': 'application/json'}, method='POST')
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(request)
                self.assertEqual(error.exception.code, 403)
                snapshot.chat.assert_not_called()
                request = urllib.request.Request(base + '/api/chat', data=body,
                    headers={'Content-Type': 'application/json', 'Origin': base,
                             'X-Workbench-CSRF': server.csrf}, method='POST')
                with urllib.request.urlopen(request) as response:
                    self.assertEqual(json.load(response)['result']['execution'], 'request')
                snapshot.chat.assert_called_once_with('send', {'request_id': 'id', 'text': 'Run tests'})
                snapshot.operator = Mock(return_value={'state':'resolved'})
                request = urllib.request.Request(base + '/api/operator', data=body,
                    headers={'Content-Type':'application/json'}, method='POST')
                with self.assertRaises(urllib.error.HTTPError): urllib.request.urlopen(request)
                snapshot.operator.assert_not_called()
                request = urllib.request.Request(base + '/api/operator', data=body,
                    headers={'Content-Type':'application/json','Origin':base,'X-Workbench-CSRF':server.csrf}, method='POST')
                with urllib.request.urlopen(request) as response:
                    self.assertEqual(json.load(response)['result']['state'],'resolved')
                snapshot.operator.assert_called_once()

            finally:
                server.shutdown()
                thread.join()


class PlannerChat(unittest.TestCase):
    def setUp(self):
        from types import SimpleNamespace
        from coordinator.engine import Engine
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name)
        self.store = Store(self.state / 'state.db')
        self.store.issue('planner', 'planner')
        self.engine = Engine(self.store, SimpleNamespace(repo=self.state))
        (self.state / 'capabilities').mkdir()
        (self.state / 'capabilities/operator').write_text('private-capability')

    def test_ambiguous_send_retry_reuses_durable_execution(self):
        import uuid
        from unittest.mock import patch
        from coordinator.dashboard_chat import send
        from coordinator.dispatch import Dispatcher
        request_id = str(uuid.uuid4())
        def admitted_then_disconnected(path, token, method, args):
            self.assertEqual(method, 'launch_agent')
            execution = Dispatcher(self.engine, None).reserve(args['agent'], args['directory'], args['text'], queue=True)
            self.assertTrue(execution)
            raise OSError('disconnected after reservation')
        with patch('coordinator.service.request', side_effect=admitted_then_disconnected) as rpc:
            with self.assertRaises(OSError):
                send(self.engine, self.state, request_id, 'Run the tests')
            result = send(self.engine, self.state, request_id, 'Run the tests')
            self.assertTrue(result['reused'])
            self.assertEqual(rpc.call_count, 1)
            with self.assertRaisesRegex(ValueError, 'different content'):
                send(self.engine, self.state, request_id, 'Different instruction')

    def test_busy_planner_rejects_new_chat(self):
        import uuid
        from coordinator.dashboard_chat import send
        from coordinator.dispatch import Dispatcher
        Dispatcher(self.engine, None).reserve('planner', self.state, 'existing', queue=True)
        with self.assertRaisesRegex(ValueError, 'outstanding request'):
            send(self.engine, self.state, str(uuid.uuid4()), 'Run tests')

    def test_rotated_chat_retry_uses_original_operator_note(self):
        import uuid
        from coordinator.dashboard_chat import send,MARKER
        key=str(uuid.uuid4());text='Validate the current milestone'
        with self.store.tx() as db:
            db.execute('INSERT INTO executions VALUES(?,?,?,?,?,?)',('rotated','planner','session','idle',json.dumps({'text':'Reconstructed context plus instruction','operator_note':MARKER+key+']\n\n'+text}),1))
        result=send(self.engine,self.state,key,text)
        self.assertTrue(result['reused']);self.assertEqual(result['execution'],'rotated')

    def test_conversation_excludes_reasoning_tool_output_and_initial_prompt(self):
        from types import SimpleNamespace
        from coordinator.dashboard_chat import conversation, MARKER
        with self.store.tx() as db:
            db.execute("UPDATE agents SET session='session' WHERE id='planner'")
        self.engine.adapter = SimpleNamespace(api=lambda *args, **kwargs: {'data': [
            {'id':'reply','type':'assistant','content':[{'type':'text','text':'Tests passed'},
                {'type':'reasoning','text':'PRIVATE REASONING'}, {'type':'tool','output':'PRIVATE OUTPUT'}]},
            {'id':'chat','type':'user','text':MARKER+'id]\n\nRun tests'},
            {'id':'bootstrap','type':'user','text':'PRIVATE INITIAL PROMPT'}]})
        result = conversation(self.engine)
        self.assertEqual([m['text'] for m in result['messages']], ['Run tests','Tests passed'])
        self.assertNotIn('PRIVATE', json.dumps(result))
        self.engine.adapter = SimpleNamespace(api=lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError('native unavailable')))
        cached = conversation(self.engine)
        self.assertEqual([m['text'] for m in cached['messages']], ['Run tests','Tests passed'])
        self.assertTrue(cached['native_unavailable'])
