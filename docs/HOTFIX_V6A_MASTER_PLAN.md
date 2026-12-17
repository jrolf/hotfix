# Hotfix V6a (`hfx-v6a`) Master Plan

Status: engineering implementation of the decision spine on the V5d build (2026-12-09). Base build: V5d (`0.9.0`, branch `v5d`, adapter `hfx-v5d`), certified at the seam level in [V5D_CERTIFICATION_READOUT.md](V5D_CERTIFICATION_READOUT.md). Active build: V6a (`0.10.0`, branch `v6a`, adapter `hfx-v6a`, selection alias `hotfix-0.10`). Seam readout: [V6A_CERTIFICATION_READOUT.md](V6A_CERTIFICATION_READOUT.md). Predecessor: [HOTFIX_V5D_MASTER_PLAN.md](HOTFIX_V5D_MASTER_PLAN.md). Physics that still bind: [HOTFIX_V5C_MASTER_PLAN.md](HOTFIX_V5C_MASTER_PLAN.md) and [SAGE50_V2_FORENSICS_AND_V5_PHYSICS.md](SAGE50_V2_FORENSICS_AND_V5_PHYSICS.md).

## 1. Goal

V6a makes the next move of an agent a recorded judgment, then lets tools fill in arguments only inside that judgment. `thoughtflow.DECIDE` and `thoughtflow.THOUGHT` become the metacognitive spine of the harness. Native tool calls stay the actuation channel. They stop being the place where a model quietly chooses the kind of move, the moment to stop, or the specialist to wake.

SAGE remains a measurement surface. A full `SAGE-50-V1` cell is not the implementation gate. The ship gate is that every specialist close, and every phase change that is enabled, leaves a decision record a later cell can audit, without regressing the V5c pre-edit token share or the prefix cache.

## 2. Design stance

Keep the V5d spine intact. Lanes A/B/C/T, scout-fronted Lane B, narrowed leases, the shell rewrite, failure-typed repair, frozen builds, scratch roots, the memory watchdog, rich handoffs, the six-value evidence ladder, `verify_recipe`, the acceptance-author profile split, long-result spill, and the session handoff ledger all stay. Depth stays 2. No new default roles. No default parallel builders. No recursive planner.

Add a four-way cut and enforce it in code:

| Kind of step | What it decides | Primitive | V6a owner |
| --- | --- | --- | --- |
| Judgment | A finite answer the harness owns: phase, role, stop, repair disposition | `DECIDE` | Harness, one named call per judgment |
| Structured cognition | An open but validated shape: scout map, handoff, epoch checkpoint, contract body | `THOUGHT` with `output_schema` | Harness schemas, library retry and parse |
| Argument | Open text a schema must constrain: edit span, grep pattern, test command | `TOOL` inside a bound `allow` set | Unchanged tool implementations |
| Policy | Lanes, leases, clocks, admission, scrubbing, the 4-zone compiler | Plain Python | Stays in `hotfix_harness` |

The specialist runtime becomes a beat machine. Doctrine, or a cheap `DECIDE`, names the move class. `MMUAgent` is rebound so `allow` contains only the tools of that class. One actuation beat runs, including a parallel batch of reads when the class is `read` or `localize`. The observation lands on the same `MEMORY`. A closing `THOUGHT` writes the handoff. The outer sequence stays ordinary Python in `roles/specialists.py` and `roles/strategist.py`, because the stage clock, warm handles, and handoff ledger already trace it.

A decision the model must see on the next beat is compiled into Zone 4, the volatile tail, as a single replacement line for the current beat. It is not appended into Zone 3. Zone 1 and Zone 2 stay byte-stable. The durable record is the `MEMORY` variable and a `hotfix_decision` trace event, not a growing assistant transcript.

Refuse `PLAN`, `PlanActAgent`, and `ReflectAgent` as the V6a control model. An open action list the model then executes is the recursive planner V5 retired. Self-critique inside the builder memory is a weaker boundary than the clean-room critic. Refuse moving the 4-zone MMU, path leases, the draft gate, or the stage clock into ThoughtFlow. Refuse a phase decision that is another full pass of the coding model over the specialist transcript. That would buy structure by spending the budget V5c exists to protect.

## 3. What V5d already settled

These behaviors are inputs to V6a. Slices that rewrite them have missed the base.

