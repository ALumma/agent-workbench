"""2.0.16 adapter: authenticated CLI transport, durable inbox, native idle wait."""
import json
import subprocess
import urllib.request
import base64
from .store import require


class RequestTimeout(RuntimeError):
    pass


class APIError(RuntimeError):
    def __init__(self, status):
        self.status = status
        super().__init__('OpenCode API failed with HTTP ' + str(status))


class OpenCode:
    def __init__(self, binary='/opt/homebrew/bin/opencode', server=None, password_file=None, mcp_config_file=None):
        self.binary, self.server, self.password_file = binary, server, password_file
        self.mcp_config_file = mcp_config_file

    def api(self, method, path, body=None, timeout=40):
        if self.password_file:
            from pathlib import Path
            password = Path(self.password_file).read_text().strip()
            auth = base64.b64encode(('opencode:' + password).encode()).decode()
            data = json.dumps(body).encode() if body is not None else None
            request = urllib.request.Request(self.server + path, data=data, method=method,
                headers={'Authorization': 'Basic ' + auth, 'Content-Type': 'application/json'})
            try:
                with urllib.request.urlopen(request, timeout=timeout) as response:
                    content = response.read()
                    return json.loads(content) if content else None
            except urllib.error.HTTPError as e:
                raise APIError(e.code) from None
            except TimeoutError:
                raise RequestTimeout('OpenCode request timed out; outcome remains unknown') from None
            except urllib.error.URLError as e:
                if isinstance(e.reason, TimeoutError):
                    raise RequestTimeout('OpenCode request timed out; outcome remains unknown') from None
                raise RuntimeError('Private OpenCode transport failed; reconcile before retry') from None
            except Exception:
                raise RuntimeError('Private OpenCode API request failed; inspect operator diagnostics') from None
        args = [self.binary, 'api']
        if self.server:
            args += ['--server', self.server]
        args += [method, path]
        if body is not None:
            args += ['--data', json.dumps(body)]
        # Neither credentials nor unfiltered API errors are exposed to models.
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        require(p.returncode == 0, f'OpenCode {method} {path} failed (exit {p.returncode}); inspect private server logs')
        return json.loads(p.stdout) if p.stdout.strip() else None

    def probe(self):
        info = self.api('GET', '/api/info')
        require(info['version'] == '2.0.16', 'Adapter pinned to 2.0.16; revalidate schema before using another version')
        schema = self.api('GET', '/openapi.json')
        for p in ('/api/session', '/api/session/{sessionID}/prompt', '/api/session/{sessionID}/inbox', '/api/experimental/session/{sessionID}/wait'):
            require(p in schema['paths'], 'Required API missing: ' + p)
        session_fields = schema['paths']['/api/session']['post']['requestBody']['content']['application/json']['schema']['properties']
        prompt_fields = schema['paths']['/api/session/{sessionID}/prompt']['post']['requestBody']['content']['application/json']['schema']['properties']
        require(all(k in session_fields for k in ('id', 'location', 'permissions', 'model')), 'Session contract drift')
        require(all(k in prompt_fields for k in ('id', 'text', 'resume', 'delivery')), 'Inbox contract drift')
        require('/api/experimental/mcp/{server}' in schema['paths'], 'Runtime MCP registration missing')
        return {'version': info['version'], 'urls': info.get('urls'), 'native_wait': True, 'schema_verified': True}

    def create_session(self, session_id, directory, role, model=None, editing=False, agent_id=None):
        if self.mcp_config_file:
            self.ensure_mcp(directory, agent_id or role)
        permissions = [{'action': '*', 'resource': '*', 'effect': 'deny'}]
        # Reviewer only sees coordinator evidence. No filesystem, shell, subagents,
        # permission updates or arbitrary MCP servers. Worker gets local tools.
        prefix = 'workbench_' + (agent_id or role)
        actions = [prefix + '_*']
        if role == 'planner':
            actions += ['read', 'glob', 'grep']
        if editing:
            actions += ['read', 'glob', 'grep', 'edit', 'shell']
        for action in actions:
            permissions.append({'action': action, 'resource': '*', 'effect': 'allow'})
        return self.api('POST', '/api/session', {'id': session_id, 'title': 'workbench ' + role,
            'agent': 'build', 'location': {'directory': str(directory)},
            'model': model or {'providerID': 'studio', 'id': 'deepseek-v41-flash'},
            'permissions': permissions})

    def prompt(self, session, message_id, text, resume=True):
        return self.api('POST', f'/api/session/{session}/prompt',
                        {'id': message_id, 'text': text, 'delivery': 'queue', 'resume': resume})

    def locate_input(self, session, message_id):
        inbox = self.api('GET', f'/api/session/{session}/inbox')
        if any(r.get('id') == message_id for r in inbox['data']):
            return True
        # Full pagination: absence on the first page is not evidence of non-delivery.
        path = f'/api/session/{session}/message?order=asc&limit=100'
        while path:
            page = self.api('GET', path)
            if any(r.get('id') == message_id for r in page.get('data', [])):
                return True
            cursor = page.get('cursor', {}).get('next')
            if cursor:
                from urllib.parse import quote
                path = f'/api/session/{session}/message?cursor={quote(cursor)}&limit=100'
            else:
                path = None
        return False

    def wait(self, session, timeout=55):
        # Blocking server-side event wait, not a polling loop. Timeout means unknown.
        self.api('POST', f'/api/experimental/session/{session}/wait', timeout=timeout)
        return self.api('GET', f'/api/session/{session}')

    def messages(self, session):
        return self.api('GET', f'/api/session/{session}/message?order=desc&limit=20')

    def ensure_mcp(self, directory, agent_id):
        from pathlib import Path
        from urllib.parse import urlencode, quote
        name = 'workbench_' + agent_id
        configs = json.loads(Path(self.mcp_config_file).read_text())['mcp']['servers']
        require(name in configs, 'Agent MCP bridge not configured')
        query = urlencode({'location[directory]': str(directory)})
        current = self.api('GET', '/api/mcp?' + query)['data']
        if not any(r['name'] == name and r['status'].get('status') == 'connected' for r in current):
            self.api('PUT', '/api/experimental/mcp/' + quote(name) + '?' + query, {'config': configs[name]})
        import time
        # MCP connection is asynchronous. This is bounded startup readiness,
        # never task-completion polling; agent execution uses native event waits.
        for delay in (.1, .2, .5, 1, 2, 3):
            current = self.api('GET', '/api/mcp?' + query)['data']
            entry = next((r for r in current if r['name'] == name), None)
            if entry and entry['status'].get('status') != 'pending':
                break
            time.sleep(delay)
        current = self.api('GET', '/api/mcp?' + query)['data']
        (Path(self.mcp_config_file).parent / 'mcp-diagnostics.json').write_text(json.dumps(current))
        require(any(r['name'] == name and r['status'].get('status') == 'connected' for r in current), 'Agent MCP bridge not connected; dispatch denied')
        # Installed MCP tool registration debounces catalog updates by 100ms.
        # Connection status precedes this refresh; bound startup settling only.
        time.sleep(.3)
