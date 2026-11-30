"""Foreground private OpenCode child, scoped config, no account service changes."""
import fcntl
import os
import re
import shutil
import socket
import subprocess
import time
from pathlib import Path
from .opencode import OpenCode
from .store import require, GateError


class PrivateServer:
    def __init__(self, state, config, directory, binary=None):
        self.state, self.config, self.directory = Path(state), Path(config), Path(directory)
        self.binary = binary or os.environ.get('WORKBENCH_OPENCODE_BINARY') or shutil.which('opencode') or '/opt/homebrew/bin/opencode'
        self.process = self.log = self.lock = None

    def __enter__(self):
        self.state.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Prevent a second start from truncating the active server's log/password.
        fd = os.open(self.state / 'private-server.lock', os.O_WRONLY | os.O_CREAT, 0o600)
        self.lock = os.fdopen(fd, 'w')
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.lock.close(); self.lock = None
            raise GateError('A private server already owns this runtime') from None
        try:
            with socket.socket() as s:
                s.bind(('127.0.0.1', 0)); port = s.getsockname()[1]
            self.url = f'http://127.0.0.1:{port}'
            self.log_path = self.state / 'private-server.log'
            fd = os.open(self.log_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            self.log = os.fdopen(fd, 'w')
            self.process = subprocess.Popen([self.binary, 'serve', '--hostname', '127.0.0.1', '--port', str(port)],
                env={**os.environ, 'OPENCODE_CONFIG': str(self.config)}, cwd=self.directory, stdout=self.log, stderr=self.log)
            for _ in range(100):
                require(self.process.poll() is None, 'Private OpenCode server exited; inspect private log')
                match = re.search(r'server password (\S+)', self.log_path.read_text())
                if match:
                    password_file = self.state / 'private-server.password'
                    fd = os.open(password_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                    with os.fdopen(fd, 'w') as f: f.write(match[1])
                    self.adapter = OpenCode(server=self.url, password_file=password_file, mcp_config_file=self.config)
                    self.adapter.probe()
                    return self
                time.sleep(.1)  # bounded process startup readiness, not agent polling
            raise RuntimeError('Private OpenCode server readiness timeout')
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, *args):
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try: self.process.wait(10)
            except subprocess.TimeoutExpired: self.process.kill(); self.process.wait()
        if self.log:
            self.log.close()
        (self.state / 'private-server.password').unlink(missing_ok=True)
        if self.lock:
            self.lock.close()