- Shape-based routing. `select_workspace_lane` chooses A, B, or T from workspace shape. `classify_turn_routing` returns `single_specialist` whenever a workspace env dict is present and no decision model runs. The fast path then executes that lane in Python.
- Handoffs. Scout, builder, debugger, critic, and acceptance author persist `status`, `what_changed_or_found`, `evidence`, `verification_level`, `notes_concerns_deviations`, `brief_feedback`, and `suggested_follow_ups`. Missing model fields are filled by the harness. Synthetic failure handoffs exist when a stage ends without a parseable verdict.
- Evidence ladder. `behavior_verified`, `targeted_test_verified`, `deterministic_only`, `verifier_blocked`, `verifier_failed`, `inconclusive`. `verifier_blocked` does not enter warm repair.
- Delegation caps, stated in the role disposition so `--bare` still shows them: prefer 0 extra scouts inside a valid lease, at most 2 scouts and 1 debugger per builder.
- Draft pressure. `phase_governor.evaluate_phase_governor` emits at most one `COMMIT_DRAFT` or `COMMIT_DRAFT_HARD` notice. Under eval, the draft gate can narrow tools. The notice itself does not bind `allow`.
- Specialist close. `deterministic_fast_path_verdict` defaults true. A trailing JSON scrape in `roles/specialists.py` is the hot path. `THOUGHT` runs as a verdict fallback for `verifier` only. Other roles synthesize a dict when the scrape fails.
- Epoch compression already uses `THOUGHT` correctly in `mmu/epoch.py`: `output_schema`, `hold_msg=True`, `template_mode="substitute"`, then a check of `epoch_checkpoint_outcome["ok"]`.
- `MMUAgent._process_calls` is a full override of `thoughtflow.AGENT` so concurrent-safe tools share a pool and several `delegate_task` calls coalesce into one wave. Write-ahead answers and suspension stay. `policy=` and `budget=` are accepted and never passed by callers.

## 4. Diagnosis

Three layers decide a turn today. Only the first is stable across models.

Policy is a program: lanes, leases, the stage clock, admission. It stays.

Metacognition is advice. Role prompts tell the builder to plan briefly, write early, and batch reads. The phase governor appends a Zone 4 notice and hopes. Green-closure nudges and the batching reminder work the same way. The draft gate is the one place the harness actually changes the tool menu, and it does so from a clock rather than from a recorded judgment.

Actuation is an open menu. `execute_specialist_loop` builds an `MMUAgent` with `allow` set to every tool of the role and `max_iterations` in the dozens. The provider returns `tool_calls` on a side channel. No tool call means stop. Which tool, whether to delegate, and whether to stop are the same kind of event. `{name}_outcome` counts calls. It does not record the choice, the legal alternatives, or why the harness accepted them. Models differ in how readily they emit a given tool. That difference becomes the control policy.

`DECIDE` is present and inert. `build_session` constructs a `DM` only when `decision_provider` is set, and that key is not in the default config. `build_dm` always returns `DM.from_llm(llm)` after a provider-name check. It never constructs `DM("provider:model")`. `classify_turn_routing` passes that object as `dm=`. `DECIDE.__init__` reads `llm` or `model` and stores unknown keywords on the thought config. The decision model is ignored. If the flag were turned on anyway, a generative classification could return `planned_dag` and skip the lane machine V5c put in charge.

`DELEGATE.dispatch_many` in Mode A runs runners on an empty `MEMORY()` and the gateway reads a side dict. The library's merge-back and `delegation_log` are discarded. That is a thread pool. V6a does not pretend otherwise and does not spend a slice re-homing it.

The private helper `thoughtflow._util.extract_balanced_json` is the verdict parser. The structured-output primitive that exists for this job runs only as a fallback.

## 5. Principles

P1. A judgment is a named `DECIDE` with a harness-owned choice list, a `default`, and a stored `{name}_outcome`. Doctrine ("write early", "prefer zero extra scouts", "do not warm-repair a blocked verifier") is that default. The outcome `source` distinguishes `model` from `default`, `low_confidence`, `abstain`, and `error`.

P2. A structured cognition is a named `THOUGHT` with `output_schema`, `hold_msg=True`, `template_mode="substitute"`, `include_history=False`, and `max_retries` of 1 unless a slice says otherwise. Success is `outcome["ok"]`. The JSON scrape and the synthetic handoff filler are the rescue path when `ok` is false. They are not a parallel success path.

