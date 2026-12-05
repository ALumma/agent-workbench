#!/usr/bin/env python3
"""Manage the shared workbench guest on OrbStack or Tart."""
import argparse
import io
import json
import os
import subprocess
import shutil
import sys
import tarfile
from pathlib import Path

MACHINE = 'agent-workbench'
BACKEND = os.environ.get('WORKBENCH_VM_BACKEND', 'orb')
if BACKEND not in {'orb', 'tart'}:
    raise ValueError('Unknown WORKBENCH_VM_BACKEND')
GUEST_HOME = '/Users/admin' if BACKEND == 'tart' else '/home/workbench'
GUEST_WORKBENCH = GUEST_HOME + '/agent-workbench'
ROOT = Path(__file__).resolve().parents[1]


GUEST_PATH = '/Users/admin/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin'


def guest_command(args, interactive=False):
    if BACKEND == 'tart':
        binary = shutil.which('tart') or str(Path.home() / '.local/bin/tart')
        return [binary, 'exec', *(['-i'] if interactive else []), MACHINE,
                '/usr/bin/env', 'PATH=' + GUEST_PATH, *args]
    binary=shutil.which('orb') or str(Path.home()/'.orbstack/bin/orb')
    info = subprocess.run([binary, 'info', MACHINE, '--format', 'json'],
                          check=True, capture_output=True, text=True, timeout=10)
    record = json.loads(info.stdout)['record']
    config = record['config']
    if not config.get('isolated') or config.get('forward_ssh_agent'):
        raise RuntimeError('Workbench machine must be isolated with SSH-agent forwarding disabled')
    if config.get('default_username') != 'workbench':
        raise RuntimeError('Workbench machine must use the workbench Linux account')
    return [binary, '-m', MACHINE, '-w', GUEST_HOME, *args]


def guest(args, **kwargs):
    return subprocess.run(guest_command(args, 'input' in kwargs or 'stdin' in kwargs), check=True, **kwargs)


def copy_tree(source, destination):
    # Copy the working tree, including uncommitted changes and Git history.
    # Build outputs and local runtime files are recreated inside Linux.
    excluded = {'.venv', '__pycache__', '.DS_Store', 'build', 'node_modules'}
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode='w') as tar:
        def include(info):
            if any(part in excluded for part in Path(info.name).parts):
                return None
            return info
        tar.add(source, arcname='.', filter=include)
    guest(['mkdir', '-p', destination])
    guest(['tar', '-xf', '-', '-C', destination], input=archive.getvalue())


def studio_config():
    source = Path.home() / '.config/opencode/opencode.jsonc'
    config = json.loads(source.read_text())
    provider = config['providers']['studio']
    settings = provider.get('settings', {})
    key = settings.get('apiKey')
    if isinstance(key, str) and key.startswith('{file:') and key.endswith('}'):
        settings['apiKey'] = Path(key[6:-1]).expanduser().read_text().strip()
    # Copy only the selected inference provider, never unrelated account settings.
    payload = json.dumps({'providers': {'studio': provider},
                          'model': 'studio/deepseek-v41-flash'}).encode()
    writer = '''import os,sys
from pathlib import Path
p=Path.home()/'.config/opencode/opencode.json'
p.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
with os.fdopen(fd,'wb') as f: f.write(sys.stdin.buffer.read())
'''
    guest(['python3', '-c', writer], input=payload)
    print('Studio-only configuration installed privately in the VM.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['sync', 'studio-config', 'validate',
                                           'start', 'status', 'health', 'diagnose', 'dashboard'])
    parser.add_argument('repository', nargs='?')
    parser.add_argument('--port', type=int, default=8765)
    args = parser.parse_args()
    if args.command == 'studio-config':
        studio_config()
        return
    if args.command == 'sync':
        copy_tree(ROOT, GUEST_WORKBENCH)
        if args.repository:
            source = Path(args.repository).expanduser().resolve()
            if not (source / '.git').exists():
                parser.error('Target must be a Git checkout')
            destination = GUEST_HOME + '/projects/' + source.name
            guest(['test', '!', '-e', destination])
            copy_tree(source, destination)
        print('Copied source into VM-local storage.')
        return
    if args.command == 'validate':
        guest(['python3', GUEST_WORKBENCH + '/tools/validate_vm.py'])
        return
    if not args.repository:
        parser.error('Provide the repository name inside the VM, such as HoldemAI')
    if args.command == 'dashboard':
        subprocess.run([sys.executable, '-m', 'coordinator.dashboard', args.repository,
                        '--vm', '--port', str(args.port)], cwd=ROOT, check=True)
        return
    name = Path(args.repository).name
    guest(['sh', GUEST_WORKBENCH + '/workbench', args.command,
           GUEST_HOME + '/projects/' + name])


if __name__ == '__main__':
    main()
