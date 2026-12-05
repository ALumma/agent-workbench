"""Private Unix socket RPC. No TCP listener and no SQL endpoint."""
import inspect
import json
import os
import socket
import socketserver
import stat
from pathlib import Path
from .engine import TOOLS
from .store import GateError

MAX_REQUEST = 1024 * 1024


def socket_path(state):
    import hashlib
    import stat
    root = (Path('/private/tmp') if os.uname().sysname == 'Darwin' else Path('/tmp')) / ('awb-' + str(os.getuid()))
    root.mkdir(mode=0o700, exist_ok=True)
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise GateError('Unsafe runtime socket directory')
    name = hashlib.sha256(str(Path(state).resolve()).encode()).hexdigest()[:20]
    return root / (name + '.sock')


def catalog(role):
    result = []
    types = {'expected_version': 'integer', 'cursor': 'integer', 'limit': 'integer', 'submission_version': 'integer', 'after': 'integer', 'timeout': 'number',
             'spec': 'object', 'document': 'object', 'dependencies': 'array', 'files': 'array',
             'task_ids': 'array', 'parameters': 'object', 'specification': 'object', 'result': 'object', 'templates': 'object', 'brief': 'object', 'include_resolved': 'boolean', 'findings': 'array', 'risks': 'array', 'tests': 'array', 'editing': 'boolean', 'fresh_session': 'boolean', 'resume': 'boolean', 'reconcile': 'boolean'}
    from .engine import Engine
    for name, definition in TOOLS.items():
        if role not in definition['roles']:
            continue
        properties, required = {}, []
        for param in inspect.signature(getattr(Engine, name)).parameters.values():
            if param.name in ('self', 'actor'):
                continue
            value = {'type': types.get(param.name, 'string')}
            if value['type'] == 'array':
                value['items'] = {'type': 'object'} if param.name == 'findings' else {'type': 'string'}
            properties[param.name] = value
            if param.default is inspect.Parameter.empty:
                required.append(param.name)
        result.append({'name': name, 'description': name.replace('_', ' ') + '; workflow gates are enforced by the coordinator',
                       'inputSchema': {'type': 'object', 'properties': properties, 'required': required, 'additionalProperties': False}})
    return result


class Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, path, engine):
        self.engine = engine
        super().__init__(str(path), Handler)
        os.chmod(path, 0o600)


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(60)
        try:
            raw = self.rfile.readline(MAX_REQUEST + 1)
            if len(raw) > MAX_REQUEST:
                raise GateError('Request too large')
            request = json.loads(raw)
            actor = self.server.engine.store.auth(request['token'])
            if request['method'] == 'catalog':
                result = catalog(actor['role'])
            else:
                result = self.server.engine.call(actor, request['method'], request.get('args', {}), bounded=True)
            response = {'result': result}
        except (GateError, KeyError, TypeError, ValueError) as e:
            response = {'error': str(e)}
        except Exception:
            # Keep server internals, command arguments and secret paths out of agent responses.
            response = {'error': 'Internal operation failed; inspect operator diagnostics'}
        try:
            self.wfile.write((json.dumps(response) + '\n').encode())
        except (BrokenPipeError, ConnectionResetError):
            return  # The caller disconnected while waiting for this response.


def request(path, token, method, args=None):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(60)
        client.connect(str(path))
        client.sendall((json.dumps({'token': token, 'method': method, 'args': args or {}}) + '\n').encode())
        stream = client.makefile('rb')
        response = json.loads(stream.readline(2 * MAX_REQUEST))
    if 'error' in response:
        raise GateError(response['error'])
    return response['result']


def recover_socket(path):
    """Called with the project server lock held, before binding after a crash."""
    try:
        entry = path.lstat()
    except FileNotFoundError:
        return
    if not stat.S_ISSOCK(entry.st_mode) or entry.st_uid != os.getuid():
        raise GateError('Unexpected file at coordinator socket path')
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(1)
        try:
            client.connect(str(path))
        except ConnectionRefusedError:
            if path.lstat().st_ino == entry.st_ino:
                path.unlink()
                return
    raise GateError('Coordinator socket already in use')


def serve(path, engine):
    path = Path(path)
    # Never unlink a live or unexamined socket. Operator handles stale sockets.
    if path.exists():
        raise GateError('Socket exists; stop active service or explicitly remove stale socket')
    with Server(path, engine) as server:
        engine.recover_executions()
        try:
            server.serve_forever()
        finally:
            path.unlink(missing_ok=True)
