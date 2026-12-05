"""Planner chat through the existing operator RPC and durable execution inbox."""
import fcntl
import json
import sqlite3
import subprocess
import sys
import uuid
from pathlib import Path

MARKER = '[Workbench operator chat '


def conversation(engine):
    with engine.store.connect() as db:
        planner = db.execute("SELECT id,session FROM agents WHERE role='planner' AND active=1 ORDER BY id LIMIT 1").fetchone()
        if not planner:
            return {'messages': [], 'busy': False, 'available': False}
        execution = db.execute("SELECT id,state FROM executions WHERE agent=? AND state IN ('queued','reserved','sent','uncertain') ORDER BY created DESC LIMIT 1", (planner['id'],)).fetchone()
    result = {'messages': [], 'busy': bool(execution), 'available': True,
              'execution': dict(execution) if execution else None, 'project': Path(engine.worktrees.repo).name}
    response = {'data': []}
    if planner['session']:
        try:
            response = engine.adapter.api('GET', f"/api/session/{planner['session']}/message?order=desc&limit=40", timeout=5)
        except Exception:
            response = {'data': []}
            result['native_unavailable'] = True
    for message in reversed(response.get('data', [])):
        kind = message.get('type')
        text = ''
        if kind == 'user' and message.get('text', '').startswith(MARKER):
            text = message['text'].split('\n\n', 1)[-1]
        elif kind == 'assistant':
            text = '\n'.join(part.get('text', '') for part in message.get('content', [])
                             if isinstance(part, dict) and part.get('type') == 'text')
        if text:
            result['messages'].append({'id': message['id'], 'role': 'user' if kind == 'user' else 'planner',
                                       'text': text, 'created': message.get('time', {}).get('created')})
    with engine.store.tx() as db:
        for message in result['messages']:
            stamp=message['created'] or 0
            stamp=stamp/1000 if stamp>1e11 else stamp
            db.execute('INSERT OR IGNORE INTO chat_history VALUES(?,?,?,?,?)',(message['id'],planner['id'],message['role'],message['text'],stamp))
        result['messages']=[{'id':r['id'],'role':r['role'],'text':r['body'],'created':r['created']} for r in reversed(db.execute('SELECT * FROM chat_history WHERE agent=? ORDER BY created DESC,rowid DESC LIMIT 100',(planner['id'],)).fetchall())]
    return result


def send(engine, state, request_id, text):
    from coordinator import service
    try:
        normalized = str(uuid.UUID(request_id))
    except (ValueError, TypeError, AttributeError):
        raise ValueError('Invalid message identifier') from None
    if normalized != request_id or not isinstance(text, str) or not text.strip() or len(text) > 12000:
        raise ValueError('Message must contain between 1 and 12000 characters')
    prompt = MARKER + request_id + ']\n\n' + text
    # Serialize dashboard sends across processes and make ambiguous retries recoverable.
    # All workflow changes still pass through the operator-authorized coordinator RPC.
    lock = Path(state) / 'planner-chat.lock'
    with lock.open('a') as stream:
        lock.chmod(0o600)
        fcntl.flock(stream, fcntl.LOCK_EX)
        with engine.store.connect() as db:
            planner = db.execute("SELECT id FROM agents WHERE role='planner' AND active=1 ORDER BY id LIMIT 1").fetchone()
            if not planner:
                raise ValueError('No active planner is configured')
            rows = db.execute('SELECT id,state,payload FROM executions WHERE agent=? ORDER BY created DESC', (planner['id'],)).fetchall()
            for row in rows:
                payload = json.loads(row['payload'])
                prior = payload.get('operator_note') or payload.get('text', '')
                if prior.startswith(MARKER + request_id + ']\n\n'):
                    if prior != prompt:
                        raise ValueError('Message identifier already belongs to different content')
                    return {'execution': row['id'], 'state': row['state'], 'reused': True}
            if any(row['state'] in ('queued','reserved','sent','uncertain') for row in rows):
                raise ValueError('Planner already has an outstanding request. Wait for it to finish before sending.')
        token = (Path(state) / 'capabilities/operator').read_text().strip()
        return service.request(service.socket_path(state), token, 'launch_agent',
                               {'agent': planner['id'], 'directory': str(engine.worktrees.repo), 'text': prompt})


def main():
    # This script is sent directly to the VM, so updating a running coordinator is unnecessary.
    sys.path.insert(0, str(Path.home() / 'agent-workbench'))
    from coordinator.cli import load
    from coordinator.store import GateError
    repo = Path(sys.argv[1]).resolve()
    common = subprocess.check_output(['git', '-C', str(repo), 'rev-parse', '--path-format=absolute', '--git-common-dir'], text=True).strip()
    identity = (Path(common) / 'agent-workbench-id').read_text().strip()
    if not identity or any(c not in 'abcdefghijklmnopqrstuvwxyz0123456789-' for c in identity):
        raise ValueError('Invalid project identity')
    state = Path.home() / '.local/share/agent-workbench/projects' / identity
    _, engine = load(state)
    try:
        if sys.argv[2]=='operator':
            payload=json.load(sys.stdin)
            from coordinator import service
            result=service.request(service.socket_path(state),(state/'capabilities/operator').read_text().strip(),'resolve_operator_request',payload)
        elif sys.argv[2] == 'read':
            result = conversation(engine)
        else:
            request = json.load(sys.stdin)
            result = send(engine, state, request.get('request_id'), request.get('text'))
        print(json.dumps({'result': result}))
    except (ValueError, GateError) as error:
        print(json.dumps({'error': str(error)}))
    except Exception:
        print(json.dumps({'error': 'Planner connection unavailable. If sending, retry the same message to reconcile its delivery.'}))


if __name__ == '__main__':
    main()
