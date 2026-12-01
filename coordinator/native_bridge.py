"""Pull-only native bridge. Uses the project's durable host_runner, never a VM shell."""
import hashlib
import json
import os
import subprocess
import time
from pathlib import Path
from .host_jobs import check_parameters
from .store import require


def atomic_json(path, value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    temporary=path.with_suffix('.tmp')
    fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
    with os.fdopen(fd,'w') as stream:
        json.dump(value,stream);stream.flush();os.fsync(stream.fileno())
    os.replace(temporary,path)


def source_digest(root):
    root=Path(root).resolve();digest=hashlib.sha256()
    for directory,dirs,files in os.walk(root):
        dirs[:]=sorted(d for d in dirs if d not in {'.git','build','.venv','.venv-m4','__pycache__','artifacts','.pytest_cache'})
        require(not any((Path(directory)/d).is_symlink() for d in dirs),'Native source directories may not be symlinks')
        for name in sorted(files):
            path=Path(directory)/name
            if name=='.git' or name=='.DS_Store':continue
            require(not path.is_symlink(),'Native source files may not be symlinks')
            digest.update(str(path.relative_to(root)).encode()+b'\0'+path.read_bytes()+b'\0')
    return digest.hexdigest()


def policy_hash(policy):
    return hashlib.sha256(json.dumps(policy,sort_keys=True,separators=(',',':')).encode()).hexdigest()


class NativeBridge:
    def __init__(self,policy,rpc):
        self.policy=policy;self.rpc=rpc
        self.root=Path(policy['state_dir']).expanduser().resolve();self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.journal=self.root/'active.json'
        self.fingerprint=policy_hash(policy)

    def register(self):
        self.rpc('register_native_templates',{'templates':{name:{'policy_hash':self.fingerprint,'parameters':template['parameters']} for name,template in self.policy['templates'].items()}})

    def _runner(self,*args,check=True):
        env={key:value for key,value in os.environ.items() if key not in ('PYTHONPATH','HOLDEMAI_BRIDGE_LIB')}
        env['PYTHONPATH']=str(Path(self.policy['project_root'])/'python')+':'+self.policy['project_root'];env['PYTHONDONTWRITEBYTECODE']='1'
        result=subprocess.run([self.policy['python'],'-m','host_runner','--config',self.policy['runner_config'],*args,'--json'],cwd=self.policy['project_root'],env=env,capture_output=True,text=True,timeout=20)
        if check:require(result.returncode==0,'Native runner operation failed; inspect private runner logs')
        try:return json.loads(result.stdout)
        except ValueError:return None

    def attention(self):
        if not self.journal.exists():return
        record=json.loads(self.journal.read_text());job=record['job']
        record['terminal']={'state':'uncertain','result':{'attention':'Native policy or runner verification failed; inspect native bridge service.'}}
        atomic_json(self.journal,record)
        self.rpc('report_host_job',dict(job_id=job['id'],lease=job['lease'],**record['terminal']))

    def step(self):
        # Only this host process owns the journal lock (held by the CLI daemon).
        if self.journal.exists():
            record=json.loads(self.journal.read_text());job=record['job']
        else:
            if sum(p.stat().st_mtime>time.time()-3600 for p in self.root.glob('host_*.result.json'))>=self.policy.get('max_jobs_per_hour',6):
                self.register();return False
            job=self.rpc('claim_host_job',{})
            if not job:return False
            record={'job':job,'phase':'claimed','started':time.time()};atomic_json(self.journal,record)
        require(__import__('re').fullmatch(r'host_[0-9a-f]{32}',job['id']),'Invalid native job ID')
        if 'terminal' in record:
            self.rpc('report_host_job',dict(job_id=job['id'],lease=job['lease'],**record['terminal']))
            atomic_json(self.root/(job['id']+'.result.json'),record['terminal']['result']);self.journal.unlink();return True
        require(job['template'] in self.policy['templates'] and job['policy_hash']==self.fingerprint,'Native policy changed; reconcile this claim')
        template=self.policy['templates'][job['template']]
        params=check_parameters(template['parameters'],job['parameters'])
        # A queued request cannot execute code changed since operator registration.
        require(source_digest(self.policy['project_root'])==self.policy['source_digest'],'Native source changed; reconcile claim and reconfigure policy')
        require(hashlib.sha256(Path(self.policy['runner_config']).read_bytes()).hexdigest()==self.policy['runner_config_sha256'],'Native runner configuration changed; reconfigure policy')
        if record['phase']=='claimed':
            existing=self._runner('status','--job-id',job['id'],check=False)
            if not existing or 'state' not in existing:
                document=json.loads(json.dumps(template['job']))
                document['job_id']=job['id'];document['output_dir']='jobs/'+job['id']
                document['config'].update(params)
                path=self.root/(job['id']+'.json');atomic_json(path,document)
                self._runner('submit',str(path))
            record['phase']='submitted';atomic_json(self.journal,record)
        status=self._runner('status','--job-id',job['id'])
        if status['state']=='queued' and record['phase']=='submitted':
            record['phase']='launching';atomic_json(self.journal,record)
            # host_runner performs its own queued->running CAS and trainer lock.
            log=os.open(self.root/(job['id']+'.runner.log'),os.O_WRONLY|os.O_CREAT|os.O_APPEND,0o600)
            with os.fdopen(log,'ab') as stream:
                env={**os.environ,'PYTHONPATH':str(Path(self.policy['project_root'])/'python')+':'+self.policy['project_root'],'PYTHONDONTWRITEBYTECODE':'1'}
                env.pop('PYTORCH_ENABLE_MPS_FALLBACK',None)
                subprocess.Popen([self.policy['python'],'-m','host_runner','--config',self.policy['runner_config'],'run','--job-id',job['id'],'--json'],cwd=self.policy['project_root'],env=env,stdin=subprocess.DEVNULL,stdout=stream,stderr=stream,start_new_session=True)
            record['phase']='running';atomic_json(self.journal,record)
        if time.time()-record['started']>template['timeout_seconds'] and status['state'] in ('queued','running'):
            self._runner('cancel','--job-id',job['id'])
            status=self._runner('status','--job-id',job['id'])
        state=status['state']
        terminal=state in ('succeeded','failed','cancelled','uncertain')
        progress=status.get('progress') if isinstance(status.get('progress'),dict) else status
        report={key:progress.get(key) for key in ('episodes','hands','learning_steps','throughput','memory','losses','elapsed','checkpoint_age')}
        report.update(checkpoints=[],outputs=[])
        if status.get('output_real'):
            output=Path(status['output_real']).resolve()
            for field,paths in [('checkpoints',status.get('checkpoint_paths',[])),('outputs',status.get('output_paths',[]))]:
                for relative in paths:
                    path=(output/relative).resolve()
                    require(path.is_relative_to(output),'Native artifact escaped its job root')
                    if not path.is_file():continue  # Runner history can include superseded exports.
                    with path.open('rb') as stream:
                        digest=hashlib.file_digest(stream,'sha256').hexdigest();size=os.fstat(stream.fileno()).st_size
                    report[field].append({'path':str(path.relative_to(output)),'sha256':digest,'bytes':size})
        require(len(json.dumps(report).encode())<=19000,'Native result metadata is too large; operator reconciliation required')
        # No stderr, command arguments, environment or raw worker logs enter the VM.
        if terminal:
            record['terminal']={'state':state,'result':report};atomic_json(self.journal,record)
        self.rpc('report_host_job',{'job_id':job['id'],'lease':job['lease'],'state':state if terminal else 'running','result':report})
        if terminal:
            atomic_json(self.root/(job['id']+'.result.json'),report)
            self.journal.unlink()
        return True