P3. Arguments stay on `TOOL`. A phase decision never produces a patch, a grep pattern, or a shell command. After the decision, the actuation beat may emit multiple tool calls, and read-class calls still run concurrently. `concurrent_safe` batching from V5 stays inside the class.

P4. No generative call is inserted before the first edit on lane A, and none is inserted before the scout's first read on lane B. The first beat's move class is doctrine in Python (`source` `doctrine`) from the lane, the lease, and whether a draft exists. The first model `DECIDE` runs only after an observation exists. Closing thoughts run after the tool loop, once, on a bounded evidence tail.

P5. A phase `DECIDE` is a small call. `include_history=False`. The prompt sees a compact state dict, not the specialist transcript. Output is one choice. When `decision_provider` names a real decision model, that client is passed as `llm=` (or `model=`). Otherwise the call uses `DM.from_llm` on the role's LLM and still passes that adapter as `llm=`. The coding model spends its transcript calls on actuation.

P6. Python policy wins when it already knows the answer. `verifier_blocked`, lease intersection, hop ceilings, and the numeric delegation caps short-circuit the model. A `DECIDE` runs only for a residual categorical question. Its `default` is the policy answer, so a thin margin or a parse failure cannot override the ladder or the caps.

P7. Every enabled judgment appends one object to the specialist `decision_log` and emits `hotfix_decision`. The compiler shows only the latest decision line in Zone 4. Replay tests for a slice that enables a judgment use `LLM.cassette` or `ReplayDM` for that call. A hand-rolled stub LLM is not sufficient for a new decision seam.

P8. ThoughtFlow receives the general mechanisms. The harness keeps the coding policy. Library work is requested in parallel and is not a blocker for slices 1 through 7. `MMUAgent._process_calls` stays until upstream parallel batches exist.

## 6. Beat contract

`run_specialist_beat` is the shape of `execute_specialist_loop` after slice 3. It is Python, not a `WORKFLOW` and not a `PLAN`.

State passed into a phase `DECIDE` (string keys only):

| Key | Meaning |
| --- | --- |
| `role` | Specialist role name |
| `lane` | `A`, `B`, `C`, `T`, or `readonly` when known, else empty |
| `beat` | 1-based actuation beat index |
| `has_draft` | Whether this run has mutated a workspace file |
| `checks_since_edit` | Count of check commands since the last edit |
| `last_tool` | Name of the last tool, or empty |
| `last_observation` | At most 800 characters of the last tool result, secrets already scrubbed |
| `lease_valid` | Whether the current lease still covers the named targets |
| `scout_calls` | Extra scout delegations already spent by this builder |
| `debugger_calls` | Debugger delegations already spent by this builder |
| `budget_pressure` | Max of wall ratio and token ratio, 0 when unknown |
| `governor_cue` | `COMMIT_DRAFT`, `COMMIT_DRAFT_HARD`, or empty |

Choice lists:

| Role | Choices | Doctrine default before any model call | Doctrine default after an observation |
| --- | --- | --- | --- |
| `builder`, `debugger` | `read`, `edit`, `verify`, `delegate`, `stop` | `edit` when the contract names paths or lane is A and the workspace is at or under the scout threshold; otherwise `read` | `edit` when `has_draft` is false and the governor cue is `COMMIT_DRAFT` or `COMMIT_DRAFT_HARD`; `verify` when `has_draft` is true and `checks_since_edit` is 0; otherwise the model's choice if `source` is `model` |
| `scout`, `researcher` | `localize`, `read`, `stop` | `localize` | `stop` when the beat index is at the role's iteration ceiling minus one, so the closing thought still runs |
| `architect` | `read`, `stop` | `read` | `stop` at the same ceiling rule |
| `verifier` (completion critic) | `verify`, `stop` | `verify` | `stop` after one probe beat |
| Hop 0 strategist, only when the fast path did not handle the turn | `answer`, `delegate`, `ask`, `stop` | `delegate` for a mutating coding task; `answer` for a readonly conceptual turn | unchanged, and `planned_dag` is not a choice |

`delegate` is absent from the builder choice list while `lease_valid` is true, unless `scout_calls` is still under 2 and the last observation names a path outside the lease. `delegate` is absent once `scout_calls` is 2 or `debugger_calls` is 1. The cap is enforced by removing the choice, not by prompting.

Tool classes bound into `allow` for that beat:

