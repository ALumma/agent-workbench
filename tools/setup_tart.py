#!/usr/bin/env python3
"""Prepare the shared Studio guest, optionally importing a stopped project."""
import argparse
import os
from pathlib import Path
import subprocess
import time

os.environ['WORKBENCH_VM_BACKEND'] = 'tart'
from workbench_vm import GUEST_WORKBENCH, ROOT, copy_tree, guest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--opencode', required=True, type=Path)
    parser.add_argument('--archive', type=Path)
    parser.add_argument('--disable-guest-remote-login', action='store_true')
    args = parser.parse_args()
    if subprocess.check_output([args.opencode,'--version'],text=True).strip() != 'opencode v2.0.16':
        parser.error('Provide the pinned macOS arm64 OpenCode 2.0.16 executable')
    for attempt in range(90):
        try:
            result = guest(['printenv','HOME'],capture_output=True,text=True,timeout=8)
            if result.stdout.strip() != '/Users/admin':
                raise ValueError('Expected a dedicated admin guest')
            break
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            if attempt == 89:
                raise
            time.sleep(2)
    copy_tree(ROOT, GUEST_WORKBENCH)
    flags = ['--disable-guest-remote-login'] if args.disable_guest_remote_login else []
    guest(['/bin/sh', GUEST_WORKBENCH+'/tools/provision_tart_guest.sh', *flags])
    with args.opencode.open('rb') as binary:
        guest(['/bin/sh','-ec','umask 077; cd "$HOME/.local/bin"; cat > opencode.new; chmod 700 opencode.new; ./opencode.new --version; mv opencode.new opencode'], stdin=binary)
    if args.archive:
        with args.archive.open('rb') as archive:
            guest(['python3',GUEST_WORKBENCH+'/tools/migrate_vm.py','restore'],stdin=archive)


if __name__ == '__main__':
    main()
