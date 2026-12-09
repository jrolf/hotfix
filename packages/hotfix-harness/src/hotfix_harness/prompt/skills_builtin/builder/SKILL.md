---
name: lean-implementation
roles: [builder]
trigger: Surgical, contract-literal code implementation within allowed_paths
---

- Read target lines with `read_slice` immediately before calling `edit` so `oldText` matches uniquely on the first attempt.
- Merge nearby edits in the same function into a single replacement block; never emit overlapping `edits` entries.
- Write the plainest code that meets the contract: clear names, a short docstring, zero unrequested dependencies, validation, or behavior.
- Run the project's tests or a short `/tmp/` script that calls the code the way the task describes via `bash_scoped` after your last edit, and fix what it shows before finishing.
- Stay strictly inside `allowed_paths`; if an outside caller needs attention, report it in `uncertainties` or sub-delegate to `scout`.
- On chained multi-substep or scientific problems, persist and numerically test the first 1-2 substeps on disk before implementing downstream substeps so shapes, signs, and conservation laws are verified early.