| Class | Tools |
| --- | --- |
| `localize` | `grep`, `find`, `ls`, `repo_map`, `repo_outline`, `ast_search` |
| `read` | `localize` tools plus `read_slice`, `search_artifact`, `inspect_artifact_meta` |
| `edit` | `edit`, `write`, and `read_slice` so a surgical edit can re-read the span it is changing |
| `verify` | `bash_scoped`, `run_checks`, `git_diff` |
| `delegate` | `delegate_task` only, and only after the role `DECIDE` and the contract `THOUGHT` in section 8 have both stored `ok` outcomes |
| `answer` | no tools; one assistant message |
| `ask` | no tools; `memory.suspend` with the question |
| `stop` | no actuation; run the closing `THOUGHT` |

`bash_scoped` is not in `read` or `localize`. The V5 shell governor remains the backstop for any beat that still has the shell. A `verify` beat is the only builder beat that offers it.

Zone 4 line, replaced every beat, never appended:

```text
Decision beat 4: edit (source=doctrine, cue=COMMIT_DRAFT). Tools: edit, write, read_slice.
```

The line carries the choice, the source, and the tool names. It does not carry the chain of prior decisions. Prior decisions remain on `decision_log`.

## 7. Decision record

Each judgment appends one plain dict. The same shape is used for a doctrine beat that skipped the model.

| Field | Required | Notes |
| --- | --- | --- |
| `kind` | yes | Always `decide` |
| `name` | yes | Stable id: `builder_phase`, `scout_close`, `repair_disposition`, `delegate_role`, `delegate_contract`, `turn_route` |
| `beat` | yes | Integer, 0 for a close or a route that is not inside a beat loop |
| `choice` | yes | The string or bool that was applied |
| `source` | yes | `model`, `doctrine`, `default`, `low_confidence`, `abstain`, `policy`, `error` |
| `allow` | yes | Tool names bound for the following beat, or an empty list |
| `margin` | yes | Float, or null on the generative path when the client has no distribution |
| `confidence` | yes | Float, or null for the same reason |
| `reason` | yes | One short string. Doctrine beats name the rule (`commit_draft`, `lease_valid`, `verifier_blocked`). Model beats store the outcome note, clipped |
| `usage` | yes | The call's usage dict, or zeros when no call ran |

`source=policy` means Python short-circuited and no model was called. `source=doctrine` means the first beat or a low-margin fallback used the table in section 6. Both must be distinguishable in a later audit from `source=model`.

The specialist memory stores the list at `decision_log`. The trace event is `hotfix_decision` with that object, secret-scrubbed. Session metrics gain `phase_calls`, `phase_prompt_tokens`, and `phase_completion_tokens`, counted apart from actuation `calls`. A cassette of a phase call is keyed by `name` plus the state dict so a replay miss is loud.

## 8. Workstreams

W1. Repair the `DECIDE` slot without changing default routing. `classify_turn_routing` passes any decision client as `llm=`. `build_dm` grows a real constructor path: when `decision_provider` and `decision_model` are both set, build `DM("provider:model")` with the existing policy check and secret lookup; when only the provider flag is set, keep `DM.from_llm` and pass that adapter as `llm=`. The call sets `default="single_specialist"` and does not include `planned_dag` in `choices`. The flag stays off in default config. Unit test: a fake `DM` passed the way `build_session` will pass it is the object `DECIDE` invokes, and a low-confidence result still returns `single_specialist`.

W2. Close every specialist with a `THOUGHT`. One closing thought per role, `include_history=False`, evidence tail plus the contract, `max_retries=1`. Scout's schema is the span map V5c already asks for in the prompt (`status`, `summary`, `spans`, `evidence`, `test_command`, `artifacts_written`, `uncertainties`), capped at 8 spans. Builder, debugger, and acceptance author use the V5d handoff schema. Verifier uses the three-key object (`passed`, `reason`, `next_action`) and `normalize_verifier_verdict` still maps it onto the stored verdict. The epoch checkpoint thought is left as it is. On `outcome["ok"]`, that object is the verdict and `persist_handoff` runs on it. On failure, today's scrape and `synthesize_failure_handoff` run unchanged. Delete the direct `thoughtflow._util` import once the rescue path no longer needs it. `deterministic_fast_path_verdict` flips meaning: true means "scrape is rescue only", which is the new default. Scout's extra synthesis chat, the one that calls no tool, inside `execute_specialist_loop` becomes this closing thought, so there is one synthesis seam.

