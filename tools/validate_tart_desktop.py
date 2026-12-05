"""Check the guest desktop with Safari WebDriver and save the browser screenshot."""
import base64
import json
from pathlib import Path
import socket
import subprocess
import time
import urllib.request


def main():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    base = 'http://127.0.0.1:' + str(port)
    def call(method, endpoint, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(base + endpoint, data=data, method=method,
                                     headers={'Content-Type':'application/json'})
        with urllib.request.urlopen(req,timeout=25) as result:
            return json.load(result)['value']
    driver = subprocess.Popen(['/usr/bin/safaridriver','-p',str(port)])
    try:
        for _ in range(50):
            try:
                with socket.create_connection(('127.0.0.1',port),timeout=.2):
                    break
            except OSError:
                time.sleep(.1)
        session = call('POST','/session',{'capabilities':{'alwaysMatch':{'browserName':'Safari'}}})
        endpoint = '/session/' + session['sessionId']
        try:
            call('POST',endpoint+'/url',{'url':'data:text/html,<title>Workbench</title><h1>Workbench VM</h1>'})
            if call('GET',endpoint+'/title') != 'Workbench':
                raise RuntimeError('Safari navigation failed')
            png = base64.b64decode(call('GET',endpoint+'/screenshot'),validate=True)
            if not png.startswith(b'\x89PNG'):
                raise RuntimeError('Invalid screenshot')
            output = Path.home()/'Library/Logs/agent-workbench/browser-check.png'
            output.parent.mkdir(parents=True,exist_ok=True)
            output.write_bytes(png)
            print('Safari navigation and screenshot passed')
        finally:
            call('DELETE',endpoint)
    finally:
        driver.terminate()
        driver.wait(timeout=10)


if __name__ == '__main__':
    main()
