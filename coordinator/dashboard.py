"""Local live dashboard. The browser receives projected workflow data only."""
import argparse
import secrets
import json
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from tools.workbench_vm import BACKEND, GUEST_HOME, guest_command
from .dashboard_snapshot import collect

ASSETS = Path(__file__).with_name('dashboard_assets')


class Snapshot:
    def __init__(self, repository, vm):
        self.repository, self.vm = repository, vm
        self.lock = threading.Lock()
        self.data = None
        self.error = None
        self.chat_lock = threading.Lock()

    def refresh(self):
        try:
            if self.vm:
                script = Path(__file__).with_name('dashboard_snapshot.py').read_text()
                command = guest_command(['python3', '-', GUEST_HOME + '/projects/' + Path(self.repository).name], interactive=True)
                result = subprocess.run(command, input=script, capture_output=True, text=True,
                                        timeout=25, check=True)
                data = json.loads(result.stdout)
            else:
                data = collect(self.repository)
            data['project'] = Path(self.repository).name
            data['environment'] = ({'orb': 'Ubuntu · OrbStack', 'tart': 'macOS · Tart'}[BACKEND] if self.vm else 'Local runtime')
            with self.lock:
                self.data, self.error = data, None
        except Exception:
            with self.lock:
                self.error = 'Unable to refresh. Check that the machine and project state are available.'

    def chat(self, action, payload=None):
        if self.vm:
            script = Path(__file__).with_name('dashboard_chat.py').read_text()
            command = guest_command(['python3', '-c', script, GUEST_HOME + '/projects/' + Path(self.repository).name, action], interactive=True)
            result = subprocess.run(command, input=json.dumps(payload or {}),
                                    capture_output=True, text=True, timeout=65, check=True)
            response = json.loads(result.stdout)
            if response.get('error'):
                raise ValueError(response['error'])
            return response['result']
        from .cli import load
        from .dashboard_chat import conversation, send
        state, engine = load(self.repository)
        if action == 'read':
            return conversation(engine)
        return send(engine, state, payload.get('request_id'), payload.get('text'))

    def history(self, payload):
        if self.vm:
            script = Path(__file__).with_name('dashboard_history.py').read_text()
            command = guest_command(['python3', '-c', script, GUEST_HOME + '/projects/' + Path(self.repository).name], interactive=True)
            result = subprocess.run(command, input=json.dumps(payload), capture_output=True,
                                    text=True, timeout=20, check=True)
            return json.loads(result.stdout)
        from .cli import load
        from .dashboard_history import history
        _, engine = load(self.repository)
        return history(engine, **payload)

    def operator(self,payload):
        if self.vm:
            script=Path(__file__).with_name('dashboard_chat.py').read_text()
            command=guest_command(['python3','-c',script,GUEST_HOME + '/projects/'+Path(self.repository).name,'operator'], interactive=True)
            result=subprocess.run(command,input=json.dumps(payload),capture_output=True,text=True,timeout=20,check=True)
            response=json.loads(result.stdout)
            if response.get('error'):raise ValueError(response['error'])
            return response['result']
        from .cli import load
        from . import service
        state,_=load(self.repository)
        return service.request(service.socket_path(state),(state/'capabilities/operator').read_text().strip(),'resolve_operator_request',payload)

    def poll(self, stop):
        while not stop.is_set():
            self.refresh()
            stop.wait(5)

    def read(self):
        with self.lock:
            return {'snapshot': self.data, 'error': self.error, 'server_time': time.time()}


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, snapshot):
        self.snapshot = snapshot
        self.csrf = secrets.token_urlsafe(32)
        super().__init__(address, Handler)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        # Reject alternate Host values to prevent DNS rebinding access.
        allowed = {f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}'}
        if self.headers.get('Host') not in allowed:
            self.send_error(403)
            return
        path = self.path.split('?', 1)[0]
        files = {'/markdown.js': ('markdown.js', 'text/javascript'), '/workspace.js': ('workspace.js', 'text/javascript'), '/': ('index.html', 'text/html'), '/app.js': ('app.js', 'text/javascript'),
                 '/style.css': ('style.css', 'text/css'), '/history_metrics.js': ('history_metrics.js', 'text/javascript')}
        if path == '/api/history':
            from urllib.parse import parse_qs, urlsplit
            query = parse_qs(urlsplit(self.path).query)
            payload = {k: query[k][0] for k in ('agent', 'session', 'cursor') if k in query}
            try:
                if not payload.get('agent') or any(len(v) > 2048 for v in payload.values()):
                    raise ValueError('Invalid history request')
                response = self.server.snapshot.history(payload)
            except Exception:
                response = {'error': 'Unable to load agent history.'}
            body = json.dumps(response).encode()
            kind = 'application/json'
        elif path == '/api/chat':
            try:
                payload = {'result': self.server.snapshot.chat('read'), 'csrf': self.server.csrf}
            except Exception:
                payload = {'error': 'Unable to read planner conversation. Check the coordinator connection.', 'csrf': self.server.csrf}
            body = json.dumps(payload).encode()
            kind = 'application/json'
        elif path == '/api/snapshot':
            body = json.dumps(self.server.snapshot.read()).encode()
            kind = 'application/json'
        elif path in files:
            filename, kind = files[path]
            body = (ASSETS / filename).read_bytes()
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header('Content-Type', kind + '; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; style-src 'self'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_POST(self):
        origin = self.headers.get('Origin')
        allowed = {f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}'}
        host = self.headers.get('Host')
        if host not in allowed or origin != 'http://' + host or not secrets.compare_digest(self.headers.get('X-Workbench-CSRF', ''), self.server.csrf):
            self.send_error(403)
            return
        if self.path not in ('/api/chat','/api/operator') or self.headers.get_content_type() != 'application/json':
            self.send_error(404)
            return
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 64000:
                self.send_error(413)
                return
            self.connection.settimeout(10)
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise ValueError('Invalid message')
            with self.server.snapshot.chat_lock:
                result = self.server.snapshot.operator(payload) if self.path=='/api/operator' else self.server.snapshot.chat('send', payload)
            body = json.dumps({'result': result}).encode()
            status = 200
        except ValueError as error:
            body = json.dumps({'error': str(error)}).encode()
            status = 409
        except Exception:
            body = json.dumps({'error': 'Delivery outcome unknown. Retry the same message to reconcile it.'}).encode()
            status = 503
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repository', help='VM project name with --vm, otherwise a local state directory')
    parser.add_argument('--vm', action='store_true')
    parser.add_argument('--port', type=int, default=8765)
    args = parser.parse_args()
    snapshot = Snapshot(args.repository, args.vm)
    stop = threading.Event()
    with Server(('127.0.0.1', args.port), snapshot) as server:
        thread = threading.Thread(target=snapshot.poll, args=(stop,), daemon=True)
        thread.start()
        print(f'Workbench dashboard http://127.0.0.1:{server.server_port}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()


if __name__ == '__main__':
    main()
