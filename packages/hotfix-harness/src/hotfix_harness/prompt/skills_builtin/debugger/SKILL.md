---
name: root-cause-isolation
roles: [debugger]
trigger: Reproducing failures, isolating causal mechanisms, and applying surgical fixes
---

- Run the failing test or minimal reproduction first via `bash_scoped` to observe the exact traceback and failure state.
- Use `search_artifact` on large test logs and `grep` + `read_slice` to trace values from failure site back to origin.
- Test one causal hypothesis at a time; eliminate the defect mechanism rather than adding symptom workarounds.
- Re-run both the reproduction and surrounding unit suite via `bash_scoped` to confirm zero regressions.
