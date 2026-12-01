"""Reconstruct bounded planner inputs from live authoritative state and exact scope."""
import json
import hashlib
from pathlib import Path
from .store import require


def input_package(engine, agent, scope_override=None):
    with engine.store.connect() as db:
        scope = db.execute('SELECT value FROM meta WHERE key=?', ('planner_scope:'+agent,)).fetchone()
        require(scope or scope_override is not None, 'Planner scope is missing; operator must dispatch an explicit scope')
        plan = db.execute("SELECT value FROM meta WHERE key='current_plan'").fetchone()
        plan_id = json.loads(plan[0]) if plan else None
        plan_row = db.execute('SELECT id,state,version,revision FROM tasks WHERE id=?',(plan_id,)).fetchone()
        tasks = [dict(r) for r in db.execute("SELECT t.id,t.kind,t.state,t.version,t.revision,coalesce(d.disposition,'active') AS disposition FROM tasks t LEFT JOIN task_dispositions d ON d.task=t.id WHERE t.state NOT IN ('accepted','integrated','cancelled') ORDER BY t.rowid DESC LIMIT 20")]
        brief = db.execute('SELECT * FROM planner_briefs WHERE agent=?',(agent,)).fetchone()
        checked = None
        if brief:
            bindings = json.loads(brief['bindings'])
            scope_text=scope_override if scope_override is not None else json.loads(scope[0])
            latest_note=db.execute('SELECT id FROM operator_notes WHERE agent=? AND scope_hash=? ORDER BY created DESC LIMIT 1',(agent,hashlib.sha256(scope_text.encode()).hexdigest())).fetchone()
            if bindings.get('operator_note')==(latest_note[0] if latest_note else None) and bindings.get('scope_hash')==hashlib.sha256(scope_text.encode()).hexdigest() and all((lambda r: r and list(r)==binding)(db.execute('SELECT version,revision FROM tasks WHERE id=?',(task,)).fetchone()) for task,binding in bindings.get('tasks',{}).items()):
                checked = json.loads(brief['body'])
        scope_text=scope_override if scope_override is not None else json.loads(scope[0])
        scope_hash=hashlib.sha256(scope_text.encode()).hexdigest()
        notes=[dict(r) for r in db.execute('SELECT id,body,created FROM operator_notes WHERE agent=? AND scope_hash=? ORDER BY created DESC LIMIT 51',(agent,scope_hash))]
        package = {'latest_operator_instruction':notes[0] if notes else None,'operator_note_ids':[r['id'] for r in notes], 'operator_scope':scope_override if scope_override is not None else json.loads(scope[0]),'current_plan':dict(plan_row) if plan_row else None,'recent_unfinished_tasks':tasks,
                   'accepted_decision_ids':[r[0] for r in db.execute('SELECT id FROM memory WHERE accepted=1 ORDER BY rowid DESC LIMIT 20')],
                   'milestones':[dict(r) for r in db.execute('SELECT id,state,version FROM milestones')],
                   'operator_requests':[dict(r) for r in db.execute("SELECT id,title,state FROM operator_requests ORDER BY created DESC LIMIT 10")],
                   'host_jobs':[dict(r) for r in db.execute('SELECT id,template,state FROM host_jobs ORDER BY created DESC LIMIT 10')],
                   'checked_brief':checked,
                   'paged_reads':[dict(r) for r in db.execute('SELECT kind,reference,version,cursor FROM planner_reads WHERE agent=? ORDER BY created DESC LIMIT 20',(agent,))],
                   'recent_paged_results':[r[0] for r in db.execute('SELECT id FROM tool_results WHERE author=? ORDER BY created DESC LIMIT 5',(agent,))]}
    role = (Path(__file__).resolve().parents[1]/'agents/planner.md').read_text()
    text = role+'\n\nReconstructed planner input. Live state and exact operator scope are authoritative. Read scoped operator notes before acting; the latest instruction is included exactly. Resume paged reads from their last requested cursor (re-read that page, then advance); do not restart long evidence from page zero after rollover. Read operator request details (including resolved decisions), paged evidence and current versions before mutation. The brief is a navigation aid, never approval.\n'+json.dumps(package,ensure_ascii=False)
    require(len(text.encode()) <= max(4096,engine.planner_context_budget-4096), 'Planner input exceeds its budget; shorten operator scope or record a smaller brief')
    return text


