"""Native usage counters and separate queue, maintenance, model and tool timing."""
import json
import time
from urllib.parse import quote


def elapsed(times, end):
    a, b = times.get('created'), times.get(end)
    return max(0, (b-a)/1000) if isinstance(a,(int,float)) and isinstance(b,(int,float)) else None


def collect(engine, row):
    adapter = getattr(engine, 'adapter', None)
    if not callable(getattr(adapter, 'messages', None)):
        return None
    with engine.store.connect() as db:
        timing = db.execute('SELECT admitted FROM execution_timing WHERE execution=?', (row['id'],)).fetchone()
    since = timing[0] if timing and timing[0] else row['created']
    page = adapter.messages(row['session'])
    if not isinstance(page, dict) or not isinstance(page.get('data'), list):
        return None
    latest_tokens = None
    safe = True
    for index in range(100):
        stop = False
        for message in page.get('data', []):
            if message.get('type') != 'assistant':
                continue
            stamp = (message.get('time') or {}).get('created', 0)/1000
            if stamp < since:
                stop = True; continue
            parts = message.get('content') or []
            if index == 0 and any((p.get('state') or {}).get('status') == 'running' for p in parts if p.get('type') == 'tool' and isinstance(p.get('state'),dict)):
                safe = False
            tokens = message.get('tokens')
            if not isinstance(tokens, dict):
                continue
            cache = tokens.get('cache') or {}
            context = tokens.get('input',0)+cache.get('read',0)+cache.get('write',0)
            if latest_tokens is None:
                latest_tokens = context
            tool_seconds = sum(elapsed(p.get('time') or {}, 'completed') or 0 for p in parts if p.get('type') == 'tool')
            with engine.store.tx() as db:
                text='\n'.join(p.get('text','') for p in parts if p.get('type')=='text')
                if text and row['agent'] and db.execute("SELECT role FROM agents WHERE id=?",(row['agent'],)).fetchone()[0]=='planner':
                    db.execute('INSERT OR IGNORE INTO chat_history VALUES(?,?,?,?,?)',(message['id'],row['agent'],'planner',text,stamp))
                known = db.execute('SELECT 1 FROM native_steps WHERE session=? AND message=?', (row['session'],message['id'])).fetchone()
                db.execute('INSERT INTO native_steps VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(session,message) DO UPDATE SET model_seconds=excluded.model_seconds,tool_seconds=excluded.tool_seconds',
                           (row['session'],message['id'],row['id'],row['agent'],stamp,context,tokens.get('output',0),tokens.get('reasoning',0),cache.get('read',0),elapsed(message.get('time') or {},'streamed'),tool_seconds))
            if known:
                stop = True
        cursor = (page.get('cursor') or {}).get('next')
        if stop or not cursor:
            break
        page = adapter.api('GET', f"/api/session/{quote(row['session'],safe='')}/message?cursor={quote(cursor,safe='')}&limit=30", timeout=5)
    return {'context_tokens': latest_tokens, 'safe_boundary': safe}


def project(db, execution, now=None):
    now = time.time() if now is None else now
    row = db.execute('SELECT * FROM execution_timing WHERE execution=?', (execution['id'],)).fetchone()
    admitted, finished = (row['admitted'],row['finished']) if row else (None,None)
    queue_end = admitted or finished or now
    maintenance = sum(max(0,min(queue_end,p['ended'] or now)-max(execution['created'],p['started'])) for p in db.execute('SELECT * FROM pause_intervals'))
    steps = db.execute('SELECT count(*) AS steps,sum(input_tokens) AS input_tokens,sum(output_tokens) AS output_tokens,sum(reasoning_tokens) AS reasoning_tokens,sum(cached_tokens) AS cached_tokens,sum(model_seconds) AS model_seconds,sum(tool_seconds) AS tool_seconds FROM native_steps WHERE execution=?', (execution['id'],)).fetchone()
    return {'admitted_at':admitted,'finished_at':finished,'queue_seconds':max(0,queue_end-execution['created']-maintenance),
            'maintenance_seconds':maintenance,'request_seconds':max(0,(finished or now)-admitted) if admitted else None,
            'timing_source':row['source'] if row else 'unavailable','usage':dict(steps) if steps else None}
