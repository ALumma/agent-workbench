"""Compact, read-only native session activity diagnostics."""
import time


def report(engine, execution=None):
    with engine.store.connect() as db:
        if execution:
            rows = db.execute('SELECT * FROM executions WHERE id=?', (execution,)).fetchall()
        else:
            rows = db.execute("""SELECT * FROM executions WHERE state IN
                ('queued','reserved','sent','uncertain') ORDER BY created""").fetchall()
    if not rows:
        return 'No matching active executions.'
    lines = []
    for row in rows:
        lines.append(f"{row['agent']}: {row['state']} | execution {row['id']}")
        try:
            response = engine.adapter.messages(row['session'])
            messages = response.get('data', []) if isinstance(response, dict) else response
            messages.sort(key=lambda m: m.get('time', {}).get('created', 0), reverse=True)
            for message in messages[:12]:
                stamp = message.get('time', {}).get('created')
                age = 'unknown age'
                if isinstance(stamp, (int, float)):
                    stamp = stamp / 1000 if stamp > 1e11 else stamp
                    seconds = max(0, int(time.time() - stamp))
                    age = f'{seconds//60}m {seconds%60}s ago'
                parts = []
                for part in message.get('content', []):
                    if not isinstance(part, dict):
                        continue
                    state = part.get('state', {})
                    status = state.get('status', '') if isinstance(state, dict) else ''
                    parts.append(' '.join(filter(None, [part.get('type', ''), part.get('tool', part.get('name', '')), status])))
                lines.append(f"  {age} | {message.get('type', 'unknown')} | {', '.join(parts)}")
        except Exception:
            lines.append('  Native activity unavailable; execution lease retained.')
    return '\n'.join(lines)
