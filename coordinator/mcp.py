"""MCP stdio JSON-RPC bridge. Agent role comes from a private capability file."""
import json
import sys
from pathlib import Path
from .service import request


def run(socket_path, token_path):
    token = Path(token_path).read_text().strip()
    for line in sys.stdin:
        message = None
        try:
            message = json.loads(line)
            if 'id' not in message:
                continue
            method = message['method']
            if method == 'initialize':
                result = {'protocolVersion': message.get('params', {}).get('protocolVersion', '2024-11-05'),
                          'capabilities': {'tools': {}}, 'serverInfo': {'name': 'agent-workbench', 'version': '0.1.0'}}
            elif method == 'ping':
                result = {}
            elif method == 'tools/list':
                result = {'tools': request(socket_path, token, 'catalog')}
            elif method == 'tools/call':
                p = message['params']
                try:
                    value = request(socket_path, token, p['name'], p.get('arguments', {}))
                    result = {'content': [{'type': 'text', 'text': json.dumps(value)}]}
                except Exception as e:
                    result = {'isError': True, 'content': [{'type': 'text', 'text': str(e)}]}
            else:
                print(json.dumps({'jsonrpc': '2.0', 'id': message['id'], 'error': {'code': -32601, 'message': 'Method not found'}}), flush=True)
                continue
            reply = {'jsonrpc': '2.0', 'id': message['id'], 'result': result}
        except Exception:
            reply = {'jsonrpc': '2.0', 'id': message.get('id') if isinstance(message, dict) else None,
                     'error': {'code': -32603, 'message': 'Bridge request failed'}}
        print(json.dumps(reply), flush=True)
