"""Project-scoped native job requests. Host policy controls executable code."""
import json
import re
import time
from .store import require, uid


def check_parameters(spec, parameters):
    require(isinstance(parameters,dict) and set(parameters)<=set(spec),'Unknown native job parameter')
    for key, rule in spec.items():
        require(key in parameters or 'default' in rule,'Missing native job parameter '+key)
        value=parameters.get(key,rule.get('default'))
        if rule.get('type')=='integer':
            require(isinstance(value,int) and not isinstance(value,bool) and rule['min']<=value<=rule['max'],'Native parameter out of bounds: '+key)
        else:
            require('enum' in rule and value in rule['enum'],'Invalid native parameter: '+key)
    return {key:parameters.get(key,rule.get('default')) for key,rule in spec.items()}


class HostJobs:
    def register_native_templates(self,actor,templates):
        require(isinstance(templates,dict) and len(templates)<=10,'Invalid templates')
        with self.store.tx() as db:
            for name,template in templates.items():
                require(re.fullmatch(r'[A-Za-z0-9_-]{1,80}',name),'Invalid template name')
                require(re.fullmatch(r'[0-9a-f]{64}',template.get('policy_hash','')),'Policy hash required')
                spec=template['parameters']
                require(isinstance(spec,dict) and len(spec)<=10,'Invalid parameter specification')
                check_parameters(spec,{})
                db.execute('INSERT INTO native_templates VALUES(?,?,?,?,?) ON CONFLICT(host,template) DO UPDATE SET policy_hash=excluded.policy_hash,spec=excluded.spec,heartbeat=excluded.heartbeat',
                           (actor['id'],name,template['policy_hash'],json.dumps(spec),time.time()))
        return {'registered':list(templates)}

    def request_host_job(self,actor,template,parameters,request_id,task_id=None):
        require(bool(re.fullmatch(r'[A-Za-z0-9_-]{1,80}',request_id)),'Stable request ID required')
        with self.store.tx() as db:
            if task_id:self.store.task(db,task_id)
            choices=db.execute('SELECT * FROM native_templates WHERE template=?',(template,)).fetchall()
            require(len(choices)==1,'Template is absent or ambiguous; configure one native host')
            policy=choices[0]
            params=check_parameters(json.loads(policy['spec']),parameters)
            old=db.execute('SELECT * FROM host_jobs WHERE request_key=?',(request_id,)).fetchone()
            if old:
                require(old['template']==template and json.loads(old['parameters'])==params and old['task']==task_id,'Request ID belongs to another job')
                return {'id':old['id'],'state':old['state'],'reused':True}
            jid=uid('host_')
            db.execute('INSERT INTO host_jobs VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                       (jid,request_id,template,policy['host'],policy['policy_hash'],json.dumps(params),task_id,'queued',None,'{}',time.time(),time.time(),actor['id'] if actor['role']=='planner' else None))
            self.store.event(db,'host_job.queued',actor['id'],job=jid,task=task_id)
        return {'id':jid,'state':'queued'}

    def claim_host_job(self,actor):
        with self.store.tx() as db:
            db.execute('UPDATE native_templates SET heartbeat=? WHERE host=?',(time.time(),actor['id']))
            if self.workflow_paused(db):return None
            # An unresolved claim is never replayed onto a second native runner.
            existing=db.execute("SELECT * FROM host_jobs WHERE host=? AND state IN ('claimed','running','uncertain') ORDER BY created LIMIT 1",(actor['id'],)).fetchone()
            if existing:
                if existing['state']=='uncertain':return None
                return {'id':existing['id'],'template':existing['template'],'policy_hash':existing['policy_hash'],'parameters':json.loads(existing['parameters']),'lease':existing['lease']}
            row=db.execute("SELECT * FROM host_jobs WHERE host=? AND state='queued' ORDER BY created LIMIT 1",(actor['id'],)).fetchone()
            if not row:return None
            lease=uid('lease_')
            db.execute("UPDATE host_jobs SET state='claimed',lease=?,updated=? WHERE id=?",(lease,time.time(),row['id']))
            self.store.event(db,'host_job.claimed',actor['id'],job=row['id'])
            return {'id':row['id'],'template':row['template'],'policy_hash':row['policy_hash'],'parameters':json.loads(row['parameters']),'lease':lease}

    def report_host_job(self,actor,job_id,lease,state,result):
        require(state in ('running','succeeded','failed','cancelled','uncertain'),'Invalid native job state')
        require(isinstance(result,dict) and len(json.dumps(result).encode())<=20000,'Native result too large')
        with self.store.tx() as db:
            row=db.execute('SELECT * FROM host_jobs WHERE id=?',(job_id,)).fetchone()
            require(row and row['host']==actor['id'] and row['lease']==lease,'Native claim does not belong to this host')
            if row['state'] in ('succeeded','failed','cancelled','uncertain'):
                require(row['state']==state and json.loads(row['result'])==result,'Native job is terminal; operator reconciliation required')
                return {'id':job_id,'state':state,'reused':True}
            require(row['state'] in ('claimed','running'),'Native job was not claimed')
            db.execute('UPDATE host_jobs SET state=?,result=?,updated=? WHERE id=?',(state,json.dumps(result),time.time(),job_id))
            db.execute('UPDATE native_templates SET heartbeat=? WHERE host=?',(time.time(),actor['id']))
            if state in ('failed','uncertain'):
                rid='native:'+job_id
                db.execute('INSERT OR IGNORE INTO operator_requests VALUES(?,?,?,?,?,?,?,?,?,?)',(rid,None,row['task'],'Native job '+state+': '+row['template'],'Inspect the native host runner and artifacts, then explicitly reconcile this job or submit a new request. The bridge will not rerun an uncertain job.','pending',0,'',actor['id'],time.time()))
            if state!='running':
                self.store.event(db,'host_job.'+state,actor['id'],job=job_id,task=row['task'])
                if row['parent']:db.execute('INSERT OR IGNORE INTO handoffs VALUES(?,?,?,0)',('host:'+job_id,row['parent'],row['task']))
        return {'id':job_id,'state':state}

    def host_jobs(self,actor):
        with self.store.connect() as db:
            return [dict(r) for r in db.execute('SELECT id,request_key,template,host,parameters,task,state,result,created,updated FROM host_jobs ORDER BY created DESC LIMIT 50')]

    def reconcile_host_job(self,actor,job_id,state,evidence):
        require(state in ('failed','cancelled','succeeded') and evidence,'Explicit outcome and evidence required')
        with self.store.tx() as db:
            row=db.execute('SELECT state FROM host_jobs WHERE id=?',(job_id,)).fetchone()
            require(row and row[0] in ('claimed','running','uncertain'),'Job does not need reconciliation')
            db.execute('UPDATE host_jobs SET state=?,result=?,updated=? WHERE id=?',(state,json.dumps({'operator_evidence':evidence}),time.time(),job_id))
            self.store.event(db,'host_job.reconciled',actor['id'],job=job_id,state=state)
        return {'id':job_id,'state':state}
