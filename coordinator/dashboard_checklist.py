"""Project the current plan's specification matrix without inferring acceptance."""
import json


def checklist(db, state):
    specifications = [{'name': name, 'text': (state / name).read_text()}
                      for name in ('neural-tournament-spec.md', 'finish-project.txt')
                      if (state / name).is_file()]
    current = db.execute("SELECT value FROM meta WHERE key='current_plan'").fetchone()
    if not current:
        return {'specifications': specifications, 'requirements': [], 'blocks': [], 'unmapped': [], 'error': 'No current plan'}
    row = db.execute('SELECT id,state,version,revision,artifact FROM tasks WHERE id=?',
                     (json.loads(current[0]),)).fetchone()
    if not row:
        return {'specifications': specifications, 'requirements': [], 'blocks': [], 'unmapped': [], 'error': 'Current plan unavailable'}
    artifact = json.loads(row['artifact'] or '{}')
    doc = artifact.get('document') or {}
    if not isinstance(doc, dict):
        doc = {}
    tasks = {r['id']: dict(r) for r in db.execute('SELECT id,title,state,owner,kind FROM tasks')}
    links = {}
    path = state / 'dashboard-checklist.json'
    if path.exists():
        saved = json.loads(path.read_text())
        if saved.get('revision') == row['revision']:
            links = saved.get('links', {})
    blocks = []
    for item in doc.get('blocks', []):
        if not isinstance(item, dict) or not item.get('id'):
            continue
        task = tasks.get(item['id'])
        blocks.append({'id': item['id'], 'title': item.get('deliverable', item['id']),
                       'acceptance': item.get('acceptance', ''), 'planned_owner': item.get('owner'),
                       'owner': task['owner'] if task else None,
                       'state': task['state'] if task else 'planned',
                       'kind': task['kind'] if task else item.get('kind'),
                       'recorded': bool(task)})
    known = {b['id']: b for b in blocks}
    requirements = []
    mapped = set()
    for item in doc.get('acceptance_matrix', []):
        if not isinstance(item, dict):
            continue
        ids = item.get('task_ids', links.get(item.get('id'), []))
        ids = ids if isinstance(ids, list) else []
        children = []
        for task_id in ids:
            if task_id in known:
                children.append(known[task_id])
                mapped.add(task_id)
            elif task_id in tasks:
                t = tasks[task_id]
                children.append({**t, 'recorded': True, 'planned_owner': None})
        requirements.append({'id': item.get('id'), 'title': item.get('requirement', ''),
                             'gate': item.get('gate', ''), 'items': children,
                             'unresolved_links': [i for i in ids if i not in known and i not in tasks]})
    return {'specifications': specifications, 'plan': {k: row[k] for k in ('id','state','version','revision')},
            'requirements': requirements, 'blocks': blocks,
            'unmapped': [b for b in blocks if b['id'] not in mapped]}
