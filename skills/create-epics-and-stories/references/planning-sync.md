# Planning Artifact Reconciliation

`{planning_artifacts}/epics.md` is the canonical plan for epic and story scope. It is a maintained project artifact, not a one-time generation output.

At the end of planning, implementation, and review work, compare the accepted outcome with the plan. Check requirements and scope, story titles and acceptance criteria, dependencies, and epic completion. Reconcile only changes supported by accepted requirements or implementation evidence.

- If a requirement, scope boundary, acceptance criterion, dependency, or epic/story status changed, update the affected planning entry in the same workflow run. Keep story records and sprint status aligned where applicable.
- If no planning change is warranted, state that the plan was checked and remains accurate. Do not make a cosmetic edit to imply synchronization.
- If `epics.md` is missing, stale, or conflicts with an unresolved product decision, report the exact gap and route to `create-epics-and-stories` or `correct-course`. Do not invent or silently approve scope.
- In `correct-course`, carry approved proposal changes into the affected planning artifacts before closing the workflow. A proposal alone does not synchronize the plan.
- In implementation and code review, reconcile the plan after accepted implementation/review outcomes. Record code-only deviations as evidence for the next planning decision; do not promote them into requirements without approval.

Report which artifact and section changed, or explicitly report that no update was needed.
