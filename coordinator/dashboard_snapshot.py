"""Standalone read-only snapshot collector, also executed inside the VM via stdin."""
import json
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.request
import base64
from pathlib import Path
from contextlib import closing


def collect(state):
    import sys
    sys.path.insert(0,str(Path.home() / 'agent-workbench'))
    from coordinator.projection import control_snapshot
    from coordinator.telemetry import project
    state = Path(state).expanduser().resolve()
    with closing(sqlite3.connect((state / 'state.db').as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        agents = [dict(r) for r in db.execute('SELECT id,role,active FROM agents ORDER BY role,id')]
        tasks = [dict(r) for r in db.execute('SELECT id,kind,title,state,version,owner,revision FROM tasks ORDER BY rowid')]
        dependencies = [dict(r) for r in db.execute('SELECT task,dependency FROM deps')]
        executions = [dict(r) for r in db.execute('SELECT id,agent,session,state,created,payload FROM executions ORDER BY created DESC LIMIT 100')]
        reviews = [dict(r) for r in db.execute('SELECT task,version,revision,author,verdict,findings,created FROM reviews ORDER BY created DESC LIMIT 30')]
        events = [dict(r) for r in db.execute('SELECT seq,kind,author,body,created FROM events ORDER BY seq DESC LIMIT 60')]
        controls=control_snapshot(db)
        from coordinator.dashboard_checklist import checklist
        plan_checklist = checklist(db, state)
        for execution in executions:execution['timing']=project(db,execution)
        messages = [dict(r) for r in db.execute('SELECT sender,recipient,status,count(*) AS count FROM messages GROUP BY sender,recipient,status')]
    # Event bodies are deliberately projected onto known workflow fields.
    for event in events:
        try:
            body = json.loads(event.pop('body'))
        except (ValueError, TypeError):
            body = {}
        event['details'] = {k: v for k, v in body.items()
                            if k in ('task', 'task_id', 'execution', 'state', 'revision', 'verdict')
                            and isinstance(v, (str, int, bool))}
    activity = {}
    connection = state / 'connection.json'
    if connection.exists():
        try:
            config = json.loads(connection.read_text())
            password = Path(config['opencode_password_file']).read_text().strip()
            authorization = 'Basic ' + base64.b64encode(('opencode:' + password).encode()).decode()
            # One recent session per agent, including idle agents' last activity.
            sessions = {}
            for execution in executions:
                sessions.setdefault(execution['agent'], execution['session'])
            for agent, session in sessions.items():
                try:
                    request = urllib.request.Request(config['opencode_server'] + '/api/session/' + session + '/message?order=desc&limit=6',
                                                     headers={'Authorization': authorization})
                    with urllib.request.urlopen(request, timeout=2) as response:
                        data = json.load(response).get('data', [])
                    items = []
                    for message in data:
                        parts = []
                        for part in message.get('content', []):
                            if not isinstance(part, dict):
                                continue
                            status = part.get('state', {})
                            parts.append({'type': part.get('type'), 'tool': part.get('tool', part.get('name')),
                                          'status': status.get('status') if isinstance(status, dict) else None})
                        items.append({'type': message.get('type'), 'created': message.get('time', {}).get('created'), 'parts': parts})
                    activity[agent] = {'items': items, 'available': True}
                except Exception:
                    activity[agent] = {'items': [], 'available': False}
        except Exception:
            pass
    # Probe the existing socket without possessing or exposing a capability.
    import hashlib
    import os
    root = '/private/tmp' if sys.platform == 'darwin' else '/tmp'
    name = hashlib.sha256(str(state).encode()).hexdigest()[:20]
    path = f'{root}/awb-{os.getuid()}/{name}.sock'
    responsive = False
    try:
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(1)
            client.connect(path)
            client.sendall(b'{"method":"catalog","token":""}\n')
            with client.makefile('rb') as stream:
                responsive = json.loads(stream.readline(2048)).get('error') == 'Invalid capability'
    except Exception:
        pass
    for execution in executions:
        execution.pop('session', None)
        try:
            execution['task_id'] = json.loads(execution.pop('payload')).get('task_id')
        except (ValueError, TypeError):
            execution['task_id'] = None
    return {'captured_at': time.time(), 'coordinator_online': responsive, 'agents': agents,
            'tasks': tasks, 'dependencies': dependencies, 'executions': executions,
            'reviews': reviews, 'events': events, 'messages': messages, 'activity': activity, 'checklist': plan_checklist, **controls}


if __name__ == '__main__':
    # Resolve an existing project without registering or modifying it.
    repo = Path(sys.argv[1]).expanduser().resolve()
    common = subprocess.check_output(['git', '-C', str(repo), 'rev-parse', '--path-format=absolute', '--git-common-dir'], text=True).strip()
    identity = (Path(common) / 'agent-workbench-id').read_text().strip()
    if not identity or any(c not in 'abcdefghijklmnopqrstuvwxyz0123456789-' for c in identity):
        raise ValueError('Invalid project identity')
    state = Path.home() / '.local/share/agent-workbench/projects' / identity
    print(json.dumps(collect(state)))
