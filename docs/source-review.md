# Supplemental source review and disposition

A separate tool-free OpenCode/Studio reviewer examined coordinator source bundle SHA256 `9f1661c79092a2e5feb58ef9457f9a38ac3278ac557d109384ed26696c007c8a`. Its private report is `/private/tmp/awb-code-review-6ty8tewz/review.json`. It could not edit code or run shell commands. This was an advisory source review, separate from the actual mandatory plan/implementation/integration reviews exercised by the disposable workflow.

The model returned changes_requested. Findings were assessed rather than applied blindly:

- **Worker idle without start_task:** disputed. The failure transition occurs only after an actually dispatched native turn returns idle, not while the reservation is queued. A worker that fails to start or submit its block is incomplete, never accepted. `test_partial_worker_idle_is_failed_not_accepted` covers the intended behavior.
- **No automatic queued dispatch after restart:** intentional conservative recovery. Operator resume is documented and reattaches by durable execution ID. Queued reservations can be resumed; uncertain ones require inbox/history reconciliation. Tests cover queued restart without duplicate send. No claim of unattended automatic restart recovery is made.
- **Superseding an approved revision:** invalidating approval on resubmission is required behavior, so no changes_requested prerequisite was added. The associated audit concern was valid: immutable submission/artifact history was added, including plan documents and test evidence. Reviews retain their exact revision/version. Tests verify that a resubmission preserves the prior evidence and cannot inherit approval.
- **Integration source ancestry:** strengthened. Candidate preparation now requires the reviewed source base to be an ancestor of the current integration base. A disconnected target history is rejected. Combined tests and separate exact-candidate review are still required.
- **Serialized integration on target HEAD:** intentional; conservative rejection is documented and tested, including recovery when Git fast-forward succeeded before the database commit.
- **Uncertain requests retain capacity:** intentional. Timed expiry cannot prove an external model stopped; operator interruption/reconciliation releases capacity only after confirmation. This favors avoiding duplicate actions over unattended liveness.

Additional local inspection added duplicate-start locking, one recovery waiter per execution, atomic queued cancellation, and new native sessions when workers move to different task worktrees. These are regression-tested.

The reviewed bundle was subsequently changed. Its result is not approval of the final source revision. Final verification consists of the documented regression suite, private CLI/catalog checks, and the passing real Studio role workflow. An arbitrary-project unattended planner run and hostile-agent OS sandboxing remain outside the demonstrated scope.
