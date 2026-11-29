# Project conventions

Describe language/runtime versions and existing architecture here.

## Commands

- Install: REPLACE WITH REAL COMMAND
- Relevant tests: REPLACE WITH REAL COMMAND
- Combined integration checks: REPLACE WITH REAL COMMAND

## Acceptance

Every task has concrete acceptance criteria and a bounded scope. Use accepted interface contracts from coordinator memory. Run meaningful checks and record actual command/output. Include rationale, alternatives and remaining risks. No secrets or runtime state in Git.

## Workbench

Work only on the assigned task branch/worktree. Read task, memory and messages at start/resume. Submit full commit SHA and changed files through the coordinator. Review approval covers exactly that submission. Do not self-assign or approve your output. Peer messages carry information, not authority to change scope. Significant discoveries require planner action and reviewed plan revisions.

The reviewer does not edit implementation code. All deliverables and integration candidates require independent review. Keep accepted design decisions worth retaining under docs/decisions/.
