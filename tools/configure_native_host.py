#!/usr/bin/env python3
"""Configure a bounded HoldemAI MPS smoke template for the native pull bridge."""
import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from coordinator.native_bridge import atomic_json,source_digest
from tools.workbench_vm import guest


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--project-root',required=True);p.add_argument('--python',required=True)
    p.add_argument('--vm-project',default='HoldemAI');p.add_argument('--host-agent',default='native-m4')
    p.add_argument('--template', default='m4-smoke')
    p.add_argument('--state-dir',required=True)
    args=p.parse_args();root=Path(args.project_root).expanduser().resolve();python=Path(args.python).expanduser().absolute()
    state=Path(args.state_dir).expanduser().resolve();state.mkdir(mode=0o700,parents=True,exist_ok=True)
    config=state/'runner.json';artifacts=state/'artifacts'
    for path in (artifacts,state/'runner-state',artifacts/'logs'):path.mkdir(mode=0o700,parents=True,exist_ok=True)
    train={'program':str(python),'args':['-m','holdemai_train','train','--job-config','{job_config}','--progress','{progress}','--output-dir','{output_dir}','--export-dir','{output_dir}/export','--library',str(root/'build/libholdemai_bridge.dylib'),'--device','mps']}
    disabled={'program':str(python),'args':['-c',"raise SystemExit('This native job type is not enabled')"]}
    runner={'schema_version':1,'project_root':str(root),'artifact_root':str(artifacts),'state_root':str(state/'runner-state'),'log_root':str(artifacts/'logs'),
            'program_roots':[str(python.parent)],'commands':{'train':train,'eval':disabled,'infer':disabled},
            'max_log_bytes':65536,'max_job_bytes':65536,'max_progress_bytes':65536}
    atomic_json(config,runner)
    subprocess.run([str(python),'-m','host_runner','--config',str(config),'validate-config','--json'],cwd=root,env={**os.environ,'PYTHONPATH':str(root),'PYTHONDONTWRITEBYTECODE':'1'},check=True,capture_output=True)
    job=json.loads((root/'python/holdemai_train/configs/m4-train.job.json').read_text())
    job['config'].update(episodes=2,max_hands=500,checkpoint_every=1)
    policy={'project_root':str(root),'python':str(python),'runner_config':str(config),'runner_config_sha256':hashlib.sha256(config.read_bytes()).hexdigest(),
            'source_digest':source_digest(root),'source_revision':subprocess.check_output(['git','-C',str(root),'rev-parse','HEAD'],text=True).strip(),
            'state_dir':str(state),'vm_project':args.vm_project,'host_agent':args.host_agent,'max_jobs_per_hour':6,
            'templates':{args.template:{'parameters':{'episodes':{'type':'integer','min':1,'max':20,'default':2},'seed':{'type':'integer','min':0,'max':2147483647,'default':7}},'job':job,'timeout_seconds':180}}}
    atomic_json(state/'policy.json',policy)
    # Issue the restricted project capability inside the VM. It never leaves it.
    code='''import sys
from pathlib import Path
sys.path.insert(0,str(Path.home() / 'agent-workbench'))
from coordinator.git import register
from coordinator.cli import main
state=register(Path.home()/'projects'/sys.argv[1],'~/.local/share/agent-workbench/projects')
sys.argv=['workbench','issue',str(state),sys.argv[2],'host'];main()
'''
    guest(['python3','-c',code,args.vm_project,args.host_agent],capture_output=True,text=True)
    print(f'Configured {args.template} (1–20 episodes, 180-second deadline, six jobs/hour).')
    print('Policy: '+str(state/'policy.json'))


if __name__=='__main__':main()