W3. Bind builder and debugger phases. New module `roles/beats.py` holds the choice table, the doctrine function, the state builder, and the `allow` map. `execute_specialist_loop` calls it. Config `enable_phase_decide` defaults false until this slice's tests pass, then defaults true for `phase_decide_roles` defaulting to `["builder", "debugger"]`. Other roles keep today's single `MMUAgent` until a later slice adds them. The first beat is doctrine and makes no model call (P4). Later beats call `DECIDE` only when `enable_phase_decide` is true. The phase governor stops injecting `COMMIT_DRAFT` notice text once the cue is consumed as a doctrine default; the cue event `hotfix_pacing_reminder` still fires so existing telemetry stays. The draft gate's tool narrowing remains as a hard overlay: a beat may not re-add a tool the gate removed. Read beats still batch. Measure `phase_calls` and pre-edit token share on the playtest before widening `phase_decide_roles`.

W4. Stop is a judgment. A provider message with no `tool_calls` is not by itself the end of the specialist. The beat machine treats that message as an observation and runs the phase `DECIDE` with `stop` available. `stop` from doctrine or from the model ends actuation and runs W2. A model that merely forgot a tool call on a beat whose doctrine is `edit` or `verify` does not end the run. Cap this rescue: at most one such continuation per specialist, then `stop` with `source=doctrine` and reason `empty_tool_turn`. This is the control V6a takes back from model-specific end-of-turn habits.

W5. Split delegation. `delegate_task` leaves the always-on tool list for roles in `phase_decide_roles`. It is offered only on a `delegate` beat. That beat is two calls, then Python. `DECIDE` name `delegate_role` chooses among the registry names that pass the cap and the lease rule, `default` empty meaning "do not delegate". `THOUGHT` name `delegate_contract` fills the task-contract schema. `AdmissionGateway.dispatch_contracts` then does what it does today: hop ceiling, lease intersection, idempotency, worktrees. A contract thought that fails validation does not dispatch. The numeric caps remain the ones V5d wrote into the role disposition. The fast path does not go through this split. Hop 0, when it runs, uses the same two calls inside the strategist rather than an open `delegate_task` argument object. `update_work_graph` stays a tool in V6a. Folding it into a thought is a later cleanup, not this slice.

W6. Repair disposition. `run_verify_repair_rounds` already has the ladder. When the ladder value is `verifier_blocked` or a deterministic pass, record `source=policy` and do what V5d does. Call `DECIDE` name `repair_disposition` only when the critic result is `inconclusive`, `partial`, or missing `verification_level`. Choices: `accept`, `warm_repair`, `blocked`. Default is the ladder's conservative mapping (`inconclusive` and `partial` do not start warm repair unless the deterministic checks failed on a file the builder wrote). `verifier_failed` with a failing check still starts warm repair, as V5d. The decision record is the audit trail the V5c critic never had.

W7. Records, Zone 4, and replay. Implement section 7. `mmu/compiler.py` gains a Zone 4 slot fed by the latest `decision_log` entry and nothing older. Tests in `packages/hotfix-harness/tests/test_v6a_decisions.py` cover: the `dm=` bug cannot recur, doctrine first beat makes zero model calls, a `COMMIT_DRAFT` cue rebinds `allow` to the edit class, a `verifier_blocked` ladder value makes zero disposition calls and does not repair, a scout close thought feeds `persist_handoff`, a cassette replay of `builder_phase` returns the recorded choice, and a decision line in Zone 4 does not change the Zone 1 and Zone 2 byte prefix across two beats. Adapter `hfx-v6a` registers beside `hfx-v5d` and expands from `hotfix-0.10`, forged version `v6a`, same eval flags as `hfx-v5d` (`eval_enforcement` and full token budget). Playtest scenario `playtests/scenarios/phased_edit.json` on `fixtures/ledger_app`: one builder beat sequence whose trace contains `hotfix_decision` with `source` `doctrine` on beat 1 and a closing handoff. Host scripted, no live model required for the scenario's structural assertions. A certification note `docs/V6A_CERTIFICATION_READOUT.md` is written at the end of the implementation pass. A full SAGE cell is specified and not launched from this pass.

