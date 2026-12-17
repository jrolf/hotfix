---
name: adversarial-verification
roles: [verifier]
trigger: Independent diff audit, sibling-module invariant checks, and regression probing
---

- Run `git_diff` first to inspect every added, removed, and modified line against the task objective and locked contracts.
- Search callers and sibling modules via `grep` and `read_slice` to verify no implicit contract or edge case was broken by the patch.
- Execute the project's test suite and targeted checks of the exact behaviors the task names via `run_checks`.
- Return `"passed": false` whenever any test fails, any caller remains unmigrated, or a required behavior is wrong, citing exact `file:line` locations and the one fix in `next_action`.
