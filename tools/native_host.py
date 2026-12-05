#!/usr/bin/env python3
"""Run the Mac-side, pull-only bridge to VM jobs. Policy is local operator data."""
import argparse
import fcntl
import json
import os
import sys
import time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from coordinator.native_bridge import NativeBridge
from tools.workbench_vm import guest

RPC = '''import sys,json
from pathlib import Path
sys.path.insert(0,str(Path.home() / 'agent-workbench'))
from coordinator.service import request,socket_path
from coordinator.cli import load
repo=(Path.home()/'projects')/sys.argv[1]
import subprocess
common=subprocess.check_output(['git','-C',str(repo),'rev-parse','--path-format=absolute','--git-common-dir'],text=True).strip()
identity=(Path(common)/'agent-workbench-id').read_text().strip()
state=Path.home()/'.local/share/agent-workbench/projects'/identity
payload=json.load(sys.stdin)
token=(state/'capabilities'/sys.argv[2]).read_text().strip()
print(json.dumps(request(socket_path(state),token,payload['method'],payload['args'])))
'''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--policy',required=True)
    parser.add_argument('--once',action='store_true')
    parser.add_argument('--install-service',action='store_true')
    parser.add_argument('--uninstall-service',action='store_true')
    args=parser.parse_args()
    path=Path(args.policy).expanduser().resolve()
    if path.stat().st_mode & 0o077:raise SystemExit('Native policy must be private (chmod 600)')
    policy=json.loads(path.read_text())
    if args.install_service or args.uninstall_service:
        import plistlib,subprocess,re
        name=re.sub(r'[^a-z0-9-]','-',policy['vm_project'].lower())
        label='com.agent-workbench.native.'+name
        plist=Path.home()/'Library/LaunchAgents'/(label+'.plist')
        domain='gui/'+str(os.getuid())
        subprocess.run(['launchctl','bootout',domain+'/'+label],capture_output=True)
        if args.uninstall_service:
            plist.unlink(missing_ok=True);print('Stopped native bridge; existing host jobs remain durable.');return
        state=Path(policy['state_dir']);state.mkdir(parents=True,exist_ok=True,mode=0o700)
        for name in ('bridge.stdout.log','bridge.stderr.log'):
            fd=os.open(state/name,os.O_WRONLY|os.O_CREAT|os.O_APPEND,0o600);os.close(fd)
        document={'Label':label,'ProgramArguments':[sys.executable,str(Path(__file__).resolve()),'--policy',str(path)],
                  'EnvironmentVariables':{'WORKBENCH_VM_BACKEND':os.environ.get('WORKBENCH_VM_BACKEND','orb'), 'PATH':str(Path.home()/'.local/bin')+':/opt/homebrew/bin:/usr/bin:/bin'},
                  'RunAtLoad':True,'KeepAlive':True,'ThrottleInterval':15,
                  'ProcessType':'Interactive','LowPriorityIO':False,
                  'StandardOutPath':str(state/'bridge.stdout.log'),'StandardErrorPath':str(state/'bridge.stderr.log')}
        plist.parent.mkdir(parents=True,exist_ok=True)
        fd=os.open(plist,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
        with os.fdopen(fd,'wb') as stream:plistlib.dump(document,stream)
        subprocess.run(['launchctl','bootstrap',domain,str(plist)],check=True,capture_output=True)
        print('Installed native bridge service '+label);return
    def rpc(method,values):
        try:
            result=guest(['python3','-c',RPC,policy['vm_project'],policy['host_agent']],input=json.dumps({'method':method,'args':values}),capture_output=True,text=True,timeout=20)
            return json.loads(result.stdout)
        except Exception as error:
            raise ConnectionError('VM RPC unavailable') from error
    bridge=NativeBridge(policy,rpc)
    with (bridge.root/'bridge.lock').open('a') as lock:
        os.chmod(lock.name,0o600);fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        bridge.register()
        print('Native bridge ready; configured templates only.',flush=True)
        while True:
            try:bridge.step()
            except ConnectionError:
                print('VM unavailable; native job journal retained for reconnect.',flush=True)
                if args.once:raise SystemExit(1)
            except Exception:
                try:bridge.attention()
                except Exception:pass
                print('Native bridge needs attention; claim retained for reconciliation.',flush=True)
                if args.once:raise SystemExit(1)
            if args.once:break
            time.sleep(3)


if __name__=='__main__':main()