W8. ThoughtFlow requests, filed as issues against the library and not implemented inside the V6a branch unless the library lands them first. The harness keeps working on the current `thoughtflow` release. Issue bodies are in section 11. No slice deletes `MMUAgent._process_calls` in this version.

## 9. Slice order

Each slice is one reviewable change, tests included, default behavior called out. Later slices assume earlier ones.

| Slice | Work | Default behavior after the slice | Exit |
| --- | --- | --- | --- |
| S0 | Version `0.10.0`, branch `v6a`, adapter `hfx-v6a`, identity tests | Identical to V5d | Identity tests expect `0.10.0` and the new adapter id |
| S1 | W1 slot repair | Routing unchanged while `decision_provider` is unset | Fake `DM` test plus a regression that `planned_dag` is not a choice |
| S2 | W2 closing thoughts | Every specialist runs one closing thought; scrape is rescue | Handoff tests from V5d still pass; a scout with no inline JSON still persists a schema handoff when the thought succeeds, and a synthetic handoff when it fails |
| S3 | W3 builder and debugger phases | `enable_phase_decide` true for those two roles; first beat is doctrine | Zero phase-model calls before the first edit on a lane A fixture; `allow` matches the class; pre-edit token counter on the fixture does not add a call |
| S4 | W4 stop judgment | An empty tool turn continues at most once | A scripted empty assistant turn with doctrine `edit` produces one more edit beat, then a close |
| S5 | W5 delegation split | `delegate_task` only on a `delegate` beat | Lease-valid builder with no out-of-lease path has `delegate` removed; a third scout choice is absent; fast path tests unchanged |
| S6 | W6 repair disposition | Ambiguous critic results get one `DECIDE`; `verifier_blocked` stays policy | V5d ladder tests still pass, plus a no-call assertion on `verifier_blocked` |
| S7 | W7 records, compiler slot, playtest, readout | `hotfix_decision` on every enabled judgment | Prefix-stability test and `phased_edit` playtest |

S3 through S6 each keep a config flag defaulting to the new behavior, with the V5d behavior available by setting the flag false, so a cell can ablate the slice. Flags: `enable_closing_thought` (S2, default true), `enable_phase_decide` (S3, default true, roles list as above), `enable_stop_decide` (S4, default true), `enable_delegate_decide` (S5, default true), `enable_repair_decide` (S6, default true). Ablation flags are for measurement. They are not a second architecture.

## 10. Files

| Path | Slice | Change |
| --- | --- | --- |
| `packages/hotfix-harness/src/hotfix_harness/__init__.py` | S0 | `__version__` `0.10.0` |
| `packages/hotfix-harness/src/hotfix_harness/llm_factory.py` | S1 | `build_dm` real `DM` constructor when `decision_model` is set |
| `packages/hotfix-harness/src/hotfix_harness/session_factory.py` | S1 | Pass the client through so `StrategistSession.dm` is what `DECIDE` will read as `llm` |
| `packages/hotfix-harness/src/hotfix_harness/roles/strategist.py` | S1, S5 | `classify_turn_routing` keyword and choice list; Hop 0 delegation uses the split |
| `packages/hotfix-harness/src/hotfix_harness/roles/specialists.py` | S2, S3, S4 | Closing thought is the success path; beat loop replaces the unbounded menu for opted-in roles |
| `packages/hotfix-harness/src/hotfix_harness/roles/beats.py` | S3 | New. Choice table, doctrine, state, `allow` map, decision-log append |
| `packages/hotfix-harness/src/hotfix_harness/roles/phase_governor.py` | S3 | Cue remains; notice text is suppressed when the cue is consumed as doctrine |
| `packages/hotfix-harness/src/hotfix_harness/roles/handoffs.py` | S2, S6 | Closing-thought schema shared with the handoff filler; disposition helper beside the ladder |
| `packages/hotfix-harness/src/hotfix_harness/mmu/compiler.py` | S7 | Zone 4 decision line, prefix unchanged |
| `packages/hotfix-harness/src/hotfix_harness/roles/mmu_agent.py` | S4 | Empty tool turn reports a status the beat loop can see; `_process_calls` override stays |
| `packages/hotfix-harness/src/hotfix_harness/config.py` | S1 to S6 | Flags in section 9, all documented in the module header |
| `packages/hotfix-harness/tests/test_v6a_decisions.py` | S1 to S7 | New seam tests |
| `packages/hotfix-coder/playtests/scenarios/phased_edit.json` | S7 | Host scenario |
| `repos/sage-bench` adapter registration | S0 | `hfx-v6a` beside `hfx-v5d`, same enforcement flags, forged version `v6a` |
| `docs/V6A_CERTIFICATION_READOUT.md` | S7 | Written when the pass ends, same role as the V5d readout |

