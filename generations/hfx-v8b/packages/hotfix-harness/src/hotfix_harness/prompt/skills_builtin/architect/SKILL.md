---
name: contract-design
roles: [architect]
trigger: Plain-data interface contracts and cross-module boundary invariants
---

- Map coupled callers and callees with `repo_map` and `grep` before locking any interface shape.
- Define plain-dict and plain-list data contracts with explicit string keys, defaults, and error semantics; avoid speculative wrapper classes.
- Assign clear non-overlapping module ownership in `covered_modules` so downstream builders never collide.
- Save the final contract via `write_contract` with concrete, testable `invariants` and cite the returned `contract_*` artifact ID.
