#!/usr/bin/env python3
"""Install or stop dedicated login services on the Studio or inside its Tart guest."""
import argparse
import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOMAIN = 'gui/' + str(os.getuid())
PATH = str(Path.home()/'.local/bin') + ':/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['install', 'stop'])
    parser.add_argument('service', choices=['vm', 'coordinator', 'dashboard', 'relay'])
    parser.add_argument('project', nargs='?', default='HoldemAI')
    args = parser.parse_args()
    label = 'com.agent-workbench.tart.' + args.service
    plist = Path.home()/'Library/LaunchAgents'/(label+'.plist')
    if args.action == 'stop':
        subprocess.run(['launchctl','bootout',DOMAIN+'/'+label], check=False)
        plist.unlink(missing_ok=True)
        return
    if Path(args.project).name != args.project or args.project in ('', '.', '..'):
        parser.error('Expected a project name')
    if args.service == 'vm':
        tart = shutil.which('tart', path=PATH)
        if not tart:
            parser.error('Install Tart on the Studio first')
        cmd = ['/usr/bin/caffeinate','-i',tart,'run','--no-graphics','--no-audio','--no-clipboard','--no-usb-accessories','agent-workbench']
    elif args.service == 'coordinator':
        if not Path('/Library/Application Support/agent-workbench/tart-guest').is_file():
            parser.error('Install the coordinator service inside the provisioned VM')
        cmd = ['/bin/sh',str(ROOT/'workbench'),'start',str(Path.home()/'projects'/args.project)]
    elif args.service == 'relay':
        cmd = [sys.executable,str(ROOT/'tools/tart_relay.py'),args.project]
    else:
        cmd = [sys.executable,'-m','coordinator.dashboard',args.project,'--vm']
    logs = Path.home()/'Library/Logs/agent-workbench'
    logs.mkdir(mode=0o700,parents=True,exist_ok=True)
    config = dict(Label=label, ProgramArguments=cmd, RunAtLoad=True, KeepAlive=True,
                  ThrottleInterval=20, WorkingDirectory=str(ROOT), Umask=0o077,
                  EnvironmentVariables={'PATH':PATH, 'WORKBENCH_VM_BACKEND':'tart'},
                  StandardOutPath=str(logs/(label+'.out')), StandardErrorPath=str(logs/(label+'.err')))
    plist.parent.mkdir(parents=True,exist_ok=True)
    data = plistlib.dumps(config)
    if plist.exists() and plist.read_bytes() != data:
        parser.error('Stop the existing service before changing its definition')
    plist.write_bytes(data)
    if subprocess.run(['launchctl','print',DOMAIN+'/'+label],capture_output=True).returncode:
        subprocess.run(['launchctl','bootstrap',DOMAIN,str(plist)],check=True)


if __name__ == '__main__':
    main()