`mmu/epoch.py` is not edited except if a shared schema helper would otherwise be duplicated. `tools/*.py` are not rewritten. Their classes are selected, not redesigned.

## 11. ThoughtFlow requests

File these against the ThoughtFlow repo. V6a does not vendor a fork and does not block on the answers. Each request names the harness code that becomes deletable if the library grows the seam.

1. **`dm` as an alias of `model` on `DECIDE`.** `DECIDE.__init__` already pops `model` into `llm`. Pop `dm` the same way. The V6a call site will use `llm=` regardless, and the alias is so the next caller does not repeat the inert-keyword bug. Harness code that goes away: the comment and the regression test that exist only to lock the keyword.

2. **`TOOL.concurrent_safe` and parallel batches in `AGENT._process_calls`.** Honor a boolean on the tool. A contiguous run of safe calls executes together. Results are written back in request order, every `tool_call_id` answered, write-ahead preserved. Unsafe calls stay serial. Harness code that goes away: the thread-pool half of `MMUAgent._process_calls`. The `delegate_task` coalescer stays in the harness, because coalescing contracts is product policy.

3. **`closing_thought` on `AGENT`.** Optional `THOUGHT` run once when the loop would finish on `max_iterations`, `budget_exhausted`, or a tool turn with empty content. Store its result as `{name}_result` and record its outcome beside the agent outcome. Harness code that goes away: the scout-only extra synthesis chat, once W2's closing thought can be this hook. Until the hook exists, W2 calls `THOUGHT` directly, which is the supported contract.

4. **`phased_tool_loop` helper.** Signature conceptually `phased_tool_loop(memory, llm, phase_decide, tools_by_phase, on_beat, max_beats)`. Each iteration runs the `DECIDE`, expects the caller to have set `default`, rebinds `allow`, runs one native beat, and stops on `stop` or a budget. Decisions use the existing `{name}_outcome` record. Harness code that stays even after this lands: the doctrine table, the lease caps, and Zone 4 compilation. Those are Hotfix policy. The helper only removes the beat plumbing.

5. **Normalized decision event for a tool executed inside `allow`.** When `AGENT` runs a tool, append a `kind=decide` record whose choice is the tool name, whose alternatives are the current `allow` list, and whose `source` is `model`. V6a will write this record itself in `beats.py` for phase judgments. The library record is for the actuation inside the beat, so a SAGE audit can read phase choice and tool choice as one log. Provider `tool_calls` stay the wire format.

6. **`policy` ask suspends, matching approval.** The stock `policy` callable and `memory.suspend` plus `decision=` resume already exist. Document the pattern for "ask" as suspend-and-resume, and make a policy mode `ask` suspend the run instead of requiring each consumer to invent it. Harness follow-up, explicitly not in V6a: compile `PolicyEngine` ask rules down to that callable. Today ask becomes an error string. Capability approval already suspends the session memory. Unifying those is a V6b candidate once the library note is settled.

What will not be requested, because it is this product: the 4-zone compiler, prefix-cache watermarks, sticky user routing, per-call ceilings, path leases, the draft gate, worktree fan-out, the evidence ladder's deterministic rules, and the handoff ledger.

## 12. Gates

| Measure | V6a gate |
| --- | --- |
| Decision record | Every enabled judgment appends one section-7 object with a legal `source` before tools in that beat run |
| First edit on lane A | Doctrine beat, zero phase-model calls before the first mutating tool |
| Closing handoff | Required V5d fields still populated; closing-thought success and rescue failure both persist a handoff |
| `verifier_blocked` | Still does not start warm repair, and the disposition record has `source=policy` |
| Delegation caps | `delegate` choice absent at 2 scouts or 1 debugger, and absent while the lease covers the targets |
| Prefix | Zone 1 and Zone 2 bytes identical across two beats that differ only in the Zone 4 decision line |
| Pre-edit token share | Must not regress past the V5c Docker gate of 20% when a cell is run |
| Phase-call share | Reported. A cell where phase prompt tokens exceed 10% of actuation prompt tokens fails the readout even if AP rose |
| Cache hit rate | Reported against the V5b/V5c band (V5b cell hit rate was 81.7%). A drop of more than 5 points fails the readout |
| Acceptance author | Same profile split as V5d |
| AP / strict pass | Reported, not the ship gate |
| Ablation | Each of `enable_phase_decide`, `enable_stop_decide`, `enable_delegate_decide`, `enable_repair_decide` can be set false and the suite still passes the V5d seam tests |

