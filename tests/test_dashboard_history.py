import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from coordinator.dashboard_history import history
from coordinator.store import Store


class AgentHistory(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / 'state.db')
        self.store.issue('worker1', 'worker')
        self.store.issue('operator', 'operator')
        with self.store.tx() as db:
            for eid, session, created in [('old', 'old-session', 1), ('new', 'new-session', 2), ('later', 'new-session', 3)]:
                db.execute('INSERT INTO executions VALUES(?,?,?,?,?,?)',
                           (eid, 'worker1', session, 'idle', json.dumps({'text': 'PRIVATE EXECUTION PAYLOAD'}), created))
        self.engine = SimpleNamespace(store=self.store, adapter=Mock())

    def test_paged_history_has_usage_timing_and_visible_answers_only(self):
        self.engine.adapter.api.side_effect = [
            {'data': {'tokens': {'input': 10, 'output': 5, 'reasoning': 8, 'cache': {'read': 20, 'write': 2}}, 'private': 'SECRET'}},
            {'data': [{'id': 'a', 'type': 'assistant', 'time': {'created': 1000, 'streamed': 5000, 'completed': 7000},
                       'tokens': {'output': 5, 'reasoning': 8},
                       'content': [{'type': 'text', 'text': '<script>visible answer</script>'},
                                   {'type': 'reasoning', 'text': 'PRIVATE REASONING'},
                                   {'type': 'tool', 'tool': 'shell', 'state': {'status': 'completed', 'output': 'PRIVATE TOOL OUTPUT'}}]},
                      {'id': 'u', 'type': 'user', 'text': 'Actual prompt', 'time': {'created': 500}}],
             'cursor': {'next': 'older / page'}}]
        result = history(self.engine, 'worker1')
        self.assertEqual(len(result['sessions']), 2)
        self.assertEqual(result['session'], 'new-session')
        self.assertEqual(result['usage']['total'], 45)
        self.assertEqual(result['messages'][0]['model_seconds'], 4)
        self.assertEqual(result['messages'][0]['elapsed_seconds'], 6)
        self.assertEqual(result['messages'][1]['text'], 'Actual prompt')
        self.assertEqual(result['next_cursor'], 'older / page')
        self.assertEqual(result['messages'][0]['tools'][0]['output'], 'PRIVATE TOOL OUTPUT')
        for secret in ('SECRET', 'PRIVATE REASONING', 'PRIVATE EXECUTION PAYLOAD'):
            self.assertNotIn(secret, json.dumps(result))

    def test_session_ownership_and_unknown_agents_rejected_before_native_fetch(self):
        with self.assertRaises(ValueError): history(self.engine, 'worker1', 'foreign-session')
        with self.assertRaises(ValueError): history(self.engine, 'unknown')
        self.engine.adapter.api.assert_not_called()

    def test_missing_timing_not_fabricated_and_cursor_encoded(self):
        self.engine.adapter.api.side_effect = [{'data': {}}, {'data': [{'id': 'a', 'type': 'assistant', 'content': [], 'time': {'created': 1000}}]}]
        result = history(self.engine, 'worker1', 'old-session', 'opaque&cursor')
        self.assertIsNone(result['usage'])
        self.assertIsNone(result['messages'][0]['model_seconds'])
        self.assertIsNone(result['messages'][0]['elapsed_seconds'])
        self.assertIn('cursor=opaque%26cursor', self.engine.adapter.api.call_args.args[1])

    def test_operator_empty_history_and_unavailable_old_native_session(self):
        self.assertEqual(history(self.engine, 'operator')['sessions'], [])
        self.engine.adapter.api.side_effect = RuntimeError('private connection details')
        result = history(self.engine, 'worker1')
        self.assertIn('unavailable', result['error'])
        self.assertNotIn('private connection details', json.dumps(result))

    def test_tool_action_projects_arguments_status_and_duration(self):
        self.engine.adapter.api.side_effect = [
            {'data': {}},
            {'data': [{'id': 'a', 'type': 'assistant', 'content': [
                {'type': 'tool', 'name': 'shell', 'time': {'created': 1000, 'completed': 4000},
                 'state': {'status': 'completed', 'input': {'command': 'ctest --test-dir build', 'api_key': 'SECRET'},
                           'content': [{'type': 'text', 'text': 'PRIVATE TOOL RESULT'}]}}]}]}]
        result = history(self.engine, 'worker1')
        tool = result['messages'][0]['tools'][0]
        self.assertEqual(tool['name'], 'shell')
        self.assertEqual(tool['seconds'], 3)
        self.assertIn('ctest --test-dir build', tool['arguments'])
        self.assertIn('[redacted]', tool['arguments'])
        self.assertNotIn('SECRET', json.dumps(result))
        self.assertNotIn('PRIVATE TOOL RESULT', json.dumps(result))


class TurnMetrics(unittest.TestCase):
    def test_turns_sum_tool_steps_without_duplicate_messages(self):
        import shutil
        import subprocess
        node = shutil.which('node')
        if not node:
            self.skipTest('Node is unavailable')
        script = r"""
const assert = require('node:assert/strict');
const {summarizeHistory} = require('./coordinator/dashboard_assets/history_metrics.js');
const step = (id, created, output, reasoning) => ({id, created, role:'assistant', usage:{output,reasoning,total:output+reasoning},model_seconds:2,elapsed_seconds:3});
const a = step('a',2,5,10), b = step('b',3,7,20);
const result = summarizeHistory([b,{id:'u2',created:4,role:'user'},a,{id:'u',created:1,role:'user'},a]);
assert.equal(result.length,2);
assert.equal(result[1].usage.total,42);
assert.equal(result[1].usage.reasoning,30);
assert.equal(result[1].modelSeconds,4);
assert.equal(result[1].elapsedSeconds,6);
assert.equal(result[1].responses.length,2);
assert.equal(result[1].partial,false);
assert.equal(summarizeHistory([a])[0].partial,true);
assert.equal(summarizeHistory([{id:'u',created:1,role:'user'},{id:'pending',created:2,role:'assistant'}])[0].partial,true);
"""
        subprocess.run([node, '-e', script], cwd=Path(__file__).resolve().parents[1], check=True, capture_output=True)
