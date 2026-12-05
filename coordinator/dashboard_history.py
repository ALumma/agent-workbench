"""Read-only, paged agent transcripts and native usage projections."""
import json
import re
import sys
from urllib.parse import quote


def duration(times, end='completed'):
    start, finish = times.get('created'), times.get(end)
    if not isinstance(start, (int, float)) or not isinstance(finish, (int, float)):
        return None
    return max(0, (finish - start) / 1000)


def usage(tokens):
    tokens = tokens or {}
    cache = tokens.get('cache') or {}
    values = {key: tokens.get(key, 0) for key in ('input', 'output', 'reasoning')}
    values.update(cached=cache.get('read', 0), cache_write=cache.get('write', 0))
    values = {k: v if isinstance(v, (int, float)) else 0 for k, v in values.items()}
    values['total'] = sum(values.values())
    return values


def tool_action(part):
    state = part.get('state') or {}
    if not isinstance(state, dict):
        state = {}
    def redact(value):
        if isinstance(value, dict):
            return {key: '[redacted]' if any(word in key.lower() for word in ('password', 'secret', 'token', 'apikey', 'api_key', 'authorization')) else redact(item) for key, item in value.items()}
        if isinstance(value, list):
            return [redact(item) for item in value]
        return value
    arguments = json.dumps(redact(state.get('input') or {}), indent=2)
    output = state.get('output', state.get('error', ''))
    if not output and isinstance(state.get('content'), list):
        output = '\n'.join(p.get('text', '') for p in state['content']
                           if isinstance(p, dict) and p.get('type') == 'text')
    if not isinstance(output, str):
        output = json.dumps(redact(output), ensure_ascii=False)
    if any(secret in arguments.lower() for secret in ('private-server.log', 'opencode.json', 'capabilities/', 'password', 'api_key', 'apikey', 'authorization')):
        output = '[Sensitive tool output withheld]'
    output = re.sub(r'(?i)(bearer\s+)[^\s"\']+', r'\1[redacted]', output)
    output = re.sub(r'(?i)((?:api[_-]?key|password|token|secret)\s*["\']?\s*[:=]\s*["\']?)[^\s"\',}]+', r'\1[redacted]', output)
    return {'name': part.get('tool', part.get('name', 'tool')), 'status': state.get('status', ''),
            'arguments': arguments, 'arguments_truncated': False,
            'seconds': duration(part.get('time') or {}),
            'output': output, 'output_truncated': False}


def history(engine, agent, session=None, cursor=None):
    with engine.store.connect() as db:
        identity = db.execute('SELECT id,role FROM agents WHERE id=?', (agent,)).fetchone()
        if not identity:
            raise ValueError('Unknown agent')
        rows = db.execute('SELECT session,id,state,created FROM executions WHERE agent=? ORDER BY created DESC', (agent,)).fetchall()
    sessions = []
    for row in rows:
        if row['session'] and not any(s['id'] == row['session'] for s in sessions):
            sessions.append({'id': row['session'], 'execution': row['id'], 'state': row['state'], 'created': row['created']})
    result = {'agent': agent, 'role': identity['role'], 'sessions': sessions, 'messages': []}
    if not sessions:
        return result
    session = session or sessions[0]['id']
    if session not in {s['id'] for s in sessions}:
        raise ValueError('Session does not belong to this agent')
    result['session'] = session
    try:
        meta = engine.adapter.api('GET', '/api/session/' + quote(session, safe=''), timeout=5).get('data', {})
        result['usage'] = usage(meta.get('tokens')) if meta.get('tokens') is not None else None
        path = '/api/session/' + quote(session, safe='') + '/message?order=desc&limit=30'
        if cursor:
            path += '&cursor=' + quote(cursor, safe='')
        page = engine.adapter.api('GET', path, timeout=5)
        result['next_cursor'] = (page.get('cursor') or {}).get('next')
        for message in page.get('data', []):
            kind = message.get('type')
            if kind not in ('user', 'assistant'):
                continue
            parts = message.get('content') or []
            # Visible answers only. Reasoning is represented by usage/timing, not private text.
            text = message.get('text', '') or '\n'.join(p.get('text', '') for p in parts if isinstance(p, dict) and p.get('type') == 'text') if kind == 'user' else '\n'.join(p.get('text', '') for p in parts if isinstance(p, dict) and p.get('type') == 'text')
            times = message.get('time') or {}
            result['messages'].append({'id': message.get('id'), 'role': kind, 'text': text,
                'created': times.get('created'), 'completed': times.get('completed'), 'usage': usage(message.get('tokens')) if message.get('tokens') is not None else None,
                'model_seconds': duration(times, 'streamed'), 'elapsed_seconds': duration(times),
                'tools': [tool_action(p) for p in parts if isinstance(p, dict) and p.get('type') == 'tool']})
        return result
    except Exception:
        result['error'] = 'Native history unavailable. The session may belong to a previous server.'
        return result


def main():
    from pathlib import Path
    sys.path.insert(0, str(Path.home() / 'agent-workbench'))
    import subprocess
    from coordinator.cli import load
    common = subprocess.check_output(['git', '-C', sys.argv[1], 'rev-parse', '--path-format=absolute', '--git-common-dir'], text=True).strip()
    identity = (Path(common) / 'agent-workbench-id').read_text().strip()
    if not identity or any(c not in 'abcdefghijklmnopqrstuvwxyz0123456789-' for c in identity):
        raise ValueError('Invalid project identity')
    _, engine = load(Path.home() / '.local/share/agent-workbench/projects' / identity)
    request = json.load(sys.stdin)
    print(json.dumps(history(engine, **request)))


if __name__ == '__main__':
    main()
