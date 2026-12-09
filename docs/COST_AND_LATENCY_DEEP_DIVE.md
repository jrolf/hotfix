# Forensic Analysis: Why TFC V2 Costs 8x More and Runs 14x Slower (and How to Cut Both to ~2.5x)

## 1. Executive Summary: Reframing the 10x Anomaly

Across the 231-trial comparative evaluation (`7` harnesses x `11` tasks x `N=3` trials on `openrouter/z-ai/glm-5.3`), ThoughtFlow Coder V2 (`tfc-v2`) was the only harness to achieve `33/33` (`100.0%`) task completion across both the longitudinal V1 suite (`15/15`) and the multi-scale V2 suite (`18/18`). However, that reliability came with an unsustainable operational tax: `$4.0422` total spend (`7.84x` `monolithic-50k`'s `$0.5156`, `8.92x` `opencode`'s `$0.4532`, and `33.5x` `pi`'s `$0.1206`) and `347.9s` mean wall-clock time per trial (`14.55x` `monolithic-50k`'s `23.9s` and `18.3x` `opencode`'s `19.0s`).

The natural first hypothesis is that multi-agent context duplication bloated our input token volume by an order of magnitude. **The raw telemetry refutes that hypothesis and exposes a much sharper root cause.**

Across all 33 trials, `tfc-v2` consumed `5,086,742` input tokens vs `2,756,434` in `monolithic-50k` - only a **`1.85x`** increase in input context. Under `z-ai/glm-5.3` pricing (`$0.0608 / 1M` uncached input, `$0.0565 / 1M` cached input, and **`$4.40 / 1M` output/reasoning tokens** - a **`72.4x` price asymmetry**), all `5.09M` input tokens in `tfc-v2` cost **`$0.2941` total (`7.3%` of the bill)**, adding just **`+$0.1371` (`+$0.004` per trial)** over `monolithic-50k`.

Instead, **`92.7%` of `tfc-v2`'s total cost (`$3.7481` of `$4.0422`) and `96.1%` of the cost delta (`+$3.3895`) came from `851,841` generated output and internal reasoning tokens** - **`10.45x`** more than `monolithic-50k` (`81,505` output tokens) and **`12.22x`** more than `opencode` (`69,706` output tokens). Because autoregressive output and thinking tokens decode sequentially at `~74.2 tokens/sec` (`851,841 / 11,481.9s`), that `10.45x` surge in generated output tokens also explains virtually the entire **`14.55x` wall-clock slowdown**.

Mathematically, the `10.45x` output-token explosion factors cleanly into two compounding multipliers:

```text
Output Token Multiplier (10.45x) = Turn / Tool-Call Multiplier (3.01x) x Output-Tokens-Per-Turn Multiplier (3.47x)
                                 = (1,438 vs 477 tool calls)           x (592.4 vs 170.9 output tokens per tool call)
```

Crucially, **missing middle-out context snipping and an over-aggressive `800`-token observation shaper are the primary drivers of the `3.01x` tool-call multiplier**, while **unbounded per-role reasoning budgets, ceremonial prompt/schema overhead, and unconditional multi-hop LLM verification on simple tasks drive the `3.47x` per-turn output multiplier**. Fixing these five concrete mechanics projects a reduction from `~8x-14x` down to **`~1.9x-2.6x` cost and `~2.2x-3.0x` wall time** while keeping clean-room verification intact where it actually catches bugs.

---

## 2. Hard Telemetry Decomposition Across All Harnesses

Every dollar and second below is computed directly from the deduplicated 33-trial JSONL logs in [`../bench_v2/raw_runs/`](../bench_v2/raw_runs/) priced uniformly via [`../../../config/models.json`](../../../config/models.json).

### 2.1 Aggregate Token, Cache, Cost, and Throughput Breakdown (33 Trials per Harness)

| Harness | Pass Rate | Input Tok | Cache Hit | Input Cost (Share) | Output + Reasoning Tok | Output Cost (Share) | Total Cost | Tool Calls | Out Tok / Tool | Total Wall (Mean) | Effective Out Tok/s |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `tfc-v2` | `33/33` (`100.0%`) | `5,086,742` | `69.5%` | `$0.2941` (`7.3%`) | `851,841` | `$3.7481` (`92.7%`) | `$4.0422` | `1,438` | `592.4` | `11,481.9s` (`347.9s`) | `74.2/s` |
| `monolithic-50k` | `32/33` (`97.0%`) | `2,756,434` | `89.5%` | `$0.1570` (`30.4%`) | `81,505` | `$0.3586` (`69.6%`) | `$0.5156` | `477` | `170.9` | `789.0s` (`23.9s`) | `103.3/s` |
| `tfc-v1` (`50k`) | `28/33` (`84.9%`) | `2,257,343` | `86.3%` | `$0.1289` (`25.7%`) | `84,708` | `$0.3727` (`74.3%`) | `$0.5016` | `554` | `152.9` | `802.1s` (`24.3s`) | `105.6/s` |
| `tfc-v1-16k` | `26/33` (`78.8%`) | `2,476,956` | `90.0%` | `$0.1410` (`27.7%`) | `83,589` | `$0.3678` (`72.3%`) | `$0.5088` | `549` | `152.3` | `913.3s` (`27.7s`) | `91.5/s` |
| `opencode` | `30/33` (`90.9%`) | `2,570,356` | `88.5%` | `$0.1465` (`32.3%`) | `69,706` | `$0.3067` (`67.7%`) | `$0.4532` | `367` | `189.9` | `627.5s` (`19.0s`) | `111.1/s` |
| `pi` (`1.2.0`) | `31/33` (`93.9%`) | `929,808` | `85.4%` | `$0.0531` (`44.0%`) | `15,344` | `$0.0675` (`56.0%`) | `$0.1206` | `224` | `68.5` | `256.8s` (`7.8s`) | `59.7/s` |

### 2.2 Where the Overhead Hits Hardest: Stratification by Task Complexity

Grouping the 11 tasks into three structural tiers reveals that `tfc-v2` pays its **worst relative penalty (`18.5x` cost, `22.7x` output tokens, `4.5x` tool calls)** on simple localized tasks where full 4-agent ceremony is pure overhead:

| Complexity Tier | Tasks Included | `tfc-v2` Cost vs `mono-50k` | `tfc-v2` Out Tok vs `mono-50k` | `tfc-v2` Mean Wall vs `mono-50k` | `tfc-v2` Mean Tools vs `mono-50k` |
| --- | --- | --- | --- | --- | --- |
| **Tier 1: Simple 1-File** (`9` trials) | `create_edit_run`, `long_file`, `hostile_issue_intake` | `$0.5399` vs `$0.0292` (**`18.5x`**) | `115,291` vs `5,090` (**`22.7x`**) | `102.4s` vs `6.7s` (**`15.4x`**) | `23.3` vs `5.2` (**`4.5x`**) |
| **Tier 2: Read / Synthesis** (`6` trials) | `context_stress`, `context_stress_60` | `$0.7787` vs `$0.1399` (**`5.6x`**) | `159,480` vs `10,060` (**`15.9x`**) | `284.6s` vs `23.1s` (**`12.3x`**) | `57.2` vs `20.8` (**`2.7x`**) |
| **Tier 3: Complex Multi-File** (`18` trials) | `multi_file_refactor`, `near_duplicate_blocks`, `coupled_refactor_8`, `subtle_regression_trap`, `large_repo_needle`, `greenfield_service` | `$2.7235` vs `$0.3465` (**`7.9x`**) | `577,070` vs `66,355` (**`8.7x`**) | `491.8s` vs `32.8s` (**`15.0x`**) | `49.2` vs `16.9` (**`2.9x`**) |

Notice the crucial control comparison: **`monolithic-50k` and `tfc-v2` call the exact same `build_llm()` factory (`OpenRouterLLM` over `z-ai/glm-5.3`) in [`../tfc/llm_factory.py`](../tfc/llm_factory.py)**. Anything that differs between `monolithic-50k` and `tfc-v2` is 100% attributable to our V2 harness mechanics, prompts, context shaping, and multi-agent control flow - not provider variance.

---

## 3. Deep Dive Into the Five Mechanical Root Causes

### Root Cause 1: Context Snipping vs V2's Pre-Ingestion Shaper (and the Double-Read / Double-Prefix Bug)

Your question about **middle-out context snipping** (`head + [snipped ID] + tail` across message history, with on-demand unpacking by unique ID) goes straight to the heart of why `tfc-v2` executed **`1,438` tool calls vs `477` in `monolithic-50k` (`3.01x`)** and suffered **`21` `edit` errors vs `1` in `monolithic-50k` and `1` in `pi`**.

Here is what existed in V1, what V2 actually implemented instead, and the three concrete failure modes V2's current shaper introduced:

#### A. What TFC V1 Implemented (`projects/tf-coder/tfc/context/view.py`)
In V1 ([`../../tf-coder/tfc/context/view.py`](../../tf-coder/tfc/context/view.py), lines `37-86`), `snip_message` applied true **middle-out snipping** across **every message role** (`user`, `assistant`, `tool` results, nested `toolCall` arguments, and `bashExecution`) older than a protected recent tail (`keep_messages = 20`) whenever a text part exceeded `4,000` characters (`2 * snip_chars`):

```text
<first 2,000 chars of message>
[N chars cut from entry <entry_id>; call recall with id <entry_id>]
<last 2,000 chars of message>
```

Why V1 failed `context_stress`: V1 left all recent reads completely unsnipped at ingest (`50 KB` head cap) and only snipped/dropped reactively once the `16k` history limit overflowed; calling `recall(id)` injected a fresh `8,000`-char page into the protected tail, immediately pushing other needed notes over the cliff (recall-eviction thrashing).

#### B. What TFC V2 Built Instead - and Why It Backfired on Turn Count and Edit Accuracy
To eliminate V1's reactive recall thrashing, V2 replaced view-time middle-snipping with **pre-ingestion Dual-Representation offloading** in [`../tfc/mmu/shaper.py`](../tfc/mmu/shaper.py) (`inline_observation_cap_tokens = 800`) and left [`../tfc/mmu/compiler.py`](../tfc/mmu/compiler.py) (`_project_zone3_messages`, lines `114-149`) **completely devoid of middle-out snipping**. That created four severe unintended consequences:

1. **Pathology 1A - `read_slice` Swallows Its Own Requested Code Lines (`read_slice.py:84` + `shaper.py:24-35`)**:
   In [`../tfc/tools/read_slice.py`](../tfc/tools/read_slice.py) (lines `58-84`), calling `read_slice(path="foo.py", start_line=1, limit=120)` already extracts a bounded 120-line window, formats `%6d|` line numbers, and then routes that bounded string through `finalize_tool_output` -> `shape_and_ingest_observation` with `inline_observation_cap_tokens = 800` (~75 lines of Python). Whenever a 120-line slice exceeds `800` tokens, `_preview_source_code` (`shaper.py:28-29`) sees `len(symbols) >= 2` and **discards both the head and the tail of the code**, returning **only symbol signatures** (`L1-L40: def foo(...)`) plus `[Full payload stored on Plane B as obs_xxx. Call read_slice(artifact_id="obs_xxx", start_line=1, limit=80) for exact lines.]`.
   **Impact**: Every read of a normal 90-to-150 line source file silently turned from **1 tool call into 2 or 3 sequential LLM turns**, with `z-ai/glm-5.3` burning `500-1,200` reasoning tokens (`10-20s`) on every extra round-trip!

2. **Pathology 1B - Double Line-Number Prefix Corruption Causing 21 `edit` Errors (`read_slice.py:59` + `artifacts.py:167`)**:
   Because `read_slice.py` formatted `[File foo.py | lines 1-120 of 150]` on line 1 and `"%6d|%s"` on lines `2..121` *before* `shaper.py` persisted `body` into `obs_xxx.txt`, the follow-up call `read_slice(artifact_id="obs_xxx", start_line=1, limit=80)` invoked `ArtifactStore.read_lines` ([`../tfc/graph/artifacts.py`](../tfc/graph/artifacts.py), line `167`), which prepended `"%6d|"` **a second time**:
   ```text
   [Artifact obs_a1b2c3 | lines 1-80 of 122]
        1|[File foo.py | lines 1-120 of 150]
        2|     1|import os
        3|     2|def process_batch(items):
   ```
   Line numbers shifted by `+1` and carried double gutter prefixes (`2|     1|`), while `edit.py`'s failure hint used a third gutter format (`1 | import os`). That directly produced **`21` failed `edit` calls** in `tfc-v2` (`coupled_refactor_8`: 10, `large_repo_needle`: 8, `near_duplicate_blocks`: 3) vs `1` in `monolithic-50k`, each error costing another full `builder` reasoning turn to recover.

3. **Pathology 1C - Ultra-Tiny Head/Tail (`6 + 4` Lines) on Prose/Data Files (`shaper.py:78-80`)**:
   On `context_stress` (`30` notes x `6 KB` / `~1,500` tokens each, `grep` forbidden), `monolithic-50k` read each file once (`31.0` tool calls, `30.8s`). In `tfc-v2`, `shaper.py` snipped every `1,500`-token note at ingest down to **6 head lines + 4 tail lines (`~500` chars)**, cutting out the middle ~110 lines where `"pelican"` sat. The `scout` had to issue `2-4` slice calls per file (**`85.3` mean tool calls; `123` tool calls and `480.0s` in Trial #3**).

4. **Pathology 1D - Zero Middle-Out Snipping on Chat History, Sub-800-Token Outputs, or `artifact_id` Slices**:
   - Any tool output `<=800` tokens, any `read_slice(artifact_id=...)` output (`<=8,000` chars = `~2,000` tokens, bypassing `finalize_tool_output` at `read_slice.py:36-41`), any long `user` message, and any verbose `assistant` message (plans, JSON contracts, code blocks) **is never middle-snipped at all** in Zone 3!
   - Those messages sit at `100%` full size in every subsequent turn's prompt until the agent crosses the `40,000`-token (`80%`) epoch watermark.

---

### Root Cause 2: Unconditional Multi-Hop Agent Ceremony on Simple & Self-Contained Workloads

Across 33 trials, `tfc-v2` executed `33` `Hop 0` Strategist loops plus **`99` ephemeral Specialist loops** (`33 scout`, `31 builder`, `33 verifier`, `2 debugger`) - an average of **`4.0` cold-started LLM agent loops per task**.

On `create_edit_run` (create a 10-line Python script, edit one line, run it and report stdout):
- **`monolithic-50k`**: `1` agent, `2.7` tool calls, `470` output tokens, **`4.7s`**, **`$0.0025`**.
- **`tfc-v2`**: `3` agents (`Strategist` -> `builder` -> `verifier`), `20.7` tool calls, `10,384` output tokens (**`22.1x`**), **`104.9s` (`22.3x`)**, **`$0.0495` (`19.8x`)**.

Tracing the exact chronological steps of `create_edit_run` shows why:
1. **`Strategist` Turn 1-2 (`~2,000` output/reasoning tokens)**: Deliberates on routing, calls `update_work_graph`, then deliberates again to serialize a 7-part JSON `delegate_task(..., verified_workflow=true)` contract.
2. **`Builder` Loop (`~3,500` output/reasoning tokens, blank `MEMORY`)**: Starts cold, inspects workspace, writes file, reads slice, edits file, runs `bash_scoped` (`python3 ...` -> exit `0`), and formats a 7-key `UPWARD_VERDICT_SCHEMA` JSON response with `file:line` evidence citations.
3. **Unconditional LLM `Verifier` Loop (`~3,500` output/reasoning tokens, blank `MEMORY`)**: Even though `builder` *just* ran the exact acceptance script with exit code `0` on a single 10-line file, [`run_verified_build_workflow`](../tfc/roles/strategist.py) (lines `63-165`) **unconditionally spawns a brand-new LLM `verifier` Specialist**. Guided by [`../tfc/prompt/roles/verifier.md`](../tfc/prompt/roles/verifier.md), `verifier` runs `git_diff`, `ls`, `read_slice`, `grep`, and multiple boundary `run_checks` invocations before emitting its own JSON verdict.
4. **`Strategist` Closing Turn (`~1,400` output/reasoning tokens)**: Wakes up to synthesize the quarantined `builder` and `verifier` envelopes into a final prose answer.

Furthermore, on `subtle_regression_trap` Trial #2, the adversarial wording in `verifier.md` (*"Actively search for regressions... edge-case inputs (`None`, empty collections, off-by-one boundaries)"*) caused `verifier` to invent speculative edge cases outside the task specification, rejecting passing code twice and driving a **10-specialist cascade** (`4x scout + builder + verifier + debugger + verifier + debugger + verifier`, `77,917` output tokens, **`795.1s`**, **`$0.3560`**) on a task `monolithic-50k` solved `3/3` in `67.4s`.

---

### Root Cause 3: `3.47x` Per-Turn Reasoning Amplification on `z-ai/glm-5.3` (`592.4` vs `170.9` Output Tokens per Tool Call)

Even after accounting for `3.01x` more tool calls, `tfc-v2` emitted **`3.47x` more output + reasoning tokens on every single step** (`592.4` vs `170.9` in `monolithic-50k`, `152.9` in `tfc-v1`, and `68.5` in `pi`). Three concrete code paths caused this:

1. **`thinkingLevelMap.off: null` Leaves `z-ai/glm-5.3` in Unbounded Reasoning Mode (`llm_factory.py:236-248`)**:
   In [`../../../config/models.json`](../../../config/models.json) (lines `71-74`), `z-ai/glm-5.3` sets `"thinkingLevelMap": {"off": null}`. In [`../tfc/llm_factory.py`](../tfc/llm_factory.py) (`default_call_params`, lines `243-245`), when `thinking="off"` maps to `None`, **`tfc-v2` omits the `reasoning` parameter completely** and sets `max_tokens = 4096`. On OpenRouter, omitting `reasoning` on `z-ai/glm-5.3` activates **unbounded default chain-of-thought reasoning** on every tactical `ls`, `grep`, `read_slice`, and `update_work_graph` call - billed at `$4.40 / 1M` tokens! Even a leaf `scout` doing mechanical file reads generates `600-1,500` hidden reasoning tokens per step.
2. **Meta-Cognitive Prompt & Schema Density Scales Reasoning Length**:
   Reasoning models expand their internal chain-of-thought proportionally to the number of constraints and output-schema invariants they must satisfy. Whereas `monolithic-50k` used an 18-word system prompt, every `tfc-v2` Specialist receives `Zone 1` disposition + `SKILL.md` + `Zone 2` 7-part JSON contract + `Zone 4` `<live_tail>` (`Active Spec Constraints`, `Work Graph`, `[MMU: X / 50000 tokens | Remaining steps: 23/24]`) + a mandatory 7-field closing JSON rubric (`evidence`, `locked_micro_decisions`, `uncertainties`, `recommended_next`). In traces, the model repeatedly spends hundreds of thinking tokens per turn auditing its step counter, `allowed_paths`, and rubric fields before issuing a one-line tool call.
3. **Hidden Unwrapped `THOUGHT` Verdict Calls (`specialists.py:110-142` & `llm_factory.py:41`)**:
   When a Specialist's final message fails `_try_parse_inline_verdict` (for example, hitting `max_iterations` or wrapping multiple JSON blocks), `_extract_specialist_verdict` invokes `THOUGHT(..., output_schema=UPWARD_VERDICT_SCHEMA)`, which calls `llm.call()` rather than `llm.chat()`. Two bugs lurk here:
   - `ResilientTimeoutLLM` (`llm_factory.py:41`) only wraps `chat()`, **not** `call()`, so `THOUGHT` verdict and epoch-checkpoint calls bypass the 90s wall-clock guard.
   - `execute_specialist_loop` passes raw `llm` (not `_MMUChatProxy`) to `_extract_specialist_verdict`, so `THOUGHT` wall-clock latency slows down completion while its token usage bypasses `agent.stats`!

---

### Root Cause 4: `Zone 4` Last-Message Mutation Invalidates Prefix KV-Caching (`69.5%` vs `89.5%` Cache Hit)

`tfc-v2` achieved only a **`69.5%` cache hit ratio** (`1,549,601` uncached input tokens) compared to **`89.5%` in `monolithic-50k`** (`289,938` uncached input tokens) and **`90.0%` in `tfc-v1-16k`** - **`5.34x` more uncached prefill tokens**, which increases Time-To-First-Token (TTFT) on every step and on local MLX (`AI-SERVER-01`) will hurt even more because local Apple Silicon prefill is compute-bound!

The culprit is `_attach_zone4_tail` in [`../tfc/mmu/compiler.py`](../tfc/mmu/compiler.py) (lines `187-200`):

```python
    last = out[-1]
    if last.get("role") in ("user", "tool") and isinstance(last.get("content"), str):
        last["content"] = "%s\n\n%s" % (last["content"], tail_text)
```

Look at what happens on the wire between Step `N` and Step `N+1`:
- **Step `N`**: Message `k` (`role="tool"`) is the last message, so OpenRouter/MLX caches `msg[k]` with `\n\n<live_tail>[MMU: 6420 / 50000 | Remaining steps: 22/24]</live_tail>` concatenated onto its `content`.
- **Step `N+1`**: Because `MEMORY` was not mutated, `msg[k]` now appears in the middle of the history **without** `<live_tail>`, while `<live_tail>` moves to `msg[k+2]`!
- **Result**: The byte sequence of `msg[k]` changed! On automatic prefix-caching backends (`OpenRouter`, `OpenAI`, `AI-SERVER-01` MLX radix cache), mutating the tail bytes of `msg[k]` invalidates the KV cache from `msg[k]` onward **on every single step of the agent loop**, forcing constant re-prefill of the prior turn's tool output and assistant response.

---

### Root Cause 5: Redundant Cross-Hop Re-Reading and `ArtifactStore` Lock Contention

1. **Triple File Reads Across Cold Specialists (`scout` -> `builder` -> `verifier`)**:
   On `coupled_refactor_8`, `multi_file_refactor`, and `large_repo_needle`, `scout` reads the target files and returns a prose summary to `Strategist`. Because `builder` starts in a clean-room `MEMORY` without pre-hydrated file slices in Zone 2, `builder` re-reads the exact same files from disk; then `verifier` starts cold and reads the exact same files a **third** time.
2. **Parallel Fan-Out Contention (`context_stress` Trial #1: `539.7s` with 4 parallel scouts vs Trial #2: `140.3s` with 1 scout)**:
   In [`../tfc/graph/artifacts.py`](../tfc/graph/artifacts.py) (`put`, lines `101-103`), every single offloaded observation acquires `self._lock` and rewrites the entire `index.json` atomically (`_save_index_locked()`). When 4 parallel `scout` threads offloaded 89 reads while firing concurrent reasoning streams against a single OpenRouter API key, aggregate generation throughput dropped from `144.9 tok/s` (1 scout) to `52.2 tok/s` (4 scouts).

---

## 4. Concrete Architectural Proposals (Targeting `~2.0x-2.8x` Cost & `~2.2x-3.2x` Wall Time at `100%` Pass Rate)

Rather than weakening V2's core strengths (clean-room verification on complex mutations, strict `50k` per-agent context envelopes, and zero Strategist workspace pollution on multi-file tasks), we should eliminate the **accidental friction** exposed above. Below are six modular, high-leverage upgrades ordered by ROI.

---

### Proposal P1: Two-Stage Middle-Out Context Snipping (`head + [unpack ID] + tail`) + Fix `read_slice` Double-Offload
- **Fixes**: Root Cause 1 (`3.01x` tool-call inflation + `21` `edit` errors + missing chat-history snipping).
- **Structural Changes**:
  1. **Never Re-Offload Explicit Bounded Slices & Fix Raw Artifact Storage**: Raise `read_slice`'s inline allowance to `2,200` tokens (`DEFAULT_SLICE_LIMIT = 140` lines) so an explicit slice request actually returns the code lines in **1 turn**, not 2-3 turns. When storing oversized raw outputs in `ArtifactStore`, store **raw un-numbered text** (never baking `[File ...]` headers or `%6d|` prefixes into `obs_*.txt`) so `ArtifactStore.read_lines` never double-numbers lines.
  2. **True Head + Snipped-Middle + Tail at Ingest (`>2,200` tokens)**: Replace `_preview_source_code`'s symbol-only blindness and `_preview_structured_or_prose`'s tiny `6+4` preview with **universal middle-out snipping** on all oversized tool outputs: keep the first `~700` tokens (`~35` lines of head) + compact structural/symbol map + explicit marker `[... M lines / T tokens snipped -> id=obs_<sha12>; call unpack_context(id="obs_<sha12>", start_line=..., end_line=...) ...]` + last `~500` tokens (`~25` lines of tail). The LLM immediately sees imports/setup at the top, return/exports/tracebacks at the bottom, and symbol line numbers in the middle.
  3. **Batched Aging Middle-Snip Across ALL Zone 3 Messages (`user`, `assistant`, `tool`)**: In `_project_zone3_messages`, protect the most recent `keep_recent_messages = 8` messages at full fidelity; for any older message (`user` paste, verbose `assistant` plan/code block, or `tool`/`read_slice` result) exceeding `600` tokens (`~2,400` chars), persist the full message body to Plane B (`msg_<sha12>.txt`) and project `head (250 tok) + [N chars snipped -> id=msg_<sha12>; call unpack_context(id="msg_<sha12>")] + tail (250 tok)`. Advance the snip frontier in **fixed batches of 6 messages** (like V1's `snip_batch`) so prefix KV-cache blocks stay byte-frozen for 6 consecutive steps!

```python
# TWO-STAGE MIDDLE-OUT CONTEXT SNIPPING AND UNPACKING
Define "shape_observation_at_ingest", given [raw_text, tool_name, inline_cap]:
    Estimate the token count of the raw text.
    If the estimated token count is at most the inline cap:
        Return the raw text unchanged with no Plane B artifact.
    Store the raw un-numbered text on Plane B and record its unique artifact identifier.
    Extract the opening head lines and closing tail lines within the head and tail token budgets.
    If the text is source code:
        Extract the top-level symbol line-span outline to bridge the snipped middle.
    Assemble the middle-snipped view from the head, the symbol bridge, the unpack marker naming the artifact identifier and omitted line range, and the tail.
    Return the middle-snipped view.

Define "project_zone3_with_batched_snip", given [messages, recent_keep, batch_size, snip_threshold]:
    Compute the largest batch-aligned frontier index that leaves at least the recent keep count untouched at the tail.
    For each message before the frontier index:
        If the message content exceeds the snip threshold:
            Ensure the full message text is saved under a deterministic message artifact identifier.
            Replace the projected wire content with its opening head, an unpack marker carrying that identifier, and its closing tail.
        Strip any closed-turn reasoning field from assistant messages.
    Keep all messages at or after the frontier index byte-identical to their ingested form.
    Return the projected wire message list.
```

- **Expected Impact**: Cuts tool calls per trial by **`~40-55%`** (eliminating the `read_slice -> obs -> read_slice` double-hop and `context_stress` triple-paging) and eliminates ~90% of the `21` `edit` prefix-mismatch errors.
- **Disruption / Risk**: Low-Moderate (`tfc/mmu/shaper.py`, `tfc/mmu/compiler.py`, `tfc/tools/read_slice.py`, `tfc/graph/artifacts.py`).

---

### Proposal P2: Tiered Verification Gate (Deterministic Fast-Gate First, Fresh LLM `verifier` When Earned)
- **Fixes**: Root Cause 2 (unconditional LLM `verifier` loop on trivial edits + speculative edge-case rejection cascades).
- **Structural Changes**:
  1. **Tier 1 Deterministic Verification (`~0.05s`, `$0.0000`)**: Inside `run_verified_build_workflow` and the Root Completion Gate, run a deterministic Python check runner **before** deciding whether to spawn an LLM `verifier`:
     - Verify `mutated_paths` are non-empty and strictly inside `allowed_paths`.
     - Run `py_compile` / AST syntax check on every touched `.py` file.
     - Execute explicit shell `acceptance_checks` from the contract in a read-only worktree guard (`exit_code == 0`).
  2. **Tier 2 Conditional Clean-Room LLM `verifier`**:
     - **Skip LLM `verifier` (auto-pass via Tier 1)** when `route == "single_specialist"`, `len(mutated_paths) <= 2`, explicit deterministic `acceptance_checks` ran and exited `0`, and `builder` reported zero `uncertainties`.
     - **Spawn Fresh LLM `verifier`** when `len(mutated_paths) >= 3`, `route == "planned_dag"` (`multi_file_refactor`, `coupled_refactor_8`, `greenfield_service`), no executable test command exists, or Tier 1 failed!
  3. **Tighten `verifier.md` Against Speculative Invention**: Instruct `verifier` to fail **only** on concrete requirement violations, broken callers in the repo, or reproducible test/boundary failures - never on hypothetical feature requests outside the prompt.
- **Expected Impact**: Eliminates `100%` of LLM `verifier` turns on Tier 1 tasks (`create_edit_run`, `long_file`, `hostile_issue_intake`, `large_repo_needle` when unit tests pass) and prevents `subtle_regression_trap`'s 10-specialist loop - saving **`~30-35%` of total Specialist LLM calls and wall time** while keeping fresh LLM verification on `multi_file_refactor` and `greenfield_service` (the exact tasks where single-loop harnesses failed!).
- **Disruption / Risk**: Surgical (`tfc/roles/strategist.py`, `tfc/prompt/roles/verifier.md`).

---

### Proposal P3: Role-Scoped Reasoning & Output Token Budgets (`llm_factory.py` + `config.py`)
- **Fixes**: Root Cause 3 (`3.47x` output/reasoning tokens per tool call on always-reasoning models like `z-ai/glm-5.3`).
- **Structural Changes**:
  1. **Explicit Per-Role Reasoning Effort & `max_tokens` Caps**: Right now every role gets `max_tokens = 4096` and unbounded default reasoning. Instead, configure role-appropriate defaults in `config.py` / `llm_factory.py`:
     - `scout` & `researcher`: `reasoning: {"effort": "low"}` (or `reasoning: {"enabled": false}` / `thinking: {"type": "disabled"}` when `thinking == "off"`), `max_tokens = 1536`. Mechanical `grep` / `read_slice` recon does not need 1,500 tokens of philosophical monologue per tool call!
     - `strategist`: `reasoning: {"effort": "low"}` on `single_specialist` routes, `"medium"` on `planned_dag`, `max_tokens = 2048`.
     - `builder`, `architect`, `debugger`, `verifier`: `reasoning: {"effort": "medium"}` (or `"low"` when `--thinking off`), `max_tokens = 4096`.
  2. **Trim Ceremonial Prompt & Verdict Schema Bloat**:
     - Compress `UPWARD_VERDICT_SCHEMA` for routine `scout`/`builder` completions to `{status, summary, files_or_spans, uncertainties}` (`4` keys instead of `7`), eliminating `locked_micro_decisions` and `recommended_next` unless non-empty.
     - Wrap `ResilientTimeoutLLM` around **both** `chat()` and `call()`, and route `_extract_specialist_verdict` through tracked telemetry (only invoking `THOUGHT` if regex/JSON extraction fails).
- **Expected Impact**: Drops `OutTok / Tool` from **`592.4` down toward `~200-240`** - a **`2.5x` reduction in output cost and generation latency** across *every* turn of *every* task!
- **Disruption / Risk**: Surgical (`tfc/config.py`, `tfc/llm_factory.py`, `tfc/roles/specialists.py`, `tfc/prompt/roles/*.md`).

---

### Proposal P4: Fast-Path Direct Execution (`single_specialist` Bypass of Hop 0 LLM Wrapper Turns)
- **Fixes**: Root Cause 2 (`18.5x` cost and `15.4x` latency on simple 1-file tasks).
- **Structural Changes**:
  - When `classify_turn_routing(user_prompt)` classifies a prompt as `"single_specialist"` (a self-contained 1-to-2 file edit/question with no multi-subsystem refactor signals), **do not spend 2-3 `Hop 0` Strategist LLM turns wrapping the user's prompt into a synthetic 7-part JSON contract and then rewriting the specialist's answer back into prose!**
  - Instead, synthesize a deterministic 7-part `builder` contract directly in Python (`0 ms`, `$0.00`), run `builder` + **Tier 1 Deterministic Verification** (escalating to `Hop 0` Strategist + LLM `verifier` *only* if `builder` reports `status="blocked"`, touches `>2` files, or fails checks!).
- **Expected Impact**: Turns `create_edit_run` and `long_file` from **`3` LLM agents (`105s`, `$0.050`) into `1` clean `50k`-MMU `builder` + `0.05s` deterministic check (`~8-12s`, `~$0.004`)** - matching `monolithic-50k` and `opencode` speed on simple tasks while retaining automatic escalation for complex tasks!
- **Disruption / Risk**: Moderate (`tfc/roles/strategist.py` fast-path with full fallback to `Hop 0` DAG orchestration).

---

### Proposal P5: Byte-Immutable Zone 3 Prefix + Lazy Zone 4 Tail (`compiler.py`)
- **Fixes**: Root Cause 4 (`69.5%` prefix cache hit vs `89.5%-90.0%` in single-loop baselines).
- **Structural Changes**:
  1. **Stop Mutating `out[-1]["content"]` in `_attach_zone4_tail`**: Never concatenate `<live_tail>` onto an existing `tool` or `user` message that will later become part of the historical Zone 3 prefix. Instead:
     - Omit `<live_tail>` completely when `used_tokens < 0.50 * cap_tokens` and `remaining_steps > 5` (which is true on `~85%` of steps! That also removes the step-counter distraction that inflates `glm-5.3` reasoning!).
     - When `used_tokens >= 0.50 * cap_tokens` or `remaining_steps <= 5`, append `<live_tail>` as a **standalone trailing ephemeral message** (`out.append({"role": "user", "content": tail_text})`) that is never stored in `MEMORY`, keeping `100%` of `out[:-1]` byte-identical step over step.
- **Expected Impact**: Raises `tfc-v2` cache hit rate from **`69.5%` to `~86-90%`**, cutting uncached prefill volume by `~60%` and dramatically speeding up TTFT on local MLX (`AI-SERVER-01`).
- **Disruption / Risk**: Surgical (`12` lines in `tfc/mmu/compiler.py`).

---

### Proposal P6: Evidence Hydration (`scout` -> `builder` Slice Forwarding) + Debounced `ArtifactStore` Index Writes
- **Fixes**: Root Cause 5 (triple file reads across `scout -> builder -> verifier` + thread lock contention during parallel `scout` fan-out).
- **Structural Changes**:
  1. **Zone 2 Evidence Slice Pre-Hydration**: When `Strategist` passes `evidence_pointers` such as `["pkg/service.py:10-65"]` into a `builder` or `verifier` contract, `_build_zone2_specialist_brief` (`specialists.py:36`) automatically inlines those exact bounded file spans (`<=1,500` tokens total) directly into `Zone 2` (`<pinned_evidence>`). `builder` starts Step 1 already seeing the exact target code `scout` found and can call `edit` immediately on Turn 1 without re-running `ls` + `grep` + `read_slice`!
  2. **Lazy / Debounced `ArtifactStore` Index Persistence**: Keep `_records` in memory and flush `index.json` once at specialist completion (individual `obs_<sha12>.txt` files are already written atomically on creation and discoverable via `_resolve_candidate_path`), and cap remote API `parallel_read_max_workers` to `2-3` to avoid per-key OpenRouter stream throttling.
- **Expected Impact**: Cuts `builder` startup turns by `2-4` steps per task and eliminates parallel `scout` I/O lock contention.
- **Disruption / Risk**: Low (`tfc/roles/specialists.py`, `tfc/graph/artifacts.py`, `tfc/config.py`).

---

## 5. Projected Cumulative Impact Matrix

Applying these six upgrades against the measured 33-trial telemetry profiles yields the following conservative engineering projection:

| Configuration / Package | Projected Pass Rate | Projected Total Output Tok (vs `851k`) | Projected Total Cost (vs `$0.52` Mono) | Projected Mean Wall Time (vs `23.9s` Mono) | Cache Hit % | Disruption |
| --- | --- | --- | --- | --- | --- | --- |
| **Current `tfc-v2` Baseline** | `33/33` (`100%`) | `851,841` (`10.5x`) | `$4.04` (`7.8x`) | `347.9s` (`14.6x`) | `69.5%` | - |
| **Package A: Core MMU & Reasoning Trim** (`P1 + P3 + P5`) | `33/33` (`100%`) | `~265,000` (`3.2x`) | `~$1.42` (`2.7x`) | `~105s` (`4.4x`) | `~87%` | Low-Moderate |
| **Package B: Adaptive Routing & Tiered Verifier** (`P2 + P4 + P6`) | `33/33` (`100%`) | `~410,000` (`5.0x`) | `~$2.05` (`4.0x`) | `~165s` (`6.9x`) | `~76%` | Moderate |
| **Recommended Full V2.1 Fast-Lean Stack (`P1 + P2 + P3 + P4 + P5 + P6`)** | **`33/33` (`100%`)** | **`~155,000 - 195,000` (`1.9x - 2.4x`)** | **`~$0.95 - $1.20` (`1.8x - 2.3x`)** | **`~52s - 74s` (`2.2x - 3.1x`; `<10s` on Tier 1)** | **`~88%`** | Moderate (Clean Modular Slices) |

---

## 6. Recommended Execution Order

If you want to bring `tfc-v2` down into the **`~2x-3x` cost and wall-time envelope** immediately while preserving `33/33` (`100%`) reliability, we recommend executing the **Full V2.1 Fast-Lean Stack (`P1` through `P6`)** in three testable slices:

1. **Slice A - Context Snipping, `read_slice` Fix, & KV-Cache Stability (`P1 + P5`)**: Implement Two-Stage Middle-Out Snipping (`head + [unpack_context ID] + tail`) across tool ingests and batched Zone 3 history (`user`, `assistant`, `tool`), stop re-offloading bounded `read_slice` calls, store un-numbered raw artifacts (fixing the `21` `edit` errors), and make Zone 3 `100%` byte-immutable by lazily appending Zone 4.
2. **Slice B - Role-Scoped Reasoning Caps & Evidence Pre-Hydration (`P3 + P6`)**: Add per-role reasoning effort / `max_tokens` budgets (`low` for `scout`/routine routing, trimmed 4-key verdict schema, `ResilientTimeoutLLM.call()` wrapper) and inline `evidence_pointers` slices directly into `builder`/`verifier` Zone 2 so files are never read three times across hops.
3. **Slice C - Deterministic Fast-Path & Tiered Verification Gate (`P2 + P4`)**: Add the deterministic `single_specialist` fast-path and Tier 1 Python acceptance-check gate so simple 1-to-2 file tasks finish in `~8-12s` (`~$0.004`) while multi-file refactors and greenfield tasks still run the full clean-room LLM `verifier`.
