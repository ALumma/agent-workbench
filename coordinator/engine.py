"""Role-authorized workflow. Prompts cannot override these gates."""
import hashlib
import json
import time
from .store import Store, require, uid
from .git import git

PLAN_FIELDS = ('acceptance', 'dependencies', 'contracts', 'risks', 'investigations')


class Engine:
    def __init__(self, store, worktrees=None, max_workers=2, max_requests=1):
        require(1 <= max_workers <= 3, 'Worker limit must be between one and three')
        require(max_requests >= 1, 'Limits must be positive')
        self.store, self.worktrees = store, worktrees
        self.max_workers, self.max_requests = max_workers, max_requests
        self._running = set()

    def call(self, actor, method, args):
        require(method in TOOLS, 'Unknown tool')
        require(actor['role'] in TOOLS[method]['roles'], 'Role cannot call this tool')
        return getattr(self, method)(actor, **args)

    def get_task(self, actor, task_id=None):
        with self.store.connect() as db:
            if task_id:
                t = self.store.task(db, task_id)
                t['dependencies'] = [r[0] for r in db.execute('SELECT dependency FROM deps WHERE task=?', (task_id,))]
                t['reviews'] = [dict(r) for r in db.execute('SELECT * FROM reviews WHERE task=?', (task_id,))]
                t['submissions'] = [dict(r) for r in db.execute('SELECT * FROM submissions WHERE task=? ORDER BY version', (task_id,))]
                return t
            return [dict(r) for r in db.execute('SELECT * FROM tasks ORDER BY rowid')]

    def create_task(self, actor, task_id, kind, title, spec, dependencies=None):
        import re
        require(bool(re.fullmatch(r'[A-Za-z0-9_-]{1,80}', task_id)), 'Invalid task ID')
        require(kind in ('plan', 'implementation', 'investigation', 'integration'), 'Unknown deliverable kind')
        require(isinstance(spec, dict) and all(k in spec for k in PLAN_FIELDS), 'Specification needs acceptance, dependencies, contracts, risks, investigations')
        dependencies = list(dependencies or [])
        with self.store.tx() as db:
            require(not db.execute('SELECT 1 FROM tasks WHERE id=?', (task_id,)).fetchone(), 'Task already exists')
            p = db.execute("SELECT value FROM meta WHERE key='current_plan'").fetchone()
            if kind == 'plan' and p:
                current = self.store.task(db, json.loads(p[0]))
                require(current['state'] in ('accepted', 'cancelled', 'integrated'),
                        f"Revise current plan {current['id']} in place; read its latest review")
            if kind != 'plan':
                require(p is not None, 'Create a plan first')
                dependencies.append(json.loads(p[0]))
            for dep in set(dependencies):
                require(dep != task_id, 'Dependency cycle')
                self.store.task(db, dep)
            db.execute('INSERT INTO tasks(id,kind,title,spec) VALUES(?,?,?,?)', (task_id, kind, title, json.dumps(spec)))
            for dep in set(dependencies):
                db.execute('INSERT INTO deps VALUES(?,?)', (task_id, dep))
            if kind == 'plan':
                db.execute("INSERT INTO meta VALUES('current_plan',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (json.dumps(task_id),))
            self.store.event(db, 'task.created', actor['id'], task=task_id)
        return self.get_task(actor, task_id)

    def ready_task(self, actor, task_id, expected_version):
        with self.store.tx() as db:
            t = self.store.task(db, task_id, expected_version)
            require(t['kind'] in ('implementation', 'investigation'), 'Plans submit directly; integration uses prepare_integration')
            require(t['state'] == 'planned', 'Task is not planned')
            self._dependencies(db, t)
            self.store.change(db, t, state='ready')
            self.store.event(db, 'task.ready', actor['id'], task=task_id)
        return self.get_task(actor, task_id)

    def _dependencies(self, db, t):
        for r in db.execute('SELECT dependency FROM deps WHERE task=?', (t['id'],)):
            require(self.store.task(db, r[0])['state'] in ('accepted', 'integrated'), 'Dependency not accepted: ' + r[0])
        if t['kind'] != 'plan':
            p = db.execute("SELECT value FROM meta WHERE key='current_plan'").fetchone()
            require(p and self.store.task(db, json.loads(p[0]))['state'] == 'accepted', 'Current plan requires review/acceptance')

    def assign_task(self, actor, task_id, expected_version, worker):
        with self.store.tx() as db:
            t = self.store.task(db, task_id, expected_version)
            require(t['state'] == 'ready' and t['kind'] in ('implementation', 'investigation'), 'Task is not assignable')
            self._dependencies(db, t)
            a = db.execute('SELECT role,active FROM agents WHERE id=?', (worker,)).fetchone()
            require(a and a['role'] == 'worker' and a['active'], 'Unknown worker')
            active = list(db.execute("SELECT owner FROM tasks WHERE kind IN ('implementation','investigation') AND state IN ('assigned','working','awaiting_review','changes_requested','approved')"))
            require(len(active) < self.max_workers, 'Worker concurrency limit')
            require(all(r[0] != worker for r in active), 'Worker already owns an unfinished block')
            require(self.worktrees is not None, 'Git worktrees unavailable')
            info = self.worktrees.create(t)
            self.store.change(db, t, state='assigned', owner=worker, **info)
            self.store.event(db, 'task.assigned', actor['id'], task=task_id, worker=worker)
        return self.get_task(actor, task_id)

    def start_task(self, actor, task_id, expected_version):
        with self.store.tx() as db:
            t = self.store.task(db, task_id, expected_version)
            require(t['owner'] == actor['id'], 'Not task owner')
            require(t['state'] in ('assigned', 'changes_requested'), 'Task cannot start')
            self._dependencies(db, t)
            self.store.change(db, t, state='working')
            self.store.event(db, 'task.working', actor['id'], task=task_id)
        return {'task': self.get_task(actor, task_id), 'memory': self.read_memory(actor), 'messages': self.read_messages(actor)}

    def submit_work(self, actor, task_id, expected_version, revision=None, files=None, tests=None, rationale='', risks=None, document=None):
        with self.store.tx() as db:
            t = self.store.task(db, task_id, expected_version)
            require(t['kind'] != 'integration', 'Integration candidate is immutable; create another candidate')
            if t['kind'] == 'plan':
                current = db.execute("SELECT value FROM meta WHERE key='current_plan'").fetchone()
                require(current and json.loads(current[0]) == task_id, 'Only the current plan can be revised')
                require(actor['role'] == 'planner', 'Only planner submits plans')
                require(t['state'] in ('planned', 'working', 'changes_requested', 'approved', 'accepted'), 'Plan cannot be submitted')
                require(isinstance(document, dict) and all(k in document for k in PLAN_FIELDS), 'Incomplete plan document')
                revision = hashlib.sha256(json.dumps(document, sort_keys=True).encode()).hexdigest()
                require(t['state'] != 'changes_requested' or revision != t['revision'], 'Change the plan document to address the review before resubmitting')
                files = []
            else:
                require(t['owner'] == actor['id'] and actor['role'] == 'worker', 'Not implementation owner')
                require(t['state'] in ('working', 'approved', 'awaiting_review'), 'Task cannot be submitted')
                require(tests and rationale and isinstance(risks, list), 'Test evidence, rationale and risks required')
                require(self.worktrees is not None, 'Git validation unavailable')
                self.worktrees.verify(t, revision, files or [])
                self._dependencies(db, t)
            artifact = {'files': files or [], 'tests': tests, 'rationale': rationale, 'risks': risks or [], 'document': document}
            db.execute('INSERT INTO submissions VALUES(?,?,?,?,?,?,?)', (uid('submission-'), task_id, t['version'] + 1, revision, json.dumps(artifact), actor['id'], time.time()))
            self.store.change(db, t, state='awaiting_review', revision=revision, artifact=json.dumps(artifact), owner=actor['id'])
            self.store.event(db, 'work.submitted', actor['id'], task=task_id, revision=revision)
        return self.get_task(actor, task_id)

    def submit_review(self, actor, task_id, expected_version, revision, verdict, findings):
        require(verdict in ('approve', 'changes_requested'), 'Unknown review verdict')
        require(isinstance(findings, list) and all(isinstance(f, dict) and 'blocking' in f and 'evidence' in f and 'severity' in f for f in findings), 'Structured findings required')
        require(verdict != 'approve' or not any(f['blocking'] for f in findings), 'Blocking findings prevent approval')
        with self.store.tx() as db:
            t = self.store.task(db, task_id, expected_version)
            require(t['state'] == 'awaiting_review', 'Task is not awaiting review')
            require(t['owner'] != actor['id'], 'Cannot review own work')
            require(t['revision'] == revision, 'Review revision mismatch')
            if t['worktree']:
                self.worktrees.verify(t, revision, json.loads(t['artifact'])['files'])
            db.execute('INSERT INTO reviews VALUES(?,?,?,?,?,?,?,?)', (uid('review-'), task_id, t['version'], revision, actor['id'], verdict, json.dumps(findings), time.time()))
            attempts = t['attempts'] + (verdict == 'changes_requested')
            state = 'approved' if verdict == 'approve' else 'changes_requested'
            self.store.change(db, t, state=state, attempts=attempts)
            self.store.event(db, 'review.' + verdict, actor['id'], task=task_id, revision=revision, state=state)
        return self.get_task(actor, task_id)

    def accept_task(self, actor, task_id, expected_version):
        with self.store.tx() as db:
            t = self.store.task(db, task_id, expected_version)
            require(t['state'] == 'approved', 'Mandatory review has not approved this revision')
            review = db.execute('SELECT * FROM reviews WHERE task=? ORDER BY rowid DESC LIMIT 1', (task_id,)).fetchone()
            require(review and review['verdict'] == 'approve' and review['revision'] == t['revision'] and review['version'] == t['version'] - 1, 'Approval is stale')
            self._dependencies(db, t)
            if t['worktree']:
                self.worktrees.verify(t, t['revision'], json.loads(t['artifact'])['files'])
            self.store.change(db, t, state='accepted')
            self.store.event(db, 'task.accepted', actor['id'], task=task_id, revision=t['revision'])
        return self.get_task(actor, task_id)

    def read_submission(self, actor, task_id, revision, cursor=0, submission_version=None):
        """Read immutable submission JSON, one bounded page at a time."""
        require(type(cursor) is int and cursor >= 0, 'Invalid page cursor')
        with self.store.connect() as db:
            row = db.execute("""SELECT version, artifact FROM submissions
                WHERE task=? AND revision=? AND (? IS NULL OR version=?)
                ORDER BY version DESC LIMIT 1""",
                (task_id, revision, submission_version, submission_version)).fetchone()
        require(row is not None, 'Unknown submission')
        artifact = row['artifact']
        require(cursor <= len(artifact), 'Cursor outside submission')
        end = min(cursor + 2400, len(artifact))
        return {'task_id': task_id, 'revision': revision, 'submission_version': row['version'],
                'text': artifact[cursor:end], 'next_cursor': end if end < len(artifact) else None}

    def review_evidence(self, actor, task_id):
        t = self.get_task(actor, task_id)
        return {'task': t, 'patch': self.worktrees.evidence(t) if t['worktree'] else None}

    def prepare_integration(self, actor, task_id, expected_version, source_task):
        with self.store.tx() as db:
            t = self.store.task(db, task_id, expected_version)
            source = self.store.task(db, source_task)
            require(t['kind'] == 'integration' and t['state'] in ('planned', 'changes_requested'), 'Integration needs a fresh or revisable block')
            require(source['kind'] == 'implementation' and source['state'] == 'accepted', 'Source must be accepted implementation')
            self._dependencies(db, t)
            self.worktrees.verify(source, source['revision'], json.loads(source['artifact'])['files'])
            info = self.worktrees.candidate(t, source)
            files = self.worktrees.verify({**t, **info}, info['revision'], json.loads(source['artifact'])['files'])
            artifact = {'target_branch': git(self.worktrees.repo, 'symbolic-ref', 'HEAD'), 'source_task': source_task, 'source_revision': source['revision'], 'files': files, 'tests': [], 'rationale': 'Integration candidate; run combined checks before submission', 'risks': []}
            # Candidate remains working until combined test evidence is supplied.
            self.store.change(db, t, state='working', owner=actor['id'], artifact=json.dumps(artifact), **info)
            self.store.event(db, 'integration.prepared', actor['id'], task=task_id)
        return self.get_task(actor, task_id)

    def submit_integration(self, actor, task_id, expected_version, tests, risks):
        require(tests and isinstance(risks, list), 'Combined test evidence and risks required')
        with self.store.tx() as db:
            t = self.store.task(db, task_id, expected_version)
            require(t['kind'] == 'integration' and t['state'] == 'working', 'Not a working candidate')
            a = json.loads(t['artifact']); a.update(tests=tests, risks=risks)
            self.worktrees.verify(t, t['revision'], a['files'])
            db.execute('INSERT INTO submissions VALUES(?,?,?,?,?,?,?)', (uid('submission-'), task_id, t['version'] + 1, t['revision'], json.dumps(a), actor['id'], time.time()))
            self.store.change(db, t, state='awaiting_review', artifact=json.dumps(a))
            self.store.event(db, 'integration.submitted', actor['id'], task=task_id)
        return self.get_task(actor, task_id)

    def integrate(self, actor, task_id, expected_version):
        with self.store.tx() as db:
            t = self.store.task(db, task_id, expected_version)
            require(t['kind'] == 'integration' and t['state'] == 'accepted', 'Integration needs accepted candidate review')
            self._dependencies(db, t)
            artifact = json.loads(t['artifact'])
            source = self.store.task(db, artifact['source_task'])
            require(source['state'] == 'accepted' and source['revision'] == artifact['source_revision'], 'Source acceptance changed')
            self.worktrees.integrate(t)
            self.store.change(db, t, state='integrated')
            self.store.change(db, source, state='integrated')
            self.store.event(db, 'integration.completed', actor['id'], task=task_id, revision=t['revision'])
        return self.get_task(actor, task_id)

    def set_status(self, actor, task_id, expected_version, state, reason):
        require(state in ('blocked', 'failed', 'cancelled'), 'Only explicit exceptional states')
        require(reason, 'Reason required')
        with self.store.tx() as db:
            t = self.store.task(db, task_id, expected_version)
            require(t['state'] not in ('accepted', 'integrated', 'cancelled'), 'Task already terminal')
            require(not db.execute("SELECT 1 FROM executions WHERE agent=? AND state IN ('queued','reserved','sent','uncertain')", (t['owner'],)).fetchone(), 'Reconcile or interrupt active execution before releasing worker')
            self.store.change(db, t, state=state, failures=t['failures'] + (state == 'failed'))
            self.store.event(db, 'task.' + state, actor['id'], task=task_id, reason=reason)
        return self.get_task(actor, task_id)

    def retry_task(self, actor, task_id, expected_version):
        with self.store.tx() as db:
            t = self.store.task(db, task_id, expected_version)
            require(t['state'] == 'failed', 'Only failed tasks can retry')
            self._dependencies(db, t)
            active = db.execute("SELECT owner FROM tasks WHERE kind IN ('implementation','investigation') AND state IN ('assigned','working','awaiting_review','changes_requested','approved')").fetchall()
            require(len(active) < self.max_workers, 'Worker concurrency limit')
            require(all(r[0] != t['owner'] for r in active), 'Worker already owns an unfinished block')
            self.store.change(db, t, state='assigned', revision=None, artifact=None)
            self.store.event(db, 'task.retry', actor['id'], task=task_id)
        return self.get_task(actor, task_id)

    def read_memory(self, actor, query='', task_id=None):
        with self.store.connect() as db:
            return [dict(r) for r in db.execute('SELECT * FROM memory WHERE body LIKE ? AND (? IS NULL OR task=?) ORDER BY created LIMIT 100', ('%' + query + '%', task_id, task_id))]

    def propose_memory_update(self, actor, body, kind='finding', task_id=None):
        require(kind in ('finding', 'proposal', 'question', 'contract'), 'Unknown memory kind')
        with self.store.tx() as db:
            if task_id:
                self.store.task(db, task_id)
            mid = uid('memory-')
            db.execute('INSERT INTO memory(id,kind,body,author,task,created) VALUES(?,?,?,?,?,?)', (mid, kind, body, actor['id'], task_id, time.time()))
            self.store.event(db, 'memory.proposed', actor['id'], memory=mid)
        return {'id': mid}

    def accept_memory(self, actor, memory_id):
        with self.store.tx() as db:
            require(db.execute('SELECT 1 FROM memory WHERE id=?', (memory_id,)).fetchone(), 'Unknown memory')
            db.execute('UPDATE memory SET accepted=1 WHERE id=?', (memory_id,))
            self.store.event(db, 'memory.accepted', actor['id'], memory=memory_id)
        return {'accepted': memory_id}

    def send_message(self, actor, recipient, body, task_id=None):
        with self.store.tx() as db:
            a = db.execute('SELECT session FROM agents WHERE id=? AND active=1', (recipient,)).fetchone()
            require(a, 'Unknown recipient')
            if task_id:
                self.store.task(db, task_id)
            mid = uid('msg_')
            db.execute('INSERT INTO messages(id,sender,recipient,task,body,session,created) VALUES(?,?,?,?,?,?,?)', (mid, actor['id'], recipient, task_id, body, a['session'], time.time()))
            self.store.event(db, 'message.queued', actor['id'], id=mid, recipient=recipient)
        return {'id': mid}

    def read_messages(self, actor, after=0):
        with self.store.connect() as db:
            return [dict(r) for r in db.execute('SELECT rowid AS sequence,* FROM messages WHERE recipient=? AND rowid>? ORDER BY rowid LIMIT 100', (actor['id'], after))]

    def wait_events(self, actor, after=0, timeout=50):
        return self.store.events(after, timeout)


    def request_agent(self, actor, task_id, agent):
        """Schedule a bounded worker/reviewer turn and event waiter; returns immediately."""
        import threading
        from pathlib import Path
        from .dispatch import Dispatcher
        from .opencode import OpenCode
        t = self.get_task(actor, task_id)
        if agent == 'reviewer':
            with self.store.connect() as db:
                available = db.execute("""SELECT id FROM agents WHERE role='reviewer' AND active=1
                    AND id NOT IN (SELECT agent FROM executions
                    WHERE state IN ('queued','reserved','sent','uncertain'))
                    ORDER BY id LIMIT 1""").fetchone()
            require(available, 'All reviewers are busy')
            agent = available['id']
        with self.store.connect() as db:
            a = db.execute('SELECT role FROM agents WHERE id=? AND active=1', (agent,)).fetchone()
        require(a and a['role'] in ('worker', 'reviewer'), 'Only worker/reviewer dispatch')
        if a['role'] == 'worker':
            require(t['owner'] == agent and t['state'] in ('assigned', 'changes_requested', 'working'), 'Worker not assigned this block')
            directory = t['worktree']
        else:
            require(t['state'] == 'awaiting_review', 'Task is not reviewable')
            directory = str(self.store.path.parent / agent)
            Path(directory).mkdir(exist_ok=True)
        roles = Path(__file__).resolve().parent.parent / 'agents'
        prompt = (roles / (a['role'] + '.md')).read_text()
        if a['role'] == 'reviewer':
            prompt += (f"\nTarget repository: {self.worktrees.repo}. Use a disposable checkout for tests.\nReview {task_id}, revision {t['revision']}, expected_version {t['version']}. "
                       "Use read_submission from cursor 0, then use the returned submission_version "
                       "and next_cursor until next_cursor is null. Use review_evidence for code patches.")
        else:
            prompt += '\nTask ID: ' + task_id + '\nRead get_task, read_memory and read_messages now. Scope is exactly this task. Use your workbench_' + agent + ' tools. Submit through the coordinator; prose success does not complete work.'
        dispatcher = Dispatcher(self, getattr(self, 'adapter', None) or OpenCode())
        execution = dispatcher.reserve(agent, directory, prompt, editing=a['role'] == 'worker', queue=True, task_id=task_id, parent=actor['id'] if actor['role'] == 'planner' else None)
        self._run_execution(dispatcher, execution)
        return {'execution': execution, 'instruction': 'Wait for durable execution/task events; idle does not mean approval.'}

    def _run_execution(self, dispatcher, execution):
        import threading
        import subprocess
        from .opencode import RequestTimeout
        with self.store.condition:
            if execution in self._running:
                return
            self._running.add(execution)
        def run():
            try:
                # Serialize queue admission with other service scheduling threads.
                # Hold the condition through admission to avoid a missed wakeup.
                with self.store.condition:
                    while True:
                        with self.store.connect() as db:
                            row = db.execute('SELECT * FROM executions WHERE id=?', (execution,)).fetchone()
                            active = db.execute("SELECT count(*) FROM executions WHERE state IN ('reserved','sent','uncertain')").fetchone()[0]
                            first = db.execute("SELECT id FROM executions WHERE state='queued' ORDER BY created,id LIMIT 1").fetchone()
                        if row['state'] != 'queued' or (active < self.max_requests and first and first[0] == execution):
                            break
                        self.store.condition.wait()
                    if row['state'] in ('queued', 'reserved'):
                        dispatcher.send(execution)
                while True:
                    with self.store.connect() as db:
                        state = db.execute('SELECT state FROM executions WHERE id=?', (execution,)).fetchone()[0]
                    if state != 'sent':
                        return
                    try:
                        dispatcher.wait(execution, timeout=50)
                        break
                    except (RequestTimeout, subprocess.TimeoutExpired):
                        # Reattach the blocking native idle wait after its HTTP
                        # timeout. This neither resends input nor releases capacity.
                        continue
                payload = json.loads(row['payload'])
                tid, parent = payload.get('task_id'), payload.get('parent')
                if tid:
                    with self.store.tx() as db:
                        task = self.store.task(db, tid)
                        incomplete = (payload['role'] == 'worker' and task['state'] in ('assigned','working','changes_requested')) or (payload['role'] == 'reviewer' and task['state'] == 'awaiting_review')
                        if incomplete:
                            failures = task['failures'] + 1
                            state = 'failed' if payload['role'] == 'worker' else task['state']
                            self.store.change(db, task, failures=failures, state=state)
                            self.store.event(db, 'execution.incomplete', row['agent'], task=tid, execution=execution, state=state)
                if parent:
                    with self.store.tx() as db:
                        db.execute('INSERT OR IGNORE INTO handoffs VALUES(?,?,?,0)', (execution, parent, tid))
                    self._wake_planner(dispatcher, parent, tid, execution)
            except Exception:
                with self.store.tx() as db:
                    self.store.event(db, 'execution.needs_reconciliation', 'coordinator', execution=execution)
            finally:
                with self.store.condition:
                    self._running.discard(execution)
                    self.store.condition.notify_all()
        threading.Thread(target=run, daemon=True).start()

    def _wake_planner(self, dispatcher, planner, task_id, execution):
        # A planner may still be ending the turn that queued this child. Wait
        # for its idle event before admitting a new request on the same session.
        with self.store.condition:
            while True:
                with self.store.connect() as db:
                    active = db.execute("SELECT 1 FROM executions WHERE agent=? AND state IN ('queued','reserved','sent','uncertain')", (planner,)).fetchone()
                if not active:
                    break
                self.store.condition.wait()
            text = 'Coordinator event: execution ' + execution + ' became idle for task ' + str(task_id) + '. Read get_task, read_memory, read_messages and durable events before deciding the next action. Idle is not acceptance. Review submitted work, handle incomplete work with bounded recovery, or escalate. Queue bounded child work and end your turn to release the inference slot.'
            with self.store.connect() as db:
                task = self.store.task(db, task_id)
            if task['state'] == 'approved':
                text = (f"Reviewer approved task {task_id}, revision {task['revision']}. "
                        f"Call accept_task with task_id={task_id} and expected_version={task['version']}. "
                        "After acceptance, advance the next ready block. For an approved plan, "
                        "create or reuse its first implementation task, assign it and request a worker. "
                        "For an integration candidate, integrate the accepted revision.")
            elif task['state'] == 'changes_requested':
                text = (f"Changes requested on {task_id}, revision {task['revision']}. "
                        "Read the latest reviews entry for this task. Address each blocking finding "
                        "on the same task ID, then request review of the revised submission. "
                        "For worker-owned changes, request the assigned worker.")
            eid = dispatcher.reserve(planner, self.worktrees.repo, text, queue=True, handoff=execution)
        if eid:
            self._run_execution(dispatcher, eid)

    def recover_executions(self):
        """Reattach admitted requests and retry durable planner handoffs."""
        import threading
        from .dispatch import Dispatcher
        dispatcher = Dispatcher(self, self.adapter)

        def recover():
            # Reconstruct handoffs lost between the idle commit and notification.
            with self.store.tx() as db:
                idle = db.execute("SELECT * FROM executions WHERE state='idle'").fetchall()
                for row in idle:
                    payload = json.loads(row['payload'])
                    if payload.get('parent') and payload.get('task_id'):
                        later = db.execute("SELECT 1 FROM executions WHERE agent=? AND created>? LIMIT 1",
                                           (payload['parent'], row['created'])).fetchone()
                        if not later:
                            db.execute('INSERT OR IGNORE INTO handoffs VALUES(?,?,?,0)',
                                       (row['id'], payload['parent'], payload['task_id']))
            while True:
                try:
                    with self.store.connect() as db:
                        active = db.execute("SELECT id FROM executions WHERE state IN ('queued','reserved','sent','uncertain')").fetchall()
                    for row in active:
                        state = dispatcher.reconcile(row['id'])
                        if state != 'uncertain':
                            self._run_execution(dispatcher, row['id'])
                    with self.store.tx() as db:
                        busy = db.execute("SELECT 1 FROM executions WHERE state IN ('queued','reserved','sent','uncertain') LIMIT 1").fetchone()
                        if not busy:
                            plan = db.execute("SELECT value FROM meta WHERE key='current_plan'").fetchone()
                            current = json.loads(plan['value']) if plan else None
                            task = db.execute("""SELECT id,version FROM tasks WHERE
                                state NOT IN ('accepted','integrated','cancelled')
                                AND (kind!='plan' OR id=?) ORDER BY rowid DESC LIMIT 1""", (current,)).fetchone()
                            planner = db.execute("SELECT id FROM agents WHERE role='planner' AND active=1 ORDER BY id LIMIT 1").fetchone()
                            if task and planner:
                                key = 'recovery:' + task['id'] + ':' + str(task['version'])
                                db.execute('INSERT OR IGNORE INTO handoffs VALUES(?,?,?,0)',
                                           (key, planner['id'], task['id']))
                        pending = db.execute('SELECT * FROM handoffs WHERE delivered=0').fetchall()
                    for row in pending:
                        self._wake_planner(dispatcher, row['planner'], row['task'], row['execution'])
                except Exception:
                    # Preserve leases and pending handoffs for the next pass.
                    pass
                time.sleep(5)
        threading.Thread(target=recover, daemon=True).start()

    def launch_agent(self, actor, agent, directory, text, editing=False):
        from .dispatch import Dispatcher
        from .opencode import OpenCode
        require(not editing, 'Use assigned task request_agent for editing workers')
        with self.store.connect() as db:
            a = db.execute('SELECT role FROM agents WHERE id=?', (agent,)).fetchone()
        require(a and a['role'] == 'planner', 'Bootstrap launches only planner; workers/reviewers require task gates')
        dispatcher = Dispatcher(self, getattr(self, 'adapter', None) or OpenCode())
        execution = dispatcher.reserve(agent, directory, text, queue=True)
        self._run_execution(dispatcher, execution)
        return {'execution': execution}

    def resume_execution(self, actor, execution):
        from .dispatch import Dispatcher
        from .opencode import OpenCode
        dispatcher = Dispatcher(self, getattr(self, 'adapter', None) or OpenCode())
        state = dispatcher.reconcile(execution)
        require(state != 'uncertain', 'Delivery remains uncertain; inspect native session before retry')
        self._run_execution(dispatcher, execution)
        return {'execution': execution}

    def interrupt_execution(self, actor, execution, reason):
        from .opencode import APIError, OpenCode
        require(reason, 'Interruption reason required')
        adapter = getattr(self, 'adapter', None) or OpenCode()
        # Admission holds the same condition until its network send returns.
        # A queued cancellation therefore cannot race with session creation.
        with self.store.condition:
            with self.store.tx() as db:
                row = db.execute('SELECT * FROM executions WHERE id=?', (execution,)).fetchone()
                require(row and row['state'] in ('queued', 'reserved', 'sent', 'uncertain'), 'Execution is not active')
                if row['state'] in ('queued', 'reserved'):
                    db.execute("UPDATE executions SET state='interrupted' WHERE id=?", (execution,))
                    self.store.event(db, 'execution.interrupted', actor['id'], execution=execution, reason=reason)
                    return {'execution': execution, 'state': 'interrupted'}
        try:
            adapter.api('DELETE', '/api/session/' + row['session'] + '/inbox/' + execution)
            adapter.api('POST', '/api/session/' + row['session'] + '/interrupt')
            adapter.wait(row['session'], timeout=50)
        except APIError as e:
            require(e.status == 404 and row['state'] == 'sent', 'Native interruption not confirmed; lease retained')
        with self.store.tx() as db:
            db.execute("UPDATE executions SET state='interrupted' WHERE id=?", (execution,))
            self.store.event(db, 'execution.interrupted', actor['id'], execution=execution, reason=reason)
        return {'execution': execution, 'state': 'interrupted'}

    def wait_execution(self, actor, execution, timeout=50):
        deadline = time.monotonic() + min(max(timeout, 0), 55)
        with self.store.condition:
            while True:
                with self.store.connect() as db:
                    row = db.execute('SELECT id,agent,session,state FROM executions WHERE id=?', (execution,)).fetchone()
                require(row, 'Unknown execution')
                if row['state'] not in ('queued', 'reserved', 'sent') or time.monotonic() >= deadline:
                    return dict(row)
                self.store.condition.wait(max(0, deadline - time.monotonic()))

    def reconcile_execution(self, actor, execution):
        from .dispatch import Dispatcher
        state = Dispatcher(self, self.adapter).reconcile(execution)
        with self.store.tx() as db:
            self.store.event(db, 'execution.reconciled', actor['id'], execution=execution, state=state)
        return {'execution': execution, 'state': state}

    def deliver_message(self, actor, message_id, reconcile=False):
        from .dispatch import Dispatcher
        dispatcher = Dispatcher(self, self.adapter)
        state = dispatcher.reconcile_message(message_id) if reconcile else dispatcher.deliver_message(message_id)
        return {'message': message_id, 'state': state}

    def route_messages(self, actor):
        from .dispatch import Dispatcher
        from .opencode import OpenCode
        dispatcher = Dispatcher(self, getattr(self, 'adapter', None) or OpenCode())
        with self.store.connect() as db:
            ids = [r[0] for r in db.execute("SELECT id FROM messages WHERE status='pending'")]
        results = {}
        for mid in ids:
            try:
                results[mid] = dispatcher.deliver_message(mid)
            except Exception:
                results[mid] = 'pending_or_uncertain; inspect status'
        return results


# Explicit method allowlist. MCP schemas are generated from Python signatures.
TOOLS = {}
for names, roles in [
    (('get_task', 'read_memory', 'read_messages', 'send_message', 'propose_memory_update', 'wait_events', 'review_evidence', 'read_submission'), ('planner', 'worker', 'reviewer', 'operator')),
    (('create_task', 'ready_task', 'assign_task', 'accept_task', 'prepare_integration', 'submit_integration', 'integrate', 'accept_memory', 'set_status', 'retry_task', 'request_agent', 'route_messages'), ('planner', 'operator')),
    (('start_task',), ('worker',)),
    (('submit_work',), ('planner', 'worker')),
    (('submit_review',), ('reviewer',)),
    (('launch_agent', 'resume_execution', 'interrupt_execution', 'wait_execution', 'reconcile_execution', 'deliver_message'), ('operator',))]:
    for name in names:
        TOOLS[name] = {'roles': roles}
