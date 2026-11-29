"""Opt-in installed-OpenCode tool catalog diagnostic with a mocked HTTP model."""
import json
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from coordinator.private_server import PrivateServer
from coordinator.service import Server, socket_path
from coordinator.store import Store, uid
from coordinator.engine import Engine


def main():
    captured = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            captured.append({'tool_count': len(body.get('tools', [])), 'tool_names': [x['function']['name'] for x in body.get('tools', [])], 'model': body.get('model')})
            data = {'id': 'probe', 'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': 'Catalog probe complete.'}, 'delta': {'role': 'assistant', 'content': 'Catalog probe complete.'}, 'finish_reason': 'stop'}]}
            self.send_response(200); self.send_header('Content-Type', 'text/event-stream'); self.end_headers()
            self.wfile.write(('data: ' + json.dumps(data) + '\n\ndata: [DONE]\n\n').encode())
    http = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory(prefix='awb-catalog-', dir='/private/tmp') as tmp:
        root = Path(tmp); store = Store(root / 'state.db'); cap = root / 'planner.cap'; cap.write_text(store.issue('planner', 'planner')); cap.chmod(0o600)
        engine = Engine(store)
        rpc = Server(socket_path(root), engine); threading.Thread(target=rpc.serve_forever, daemon=True).start()
        config = {'providers': {'studio': {'settings': {'baseURL': 'http://127.0.0.1:' + str(http.server_port) + '/v1'}}},
            'mcp': {'servers': {'workbench_planner': {'type': 'local', 'command': [sys.executable, '-m', 'coordinator.cli', 'mcp', '--socket', str(socket_path(root)), '--token-file', str(cap)], 'cwd': str(Path(__file__).resolve().parents[1]), 'codemode': False}}}}
        cfg = root / 'config.json'; cfg.write_text(json.dumps(config))
        try:
            with PrivateServer(root, cfg, root) as native:
                a = native.adapter
                a.ensure_mcp(root, 'planner')
                import time
                time.sleep(.3)  # allow the native catalog-change debounce to settle
                for permissions in [None, [{'action': '*', 'resource': '*', 'effect': 'deny'}, {'action': 'workbench_planner_*', 'resource': '*', 'effect': 'allow'}]]:
                    session = uid('ses')
                    body = {'id': session, 'agent': 'build', 'location': {'directory': str(root)}, 'model': {'providerID': 'studio', 'id': 'deepseek-v41-flash'}}
                    if permissions: body['permissions'] = permissions
                    a.api('POST', '/api/session', body)
                    a.prompt(session, uid('msg_'), 'Say catalog probe complete.')
                    a.wait(session)
                print(json.dumps(captured, indent=2), flush=True)
        finally:
            rpc.shutdown(); rpc.server_close(); socket_path(root).unlink(missing_ok=True)
    http.shutdown(); http.server_close()


if __name__ == '__main__': main()
