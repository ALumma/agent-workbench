"""Explicit, opt-in local compatibility probe. No inference/global config writes."""
import json
import sys
import tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from coordinator.private_server import PrivateServer


def main():
    with tempfile.TemporaryDirectory(prefix='workbench-probe-', dir='/private/tmp') as tmp:
        root = Path(tmp)
        cfg = root / 'opencode.json'; cfg.write_text(json.dumps({'mcp': {'servers': {'workbench_probe': {'type': 'local', 'command': [sys.executable, '-c', 'pass']}}}}))
        with PrivateServer(root, cfg, root) as server:
            print(json.dumps(server.adapter.probe()), flush=True)
            result = server.adapter.api('GET', '/api/mcp')
            print('MCP entry count', len(result['data']), flush=True)
            server.adapter.api('POST', '/api/location/reload')
            models = server.adapter.api('GET', '/api/model')['data']
            print('Studio registered after reload', any(r['providerID']=='studio' for r in models), flush=True)
            config = server.adapter.api('GET', '/api/config')
            for doc in config:
                if isinstance(doc, dict):
                    info = doc.get('info', {})
                    print('config source', doc.get('path'), 'keys', list(info), 'MCP keys', list(info.get('mcp', {})), flush=True)


if __name__ == '__main__': main()
