"""Read-only operator and product projections shared by dashboard and health."""
import json
from .telemetry import project


def control_snapshot(db):
    return {'operator_requests':[dict(r) for r in db.execute("SELECT * FROM operator_requests WHERE state!='resolved' ORDER BY created DESC")],
            'milestones':[dict(r)|{'tasks':[t[0] for t in db.execute('SELECT task FROM milestone_tasks WHERE milestone=?',(r['id'],))]} for r in db.execute('SELECT * FROM milestones ORDER BY created')],
            'dispositions':{r['task']:dict(r) for r in db.execute('SELECT * FROM task_dispositions')},
            'host_jobs':[dict(r) for r in db.execute('SELECT id,template,host,state,result,created,updated FROM host_jobs ORDER BY created DESC LIMIT 30')],
            'native_hosts':[dict(r) for r in db.execute('SELECT host,max(heartbeat) AS heartbeat FROM native_templates GROUP BY host')],
            'workflow_paused':bool((lambda r:r and json.loads(r[0]))(db.execute("SELECT value FROM meta WHERE key='workflow_paused'").fetchone()))}
