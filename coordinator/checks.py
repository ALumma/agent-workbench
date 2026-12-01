"""Bounded coordinator-owned combined checks for integration candidates."""
import os
import signal
import subprocess
import tempfile
import time


def run_checks(directory, commands, timeout=45):
    results = []
    deadline = time.monotonic() + timeout
    for command in commands:
        if not isinstance(command, list) or not command or not all(isinstance(value, str) and value for value in command):
            raise ValueError('Integration checks must be nonempty command arrays')
        started = time.monotonic()
        with tempfile.TemporaryFile() as output:
            process = subprocess.Popen(command, cwd=directory, stdout=output,
                                       stderr=subprocess.STDOUT, start_new_session=True)
            timed_out = False
            try:
                process.wait(timeout=max(.01, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                timed_out = True
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
            output.seek(0, os.SEEK_END)
            size = output.tell()
            output.seek(max(0, size - 8000))
            tail = output.read().decode(errors='replace')
        result = {'command': command, 'exit_code': process.returncode,
                  'timed_out': timed_out, 'seconds': time.monotonic() - started,
                  'output_tail': tail, 'output_truncated': size > 8000}
        results.append(result)
        if timed_out or process.returncode:
            break
    return results
