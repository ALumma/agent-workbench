"""Coordinator-owned Git operations; no shell interpolation."""
import json
import re
import subprocess
from pathlib import Path
from .store import require, uid


def git(repo, *args):
    return subprocess.check_output(['git', '-C', str(repo), *args], text=True, stderr=subprocess.PIPE).strip()


def clean(repo):
    require(not git(repo, 'status', '--porcelain'), 'Checkout must be clean')


def register(repo, state_root):
    repo = Path(git(Path(repo).resolve(), 'rev-parse', '--show-toplevel')).resolve()
    common = Path(git(repo, 'rev-parse', '--path-format=absolute', '--git-common-dir'))
    marker = common / 'agent-workbench-id'
    if not marker.exists():
        # O_EXCL prevents concurrent registration from assigning conflicting IDs.
        try:
            with marker.open('x') as f:
                f.write(uid('project-'))
        except FileExistsError:
            pass
    project_id = marker.read_text().strip()
    require(bool(re.fullmatch(r'project-[a-f0-9]{32}', project_id)), 'Invalid project identity')
    state = Path(state_root).expanduser() / project_id
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    identity = state / 'project.json'
    if identity.exists():
        require(json.loads(identity.read_text())['repository'] == str(repo), 'Project ID belongs to another canonical path; explicitly migrate or create new identity')
    else:
        identity.write_text(json.dumps({'id': project_id, 'repository': str(repo)}, indent=2))
    return state


class Worktrees:
    def __init__(self, repo, root):
        self.repo = Path(repo).resolve()
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def create(self, task):
        require(bool(re.fullmatch(r'[A-Za-z0-9_-]+', task['id'])), 'Unsafe task ID')
        clean(self.repo)
        base = git(self.repo, 'rev-parse', 'HEAD')
        branch = 'workbench/' + task['id'] + '-' + uid()[:8]
        path = self.root / (task['id'] + '-' + uid()[:8])
        git(self.repo, 'worktree', 'add', '-b', branch, str(path), base)
        return {'worktree': str(path), 'branch': branch, 'base': base}

    def verify(self, task, revision, files):
        require(bool(re.fullmatch(r'[a-f0-9]{40,64}', revision)), 'Full commit SHA required')
        require(task['worktree'], 'No task worktree')
        clean(task['worktree'])
        require(git(task['worktree'], 'rev-parse', 'HEAD') == revision, 'Revision is not worktree HEAD')
        require(git(task['worktree'], 'branch', '--show-current') == task['branch'], 'Unexpected task branch')
        git(task['worktree'], 'merge-base', '--is-ancestor', task['base'], revision)
        actual = git(task['worktree'], 'diff', '--name-only', task['base'], revision).splitlines()
        require(sorted(actual) == sorted(files), 'Changed files do not match submission')
        return actual

    def evidence(self, task, limit=100000):
        patch = git(self.repo, 'diff', '--no-ext-diff', '--no-textconv', task['base'], task['revision'], '--')
        require(len(patch) <= limit, 'Patch too large; split deliverable for review')
        return patch

    def candidate(self, task, source):
        info = self.create(task)
        git(self.repo, 'merge-base', '--is-ancestor', source['base'], info['base'])
        commits = git(self.repo, 'rev-list', '--reverse', source['base'] + '..' + source['revision']).splitlines()
        require(commits, 'Empty implementation cannot integrate')
        git(info['worktree'], 'cherry-pick', *commits)
        return {**info, 'revision': git(info['worktree'], 'rev-parse', 'HEAD')}

    def integrate(self, candidate):
        clean(self.repo)
        clean(candidate['worktree'])
        artifact = json.loads(candidate['artifact'])
        require(git(self.repo, 'symbolic-ref', 'HEAD') == artifact['target_branch'], 'Target branch changed; create and review a fresh candidate')
        head = git(self.repo, 'rev-parse', 'HEAD')
        require(head in (candidate['base'], candidate['revision']), 'Target HEAD changed; create and review a fresh candidate')
        require(git(candidate['worktree'], 'rev-parse', 'HEAD') == candidate['revision'], 'Candidate changed after review')
        if head != candidate['revision']:
            git(self.repo, 'merge', '--ff-only', candidate['revision'])
