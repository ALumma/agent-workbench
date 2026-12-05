"""Print compact, provider-reported metrics without exposing prompts or credentials."""
import argparse
import json
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument('root', type=Path)
a = parser.parse_args()
roles = {}
for line in (a.root / 'events.jsonl').read_text().splitlines():
    event = json.loads(line)
    role = roles.setdefault(event['role'], {'calls': 0, 'model_seconds': 0, 'input_tokens': 0, 'output_tokens': 0, 'cache_read_tokens': 0, 'reported_reasoning_tokens': 0, 'tools': 0, 'stage_seconds': 0})
    if event['event'] == 'model_end':
        usage = event.get('usage') or {}
        role['calls'] += 1
        role['model_seconds'] += event['seconds']
        role['input_tokens'] += usage.get('input_tokens', 0)
        role['output_tokens'] += usage.get('output_tokens', 0)
        role['cache_read_tokens'] += usage.get('input_token_details', {}).get('cache_read', 0)
        role['reported_reasoning_tokens'] += usage.get('output_token_details', {}).get('reasoning', 0)
    elif event['event'] == 'stage_end':
        role['stage_seconds'] += round(event['seconds'], 2)
    elif event['event'] == 'tool_start':
        role['tools'] += 1
for values in roles.values():
    values['model_seconds'] = round(values['model_seconds'], 2)
print(json.dumps({'roles': roles, 'thinking_seconds': None, 'note': 'Input tokens include repeated context across calls; reasoning counts are unverified provider values.'}, indent=2))
