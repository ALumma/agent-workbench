import contextlib
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from coordinator.git import register
from coordinator.store import Store
from tools import migrate_vm


class MigrationTest(unittest.TestCase):
    def test_restore_dirty_linked_checkout_and_state(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp, 'linux').resolve()
            target = Path(temp, 'mac').resolve()
            target.mkdir()
            repo = source/'projects/poker'
            repo.mkdir(parents=True)
            def git(*args):
                subprocess.run(['git','-C',str(repo),*args],check=True,capture_output=True)
            git('init')
            git('-c','user.name=Test','-c','user.email=test@localhost','commit','--allow-empty','-m','initial')
            tree = source/'projects/fix'
            git('worktree','add','-b','fix',str(tree))
            (tree/'pending').write_text('uncommitted work')
            state = register(repo,source/migrate_vm.STATES)
            Store(state/'state.db')
            with sqlite3.connect(state/'state.db') as db:
                db.execute("INSERT INTO tasks(id,kind,title,spec,worktree) VALUES('fix','implementation','Fix','{}',?)",(str(tree),))
            data = io.BytesIO()
            with patch.object(migrate_vm,'HOME',source):
                migrate_vm.export(repo,data)
            with patch.object(migrate_vm,'HOME',target), contextlib.redirect_stdout(io.StringIO()):
                data.seek(0)
                migrate_vm.restore(data)
                data.seek(0)
                with self.assertRaisesRegex(ValueError,'Destination exists'):
                    migrate_vm.restore(data)
            new_state = target/state.relative_to(source)
            self.assertEqual(json.loads((new_state/'project.json').read_text())['repository'],str(target/'projects/poker'))
            with sqlite3.connect(new_state/'state.db') as db:
                self.assertEqual(db.execute('SELECT worktree FROM tasks').fetchone()[0],str(target/'projects/fix'))
            self.assertEqual((target/'projects/fix/pending').read_text(),'uncommitted work')

    def test_only_abandoned_socket_is_reclaimed(self):
        import socket
        from coordinator.service import GateError, recover_socket
        with tempfile.TemporaryDirectory(dir='/tmp') as directory:
            path = Path(directory)/'socket'
            with socket.socket(socket.AF_UNIX) as server:
                server.bind(str(path))
                server.listen()
                with self.assertRaises(GateError):
                    recover_socket(path)
            recover_socket(path)
            self.assertFalse(path.exists())
            path.write_text('preserve')
            with self.assertRaises(GateError):
                recover_socket(path)
            self.assertEqual(path.read_text(),'preserve')