The implementation pass itself ships when S0 through S7 tests and the host playtest pass. The cell below is how a later eval confirms the token and cache gates. It is not launched by the implementation pass.

Cell `sage50_v2_hfx-v6a_r1_qwen4_35b_a3b` was started on 2026-12-09 on an explicit eval request, on `SAGE-50-V1`, `qwen/qwen4-35b-a3b` pinned to `primeintellect/fp8` with `allow_fallbacks` false, judged by `anthropic/claude-sonnet-5.5` pinned to `anthropic`. Same window as the V5d docket: 600s wall, 60 turns, 1,000,000 token ceiling, one trial per task, 2 trial workers, 2 judge workers. Preflight `sage_bcb_001` runs first in `sage50_v2_hfx-v6a_preflight_qwen4_35b_a3b`, and the 50-task cell starts only after that process exits cleanly. No other Hotfix cell was using the host Docker workers at launch. `--resume` is set. Compare against `hfx-v5d`. An ablation cell with `enable_phase_decide` false is optional and only after the primary cell, on the same pin. The docket is [docket_sage50_hfx_v6a_r1.json](../../sage-bench/evals/config/docket_sage50_hfx_v6a_r1.json).

## 13. Non-goals

Beating V5d AP. Recursive planners, `PLAN`, `PlanActAgent`, or `run_plan`. `ReflectAgent` in place of the clean-room critic. `WORKFLOW` as a wrapper around the beat machine. Rewriting Mode A onto `DELEGATE` merge-back. New default roles, depth greater than 2, or default worktree swarms. Mid-eval model routing, including a second candidate model for phase decisions inside a pinned SAGE cell. A phase `DECIDE` that receives the full transcript. Inserting any generative call before the first lane A edit. Moving the MMU, leases, or the stage clock into ThoughtFlow. Deleting `MMUAgent._process_calls` before the library grows parallel batches. Changing tool implementations for edit, grep, or `bash_scoped`. Sharing mutable coordination files between sibling agents. Accepting a steady error rate inside a scored cell. Filing the ThoughtFlow issues as a substitute for S1 through S7.

## 14. Risks

The phase call can become a second coding pass. P4 and P5 are the controls: doctrine with no model call on the first beat, compact state, history excluded, and a readout failure if phase tokens exceed 10% of actuation tokens. If a slice cannot meet that on `phased_edit` plus one live preflight task, `enable_phase_decide` stays false and the slice does not widen.

Zone 4 can still hurt the cache if the decision line is inserted into the frozen prefix or if the line's position shifts earlier zone boundaries. S7's byte-prefix test is the gate, not a manual inspection.

A closing thought on every scout adds one call on the lane B critical path. That call replaces the V5c failure mode in which the scout hit `max_iters` with no map (8 of 22 Docker scouts emitted a map; those 8 passed strict at 62.5% versus 28.6% without a map). The thought is bounded to one attempt and a tail, and `enable_closing_thought` can ablate it. If scout-stage tokens rise without a map being present in the builder contract, the slice is reverted rather than tuned with a larger tail.

Stop-continuation (S4) can add a beat when a model was correctly finished and merely wrote the verdict in prose with no tool call. The closing thought still runs, and the continuation is capped at one. The playtest must include a prose-only final turn that does not mutate the workspace a second time.

`DM.from_llm` has no calibrated margin. On that path `margin` is null and doctrine applies only at the table in section 6, not via `min_margin`. `min_margin` is set only when the client is a real `DM`. Recording null rather than inventing a confidence is required, so a later reader does not treat a generative guess as a System-One probability.

## 15. Success

V6a is in place when a reviewer can open one specialist trace and answer four questions without inferring them from tool traffic: what move class was legal, which one was applied, whether the model or the doctrine chose it, and what the closing handoff contained. Lane selection, leases, the ladder, and the handoff ledger still behave as V5d specified. The tool channel still carries patches and searches. It carries them inside a decision the memory already holds.
