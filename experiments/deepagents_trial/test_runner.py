"""Offline checks; run explicitly in the experiment venv on macOS."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import runner
from langgraph.checkpoint.sqlite import SqliteSaver


class RunnerTests(unittest.TestCase):
    def test_checkpoint_survives_new_graph(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = str(root / 'checkpoint.sqlite')
            config = {'configurable': {'thread_id': 'offline-test'}}
            with patch.object(runner, 'run_agent', return_value='A saved plan') as agent:
                with SqliteSaver.from_conn_string(database) as saver:
                    graph = runner.build_graph(root, saver)
                    graph.invoke({'assignment': 'test'}, config)
                self.assertEqual(agent.call_count, 1)
                with SqliteSaver.from_conn_string(database) as saver:
                    state = runner.build_graph(root, saver).get_state(config)
                    self.assertEqual(state.next, ('implement',))
                    self.assertEqual(state.values['plan'], 'A saved plan')

    def test_shell_write_permissions(self):
        # Outside /tmp, which is an explicitly allowed scratch location.
        with tempfile.TemporaryDirectory(dir=Path.home()) as directory:
            root = Path(directory)
            work = root / 'work'
            work.mkdir()
            writable = runner.command_tool(root, work, False)
            readonly = runner.command_tool(root, work, True)
            self.assertIn('Exit 0', writable.invoke({'command': 'echo ok > allowed.txt'}))
            self.assertEqual((work / 'allowed.txt').read_text(), 'ok\n')
            self.assertNotIn('Exit 0', readonly.invoke({'command': 'echo bad > denied.txt'}))
            self.assertFalse((work / 'denied.txt').exists())
            self.assertNotIn('Exit 0', writable.invoke({'command': 'echo bad > ../outside.txt'}))
            self.assertFalse((root / 'outside.txt').exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)
