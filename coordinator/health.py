"""Read the current workflow and check that its coordinator answers local RPC."""
import json
import socket
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from .service import socket_path


def report(state):
    state = Path(state).expanduser().resolve()
    # A rejected anonymous catalog request verifies a responsive coordinator.
    # This probe needs no capability and does not write a workflow event.
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(2)
        try:
            client.connect(str(socket_path(state)))
            client.sendall(b'{"method":"catalog","token":""}\n')
            with client.makefile('rb') as stream:
                response = json.loads(stream.readline(2048))
            if response.get('error') != 'Invalid capability':
                return 'CHECK SERVICE — unexpected coordinator response.'
        except (OSError, ValueError):
            return 'SERVICE UNREACHABLE — check the terminal running workbench start.'

    with closing(sqlite3.connect((state / 'state.db').as_uri() + '?mode=ro',
                                 uri=True, timeout=2)) as db:
        db.execute('BEGIN')
        active = db.execute("""SELECT agent,state,created,id FROM executions
            WHERE state IN ('sent','uncertain','queued','reserved') ORDER BY created""").fetchall()
        paused = db.execute("SELECT value FROM meta WHERE key='workflow_paused'").fetchone()
        plan = db.execute("SELECT value FROM meta WHERE key='current_plan'").fetchone()
        tasks = db.execute("SELECT id,kind,state FROM tasks ORDER BY rowid").fetchall()
    if paused and json.loads(paused[0]):
        return 'PAUSED — operator resume is required; workflow state is preserved.'
    relevant = [(i, s) for i, k, s in tasks if k != 'plan' or not plan or i == json.loads(plan[0])]
    todo = [(i, s) for i, s in relevant if s not in ('integrated','accepted','cancelled')]
    if active:
        lines = []
        for agent, status, created, eid in active:
            age = max(0, int(time.time() - created))
            label = 'WAITING'
            if status == 'uncertain' and age >= 60:
                label = 'CHECK DELIVERY'
            elif age >= 600:
                label = 'LONG WAIT'
            lines.append(f'{label} — {agent} request {status}, reserved {age//60}m {age%60}s ago.')
            if label != 'WAITING':
                lines.append(f'  Inspect execution {eid} before retrying.')
        if todo:
            lines.append('Tasks: ' + ', '.join(f'{i} ({s})' for i, s in todo[:5]))
        return '\n'.join(lines)
    if todo:
        return 'NEEDS ATTENTION — no active execution for unfinished work: ' + ', '.join(
            f'{i} ({s})' for i, s in todo[:5]) + '.'
    return 'IDLE — coordinator is responding; no queued or running turns.'
