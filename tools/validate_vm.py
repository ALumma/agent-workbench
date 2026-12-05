"""Explicit opt-in Studio inference/tool probe, run inside the Linux VM."""
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from coordinator.private_server import PrivateServer
from coordinator.opencode import RequestTimeout
from coordinator.store import uid


def main():
    if sys.platform == 'darwin':
        assert Path.home() == Path('/Users/admin') and Path('/Library/Application Support/agent-workbench/tart-guest').is_file(), 'Run inside the provisioned guest'
        subprocess.run(['xcodebuild', '-version'], check=True)
    else:
        assert sys.platform == 'linux', 'Run this probe inside the VM'
    subprocess.run(['sudo', '-n', 'true'], check=True)
    subprocess.run(['cmake', '--version'], check=True)
    subprocess.run(['ctest', '--version'], check=True)
    assert not Path('/mnt/mac/Users').exists(), 'Mac home sharing is enabled'
    with tempfile.TemporaryDirectory(prefix='awb-vm-probe-') as tmp:
        root = Path(tmp)
        cfg = root / 'opencode.json'
        cfg.write_text('{}')
        with PrivateServer(root, cfg, root) as server:
            server.adapter.probe()
            server.adapter.mcp_config_file = None
            print('Pinned OpenCode API verified.', flush=True)
            session = uid('ses')
            server.adapter.create_session(session, str(root), 'worker', agent_id='probe')
            server.adapter.prompt(session, uid('msg_'),
                'Connectivity test. Use the shell tool to execute uname -s and cmake --version. '
                'Then reply with exactly AWB_VM_STUDIO_OK. Do not read credentials or other files.')
            deadline = time.monotonic() + 300
            while True:
                try:
                    server.adapter.wait(session, timeout=50)
                    break
                except RequestTimeout:
                    if time.monotonic() >= deadline:
                        raise RuntimeError('Probe timeout; do not assume inference completed')
            messages = server.adapter.messages(session)['data']
            parts = [p for m in messages for p in m.get('content', []) if isinstance(p, dict)]
            tools = [p for p in parts if p.get('type') == 'tool' and p.get('tool', p.get('name')) == 'shell'
                     and p.get('state', {}).get('status') == 'completed']
            text = '\n'.join(p.get('text', '') for p in parts if p.get('type') == 'text')
            if not tools or 'AWB_VM_STUDIO_OK' not in text:
                raise RuntimeError('Inference or completed shell invocation missing from probe evidence')
            print(json.dumps({'studio_inference': 'passed', 'native_shell': 'passed',
                              'completed_shell_calls': len(tools), 'platform': sys.platform}), flush=True)


if __name__ == '__main__':
    main()
