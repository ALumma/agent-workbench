"""Transfer one stopped project between dedicated workbench guests via private tar."""
import argparse
import fcntl
import io
import json
import os
import re
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

HOME = Path.home()
STATES = Path('.local/share/agent-workbench/projects')


def git(repo, *args):
    return subprocess.check_output(['git', '-C', repo, *args])


def signature(path):
    return [git(path, 'rev-parse', 'HEAD').decode().strip(),
            git(path, 'status', '--porcelain=v1', '-z').hex()]


def export(repo, stream, native_history=False):
    marker = (repo / '.git/agent-workbench-id').read_text().strip()
    if not re.fullmatch(r'project-[0-9a-f]{32}', marker):
        raise ValueError('Invalid identity')
    state = HOME / STATES / marker
    with (state / 'private-server.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with sqlite3.connect(state / 'state.db') as db:
            for table, states in [('executions', ('queued','reserved','sent','uncertain')),
                                  ('host_jobs', ('queued','claimed','running','uncertain'))]:
                if db.execute(f'SELECT 1 FROM {table} WHERE state IN ({",".join("?" for _ in states)}) LIMIT 1', states).fetchone():
                    raise ValueError('Resolve outstanding jobs before migrating')
            if db.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()[0]:
                raise ValueError('State database is busy')
        paths = [Path(os.fsdecode(field[9:])) for field in git(repo,'worktree','list','--porcelain','-z').split(b'\0')
                 if field.startswith(b'worktree ') and Path(os.fsdecode(field[9:])).is_dir()]
        manifest = {'home':str(HOME),'repo':str(repo.relative_to(HOME)), 'id':marker,
                    'trees':{str(p.relative_to(HOME)):signature(p) for p in paths}}
        with tempfile.TemporaryDirectory() as temporary, tarfile.open(fileobj=stream,mode='w|gz') as tar:
            if native_history:
                native = Path('.local/share/opencode/opencode.db')
                snapshot = Path(temporary)/'opencode.db'
                with sqlite3.connect((HOME/native).as_uri()+'?mode=ro', uri=True) as src, sqlite3.connect(snapshot) as dest:
                    src.backup(dest)
                tar.add(snapshot,arcname=str(native))
                manifest['native_history'] = True
            def include(info):
                if Path(info.name).parent == STATES / marker and Path(info.name).name in {
                    'connection.json','opencode.json','private-server.password','private-server.log',
                    'state.db-wal','state.db-shm','coordinator.pid'}:
                    return None
                return info
            for p in [*paths,state]:
                tar.add(p,arcname=str(p.relative_to(HOME)),filter=include)
            data = json.dumps(manifest).encode()
            info = tarfile.TarInfo('manifest.json')
            info.size = len(data)
            tar.addfile(info,io.BytesIO(data))


def restore(stream):
    with tempfile.TemporaryDirectory(dir=HOME) as tmp:
        stage = Path(tmp)
        with tarfile.open(fileobj=stream,mode='r|gz') as tar:
            tar.extractall(stage,filter='data')
        m = json.loads((stage/'manifest.json').read_bytes())
        old = Path(m['home'])
        trees = [Path(p) for p in m['trees']]
        repo = Path(m['repo'])
        state = STATES / m['id']
        items = [*trees,state]
        if m.get('native_history'):
            items.append(Path('.local/share/opencode/opencode.db'))
        if repo not in trees or any(p.is_absolute() or '..' in p.parts or p == Path('.') for p in items):
            raise ValueError('Invalid migration paths')
        if any(os.path.lexists(HOME/p) for p in items):
            raise ValueError('Destination exists. Import requires a fresh project destination.')
        moved = []
        try:
            for p in items:
                (HOME/p).parent.mkdir(parents=True,exist_ok=True)
                (stage/p).rename(HOME/p)
                moved.append(p)
            for p in trees:
                if p != repo:
                    pointer = HOME/p/'.git'
                    target = Path(pointer.read_text().strip().removeprefix('gitdir: ')).relative_to(old/repo/'.git/worktrees')
                    common = HOME/repo/'.git/worktrees'/target
                    pointer.write_text('gitdir: '+str(common)+'\n')
                    (common/'gitdir').write_text(str(pointer)+'\n')
                if signature(HOME/p) != m['trees'][str(p)]:
                    raise ValueError('Worktree verification failed: '+str(p))
            for file in ['project.json','settings.json']:
                path = HOME/state/file
                if path.exists():
                    path.write_text(path.read_text().replace(str(old)+'/',str(HOME)+'/'))
            with sqlite3.connect(HOME/state/'state.db') as db:
                db.execute('UPDATE tasks SET worktree=? || substr(worktree,?) WHERE substr(worktree,1,?)=?',
                           (str(HOME),len(str(old))+1,len(str(old))+1,str(old)+'/'))
                db.execute('UPDATE agents SET session=NULL')
                if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                    raise ValueError('Database integrity check failed')
            print(f'Restored {len(trees)} verified worktrees and project {m["id"]}.')
        except BaseException:
            for p in reversed(moved):
                (stage/p).parent.mkdir(parents=True,exist_ok=True)
                (HOME/p).rename(stage/p)
            raise


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['export','restore'])
    parser.add_argument('project',nargs='?')
    parser.add_argument('--with-native-history', action='store_true', help='Include OpenCode database from a dedicated project VM')
    args = parser.parse_args()
    if args.action == 'export':
        export((HOME/'projects'/args.project).resolve(),sys.stdout.buffer,args.with_native_history)
    else:
        restore(sys.stdin.buffer)
