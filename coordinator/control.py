"""Durable operator decisions, product milestones, and task dispositions."""
import json
import re
import time
from .store import require, uid


class Control:
    def request_operator(self, actor, title, body, task_id=None):
        require(isinstance(title, str) and 0 < len(title) <= 160, 'Invalid title')
        require(isinstance(body, str) and 0 < len(body) <= 12000, 'Invalid request body')
        with self.store.tx() as db:
            if task_id:
                self.store.task(db, task_id)
            rid = uid('op_')
            db.execute('INSERT INTO operator_requests VALUES(?,?,?,?,?,?,?,?,?,?)',
                       (rid, None, task_id, title, body, 'pending', 0, '', actor['id'], time.time()))
            self.store.event(db, 'operator.requested', actor['id'], request=rid, task=task_id)
        return {'request_id': rid, 'state': 'pending', 'version': 0}

    def operator_requests(self, actor, include_resolved=False, cursor=0, request_id=None):
        require(isinstance(cursor,int) and cursor>=0,'Invalid cursor')
        with self.store.connect() as db:
            if request_id:
                row=db.execute('SELECT * FROM operator_requests WHERE id=?',(request_id,)).fetchone()
                require(row,'Unknown operator request');return dict(row)
            rows=db.execute("SELECT id,task,title,state,version,created FROM operator_requests WHERE state!='resolved' OR ? ORDER BY created DESC LIMIT 21 OFFSET ?",(include_resolved,cursor)).fetchall()
            return {'requests':[dict(r) for r in rows[:20]],'next_cursor':cursor+20 if len(rows)>20 else None}

    def resolve_operator_request(self, actor, request_id, expected_version, state, note, resume=False):
        require(state in ('acknowledged', 'resolved'), 'Invalid operator decision')
        require(isinstance(note, str) and 0 < len(note) <= 12000, 'Decision note required')
        with self.store.tx() as db:
            row = db.execute('SELECT * FROM operator_requests WHERE id=?', (request_id,)).fetchone()
            require(row and row['version'] == expected_version, 'Unknown or stale operator request')
            require(row['state'] != 'resolved', 'Request already resolved')
            db.execute('UPDATE operator_requests SET state=?,note=?,version=version+1 WHERE id=?', (state, note, request_id))
            if state=='resolved' and resume:
                planner=db.execute("SELECT id FROM agents WHERE role='planner' AND active=1 ORDER BY id LIMIT 1").fetchone()
                if planner:db.execute('INSERT OR IGNORE INTO handoffs VALUES(?,?,NULL,0)',('operator:'+request_id+':'+str(expected_version+1),planner[0]))
            self.store.event(db, 'operator.' + state, actor['id'], request=request_id, task=row['task'])
        return {'request_id': request_id, 'state': state, 'version': expected_version + 1}

    def define_milestone(self, actor, milestone_id, title, task_ids):
        require(bool(re.fullmatch(r'[A-Za-z0-9_-]{1,80}', milestone_id)), 'Invalid milestone ID')
        require(isinstance(title, str) and 0 < len(title) <= 200, 'Invalid title')
        require(isinstance(task_ids, list) and len(task_ids) == len(set(task_ids)), 'Invalid task list')
        with self.store.tx() as db:
            for task in task_ids:
                self.store.task(db, task)
            require(not db.execute('SELECT 1 FROM milestones WHERE id=?', (milestone_id,)).fetchone(), 'Milestone already exists')
            db.execute('INSERT INTO milestones VALUES(?,?,?,?,?,?)', (milestone_id, title, 'planned', 0, '', time.time()))
            db.executemany('INSERT INTO milestone_tasks VALUES(?,?)', [(milestone_id, task) for task in task_ids])
            self.store.event(db, 'milestone.created', actor['id'], milestone=milestone_id)
        return {'id': milestone_id, 'state': 'planned', 'version': 0}

    def update_milestone(self, actor, milestone_id, expected_version, state, evidence):
        require(state in ('planned', 'working', 'blocked', 'complete', 'deferred'), 'Invalid milestone state')
        require(isinstance(evidence, str) and 0 < len(evidence) <= 12000, 'Evidence or blocker required')
        with self.store.tx() as db:
            row = db.execute('SELECT * FROM milestones WHERE id=?', (milestone_id,)).fetchone()
            require(row and row['version'] == expected_version, 'Unknown or stale milestone')
            if state == 'complete':
                tasks = db.execute('SELECT t.state FROM milestone_tasks m JOIN tasks t ON t.id=m.task WHERE m.milestone=?', (milestone_id,)).fetchall()
                require(tasks and all(t['state'] in ('accepted', 'integrated') for t in tasks), 'Linked deliverables are not accepted')
            db.execute('UPDATE milestones SET state=?,evidence=?,version=version+1 WHERE id=?', (state, evidence, milestone_id))
            self.store.event(db, 'milestone.' + state, actor['id'], milestone=milestone_id)
        return {'id': milestone_id, 'state': state, 'version': expected_version + 1}

    def milestones(self, actor):
        with self.store.connect() as db:
            return [dict(r) | {'tasks': [t[0] for t in db.execute('SELECT task FROM milestone_tasks WHERE milestone=?', (r['id'],))]} for r in db.execute('SELECT * FROM milestones ORDER BY created')]

    def set_task_disposition(self, actor, task_id, expected_version, disposition, reason, replacement=None):
        require(disposition in ('active', 'deferred', 'superseded'), 'Invalid disposition')
        require(reason and len(reason) <= 12000, 'Reason required')
        with self.store.tx() as db:
            task = self.store.task(db, task_id, expected_version)
            require(not db.execute("SELECT 1 FROM executions WHERE state IN ('queued','reserved','sent','uncertain') AND (agent=? OR json_extract(payload,'$.task_id')=?)", (task['owner'], task_id)).fetchone(), 'Task has an outstanding execution')
            require(not db.execute("SELECT 1 FROM host_jobs WHERE task=? AND state IN ('claimed','running','uncertain')",(task_id,)).fetchone(),'Reconcile the task native job first')
            if disposition=='active' and task['state'] in ('assigned','working','awaiting_review','changes_requested','approved'):
                other=db.execute("SELECT 1 FROM tasks t WHERE t.owner=? AND t.id!=? AND t.state IN ('assigned','working','awaiting_review','changes_requested','approved') AND NOT EXISTS(SELECT 1 FROM task_dispositions d WHERE d.task=t.id AND d.disposition!='active')",(task['owner'],task_id)).fetchone()
                require(not other,'Worker already owns another unfinished block')
            if disposition == 'superseded':
                require(replacement and replacement != task_id, 'Replacement task required')
                target = self.store.task(db, replacement)
                require(target['state'] in ('accepted', 'integrated'), 'Replacement must be accepted')
            db.execute('INSERT INTO task_dispositions VALUES(?,?,?,?,?) ON CONFLICT(task) DO UPDATE SET disposition=excluded.disposition,replacement=excluded.replacement,reason=excluded.reason,created=excluded.created', (task_id, disposition, replacement, reason, time.time()))
            self.store.change(db, task)  # Version and audit history remain authoritative.
            self.store.event(db, 'task.disposition', actor['id'], task=task_id, disposition=disposition, reason=reason, replacement=replacement)
        return self.task_status(actor, task_id)
