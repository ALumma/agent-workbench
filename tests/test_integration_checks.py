import sys
from pathlib import Path

from coordinator.store import GateError
from coordinator.git import git
from test_workflow import WorkflowFixture, SPEC, P, W


class MechanicalIntegration(WorkflowFixture):
    def candidate(self, file='code.txt'):
        self.plan()
        self.assigned()
        self.op(W, 'start_task', 'code')
        source = self.task('code')
        target = Path(source['worktree']) / file
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text('reviewed implementation\n')
        git(source['worktree'], 'add', file)
        git(source['worktree'], 'commit', '-qm', 'implement')
        self.op(W, 'submit_work', 'code', revision=git(source['worktree'], 'rev-parse', 'HEAD'),
                files=[file], tests=['source tests pass'], rationale='Implementation', risks=[])
        self.review_accept('code')
        self.call(P, 'create_task', task_id='candidate', kind='integration', title='Integrate',
                  spec=SPEC, dependencies=['code'])
        self.op(P, 'prepare_integration', 'candidate', source_task='code')
        self.op(P, 'submit_integration', 'candidate', tests=['initial combined checks'], risks=[])
        self.e.integration_checks = [[sys.executable, '-c', "print('actual combined check')"]]
        self.e.mechanical_integration_paths = ['code.txt', 'include/**']

    def test_exact_low_risk_patch_is_checked_then_accepted(self):
        self.candidate()
        result = self.op(P, 'check_integration', 'candidate')
        self.assertFalse(result['requires_review'])
        self.assertEqual(self.task('candidate')['state'], 'approved')
        self.op(P, 'accept_task', 'candidate')
        self.op(P, 'integrate', 'candidate')
        self.assertEqual((self.repo / 'code.txt').read_text(), 'reviewed implementation\n')
        with self.store.connect() as db:
            author = db.execute("SELECT author FROM reviews WHERE task='candidate'").fetchone()[0]
        self.assertEqual(author, 'coordinator:checks')

    def test_failed_combined_checks_do_not_approve(self):
        self.candidate()
        self.e.integration_checks = [[sys.executable, '-c', 'raise SystemExit(1)']]
        result = self.op(P, 'check_integration', 'candidate')
        self.assertTrue(result['requires_review'])
        self.assertEqual(self.task('candidate')['state'], 'awaiting_review')

    def test_interfaces_require_second_review_even_when_allowlisted(self):
        self.candidate('include/api.hpp')
        result = self.op(P, 'check_integration', 'candidate')
        self.assertTrue(result['requires_review'])
        self.assertEqual(self.task('candidate')['state'], 'awaiting_review')

    def test_target_advance_prevents_automatic_approval(self):
        self.candidate()
        (self.repo / 'other.txt').write_text('concurrent change\n')
        git(self.repo, 'add', 'other.txt')
        git(self.repo, 'commit', '-qm', 'advance target')
        with self.assertRaisesRegex(GateError, 'Target advanced'):
            self.op(P, 'check_integration', 'candidate')
        self.assertEqual(self.task('candidate')['state'], 'awaiting_review')

    def test_unconfigured_policy_keeps_independent_review(self):
        self.candidate()
        self.e.integration_checks = []
        self.assertTrue(self.op(P, 'check_integration', 'candidate')['requires_review'])
        self.assertEqual(self.task('candidate')['state'], 'awaiting_review')