class Context:
    def read_operator_context(self,actor,cursor=0,note_id=None,agent=None):
        require(isinstance(cursor,int) and cursor>=0,'Invalid cursor')
        agent=agent or actor['id']
        require(actor['role']=='operator' or agent==actor['id'],'Operator context belongs to another planner')
        with self.store.connect() as db:
            if note_id:
                row=db.execute('SELECT id,body,scope_hash,created FROM operator_notes WHERE agent=? AND id=?',(agent,note_id)).fetchone()
                require(row,'Unknown operator note');return dict(row)
            rows=db.execute('SELECT id,scope_hash,created FROM operator_notes WHERE agent=? ORDER BY created LIMIT 21 OFFSET ?',(agent,cursor)).fetchall()
            return {'notes':[dict(r) for r in rows[:20]],'next_cursor':cursor+20 if len(rows)>20 else None}

    def _remember_read(self,actor,method,args,result):
        if actor['role']!='planner' or method not in ('read_submission','read_tool_result'):return
        reference=args.get('task_id') if method=='read_submission' else args.get('result_id')
        version=result.get('submission_version',args.get('submission_version',-1))
        with self.store.tx() as db:
            db.execute('INSERT INTO planner_reads VALUES(?,?,?,?,?,?) ON CONFLICT(agent,kind,reference,version) DO UPDATE SET cursor=excluded.cursor,created=excluded.created',
                       (actor['id'],method,reference,version,args.get('cursor',0),__import__('time').time()))

    def _bounded_result(self,actor,result):
        text=json.dumps(result,ensure_ascii=False)
        if len(text.encode())<=12000:return result
        from .store import uid
        import time
        rid=uid('result_')
        with self.store.tx() as db:
            db.execute('INSERT INTO tool_results VALUES(?,?,?,?)',(rid,actor['id'],text,time.time()))
        summary={key:result[key] for key in ('id','state','version','revision','owner','execution') if isinstance(result,dict) and key in result}
        return {'paged_result':rid,'sha256':hashlib.sha256(text.encode()).hexdigest(),'total_chars':len(text),'next_cursor':0,'summary':summary,'instruction':'Response exceeds planner context allowance. Read exact immutable content with read_tool_result pages; reload live task versions before mutation.'}

    def read_tool_result(self,actor,result_id,cursor=0,limit=2000):
        require(isinstance(cursor,int) and cursor>=0 and isinstance(limit,int) and 1<=limit<=4000,'Invalid result page')
        with self.store.connect() as db:row=db.execute('SELECT * FROM tool_results WHERE id=?',(result_id,)).fetchone()
        require(row and (row['author']==actor['id'] or actor['role']=='operator'),'Unknown or unauthorized tool result')
        body=row['body'];require(cursor<=len(body),'Cursor exceeds result')
        end=min(len(body),cursor+limit)
        return {'text':body[cursor:end],'next_cursor':end if end<len(body) else None,'total_chars':len(body),'sha256':hashlib.sha256(body.encode()).hexdigest()}

    def set_planner_scope(self,actor,agent,text):
        require(isinstance(text,str) and 0<len(text.encode())<=16000,'Scope must be between 1 and 16000 bytes')
        with self.store.tx() as db:
            row=db.execute("SELECT role FROM agents WHERE id=? AND active=1",(agent,)).fetchone()
            require(row and row[0]=='planner','Unknown planner')
            db.execute('INSERT INTO meta VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',('planner_scope:'+agent,json.dumps(text)))
            self.store.event(db,'context.scope_set',actor['id'],agent=agent)
        return {'agent':agent,'saved':True}

    def save_context_brief(self, actor, brief, task_ids):
        require(isinstance(brief,dict) and len(json.dumps(brief).encode())<=4000,'Brief must be an object under 4000 bytes')
        require(isinstance(task_ids,list) and task_ids,'Bind the brief to task versions')
        with self.store.tx() as db:
            bindings={}
            plan=db.execute("SELECT value FROM meta WHERE key='current_plan'").fetchone()
            linked=set(task_ids)|({json.loads(plan[0])} if plan else set())
            for task in linked:
                row=self.store.task(db,task);bindings[task]=[row['version'],row['revision']]
            scope=db.execute('SELECT value FROM meta WHERE key=?',('planner_scope:'+actor['id'],)).fetchone()
            scope_text=json.loads(scope[0]) if scope else ''
            scope_hash=hashlib.sha256(scope_text.encode()).hexdigest()
            latest_note=db.execute('SELECT id FROM operator_notes WHERE agent=? AND scope_hash=? ORDER BY created DESC LIMIT 1',(actor['id'],scope_hash)).fetchone()
            checked={'tasks':bindings,'scope_hash':scope_hash,'operator_note':latest_note[0] if latest_note else None}
            db.execute('INSERT INTO planner_briefs VALUES(?,?,?,?) ON CONFLICT(agent) DO UPDATE SET body=excluded.body,bindings=excluded.bindings,created=excluded.created',
                       (actor['id'],json.dumps(brief),json.dumps(checked),__import__('time').time()))
            self.store.event(db,'context.brief_saved',actor['id'],tasks=task_ids)
        return {'saved':True,'bindings':bindings}

    def _schedule_rollover(self, row):
        try:
            input_package(self,row['agent'])
        except Exception:
            with self.store.connect() as db:
                exists=db.execute("SELECT 1 FROM operator_requests WHERE title=? AND state!='resolved'",('Planner context needs operator scope',)).fetchone()
            if not exists:
                self.request_operator({'id':'coordinator','role':'operator'},'Planner context needs operator scope','Set a bounded explicit planner scope before another turn; current context reached its budget.')
            self._request_turn_close({'id':row['agent'],'role':'planner'},row)
            return
        with self.store.tx() as db:
            db.execute('INSERT OR IGNORE INTO handoffs VALUES(?,?,NULL,0)',('context:'+row['id'],row['agent']))
            self.store.event(db,'context.rollover_requested',row['agent'],execution=row['id'])
        self._request_turn_close({'id':row['agent'],'role':'planner'},row)

    def _context_before_tool(self,actor):
        if actor['role']!='planner':return
        with self.store.connect() as db:
            row=db.execute("SELECT * FROM executions WHERE agent=? AND state='sent'",(actor['id'],)).fetchone()
            used=db.execute('SELECT input_tokens FROM native_steps WHERE execution=? ORDER BY created DESC LIMIT 1',(row['id'],)).fetchone() if row else None
        if used and used[0]>=self.planner_context_budget:
            self._schedule_rollover(row)
            require(False,'Planner context budget reached; end this turn. The coordinator will reconstruct it.')
