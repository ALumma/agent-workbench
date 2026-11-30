"""Opt-in CLI startup/restart/backup integration probe; no model inference."""
import json
import os
import selectors
import signal
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from coordinator.git import git

ROOT = Path(__file__).resolve().parents[1]


def main():
    def cli(*args):
        return subprocess.check_output([sys.executable, '-m', 'coordinator.cli', *map(str, args)], cwd=ROOT, text=True).strip()
    with tempfile.TemporaryDirectory(prefix='awb-cli-', dir='/private/tmp') as tmp:
        root = Path(tmp); repo = root / 'target'; repo.mkdir()
        git(repo, 'init', '-q'); (repo / 'base').write_text('base')
        git(repo, 'add', '.')
        git(repo, '-c', 'user.name=Probe', '-c', 'user.email=probe@example.invalid', 'commit', '-qm', 'base')
        state = Path(cli('register', repo, '--state-root', root / 'projects', '--worktrees', root / 'trees'))
        for agent, role in [('operator','operator'),('planner','planner'),('reviewer','reviewer'),('worker1','worker')]:
            cli('issue', state, agent, role)
        cli('bridge-config', state, 'planner', 'worker1', 'reviewer')
        p = subprocess.Popen([sys.executable, '-m', 'coordinator.cli', 'start', str(state)], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(p.stdout, selectors.EVENT_READ)
                if not selector.select(15): raise RuntimeError('CLI startup timeout')
                ready = json.loads(p.stdout.readline())
            assert 'coordinator_socket' in ready
            assert json.loads(cli('call', state, 'operator', 'get_task')) == []
            backup = root / 'backup.db'; cli('backup', state, backup)
            with sqlite3.connect(backup) as db:
                assert db.execute('SELECT count(*) FROM agents').fetchone()[0] == 4
            password = (state / 'private-server.password').read_bytes()
            second = subprocess.run([sys.executable, '-m', 'coordinator.cli', 'start', str(state)], cwd=ROOT, capture_output=True, text=True, timeout=10)
            assert second.returncode == 1
            assert (state / 'private-server.password').read_bytes() == password
            assert json.loads(cli('call', state, 'operator', 'get_task')) == []
            print('CLI register/issue/bridge/start/RPC/backup/duplicate-start passed', flush=True)
        finally:
            p.send_signal(signal.SIGINT)
            try: p.communicate(timeout=15)
            except subprocess.TimeoutExpired: p.kill(); p.communicate()
        assert not (state / 'private-server.password').exists()
        assert not (state / 'connection.json').exists()
        with sqlite3.connect(state / 'state.db') as db:
            db.execute("INSERT INTO tasks(id,kind,title,spec) VALUES('prior','plan','old','{}')")
        fresh = subprocess.Popen([str(ROOT / 'workbench'), 'fresh-start', str(repo)],
            env={**os.environ, 'WORKBENCH_STATE_ROOT': str(state.parent)},
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            import time
            from coordinator.service import socket_path
            deadline = time.monotonic() + 15
            while not socket_path(state).exists():
                if fresh.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError('Disposable fresh start failed')
                time.sleep(.1)
            assert json.loads(cli('call', state, 'operator', 'get_task')) == []
            archive, = (state / 'archives').glob('*.db')
            with sqlite3.connect(archive) as db:
                assert db.execute('SELECT id FROM tasks').fetchone()[0] == 'prior'
        finally:
            fresh.send_signal(signal.SIGINT)
            fresh.communicate(timeout=15)
        print('Fresh startup and previous-run archive passed', flush=True)
        print('Private child shutdown and secret-file cleanup passed', flush=True)


if __name__ == '__main__': main()
