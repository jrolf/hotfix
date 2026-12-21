# Seven Interaction Modes

Hotfix's interactive profile exposes seven canonical interaction modes owned by `hotfix_harness.conversation.modes` (`MODE_SPECS`) and rendered across Neo V5 through V7, Hotfix Studio, the REPL, and JSONL RPC. The `eval` profile stays byte-identical and retains the legacy `auto`, `agent`, `plan`, and `ask` IDs without injecting a mode notice.

## The Seven Modes

- `coder` (Coder, default): "Collaborate and execute." Promise: "I will adapt to what you need." Guard: `none`.
- `thinker` (Thinker): "Discuss and understand." Promise: "I will preserve your environment while we think." Guard: `read_only`. Neo V7 shows the mode name only; the picker Promise column still explains the guard.
- `planner` (Planner): "Clarify and organize." Promise: "I will resolve uncertainty before we execute." Guard: `plan_only`. Neo V7 shows the mode name only; the picker Promise column still explains the guard.
- `inventor` (Inventor): "Imagine and create." Promise: "I will expand your imagination." Guard: `none`.
- `explorer` (Explorer): "Investigate and discover." Promise: "I will actively seek the information you need." Guard: `none`.
- `executor` (Executor): "Execute without interruption." Promise: "I will get the work done with minimal demands on you." Guard: `none`.
- `breaker` (Breaker): "Challenge and strengthen." Promise: "I will challenge your thinking in pursuit of a stronger result." Guard: `none`.

## Guard Decision

Only `thinker` and `planner` install the `PolicyEngine` read-only overlay denying `edit`, `write`, `bash_scoped`, and `run_checks` on every hop and refusing mutating `delegate_task` roles with `Error [MODE_READ_ONLY]`. The other five modes (`coder`, `inventor`, `explorer`, `executor`, `breaker`) keep full tool access and rely on their prompt card's default stance (for example, Inventor, Explorer, and Breaker default to not modifying the project unless the user explicitly asks). Explorer and Executor also suppress interactive soft-timebox check-in and wrap-up nudges.

## Zone 4 Delivery

Interactive mode cards live in `packages/hotfix-harness/src/hotfix_harness/prompt/modes/<id>.md` and are delivered on every Hop 0 Strategist call in the uncached Zone 4 `<live_tail>` (`mode_notice`), ahead of any budget/step lines. Because Zone 2 is epoch-pinned (`_mmu_zone2_frozen`), placing the active mode in Zone 4 guarantees mid-conversation switches take effect on the very next model call without invalidating Zone 1 or Zone 2 KV-cache prefixes. When a mode switch happens after messages already exist in `MEMORY`, the next turn injects a one-shot `mode_switch` control record stating that prior hypotheticals are not authorization to act.

## Mode switches

A switch is automatic only when the person has just made a choice that implies it. Everything else is an offer. The agent never changes its own mode silently.

- Approving a plan switches to Executor. The click sends the choice id `build`, so the language of the card does not matter. Typing `yes`, `go`, `build`, `do it`, `approved`, `proceed`, `looks good`, `Build this plan`, `Build it`, or `/build` also approves. Anything else is a request to revise the plan.
- When Executor finishes that approved plan, the session switches to Coder and shows `Plan finished. Switched to Coder.`
- Clicking a next-step chip that names a mode switches to that mode, then sends the chip label.
- Other switches are offers: one sentence and two buttons (`Switch to ...` and `Stay in ...`). Enter or 1 switches, Esc or 2 stays, and a new typed message counts as staying. Accepting carries out the request that prompted the offer. Declining works in the current mode and does not offer that target again in the session.
- At most one offer per turn, and none while a plan is waiting for approval.
- Question events carry `kind` (`plan_approval`, `mode_switch`, or `question`) and each choice has an `id`. `SessionEngine.answer` accepts that id.

## Legacy Aliases

- `agent` -> `coder`
- `auto` -> `coder`
- `plan` -> `planner`
- `ask` -> `thinker`

In the `interactive` profile, `normalize_mode` maps legacy names and unknown values to `coder` (except `plan` -> `planner` and `ask` -> `thinker`). Saved sessions with `"mode": "agent"` resume as `"coder"`. In the `eval` profile, `normalize_mode` preserves legacy IDs and defaults unknown values to `"auto"`.

## Card Overrides

Users can override any packaged mode card by placing a markdown file at `~/.hotfix/prompt/modes/<id>.md`. Cards should stay under 180 words so they never hit the Zone 4 token cap.

## Behavioral Profile Reference (0-10 Scale)

- Coder: action_bias=7, edit_authority=8, persistence=6, clarification=5, exploration=6, divergence=4, critique=4, interruption_tolerance=7.
- Thinker: action_bias=1, edit_authority=0, persistence=4, clarification=6, exploration=5, divergence=7, critique=7, interruption_tolerance=8.
- Planner: action_bias=2, edit_authority=0, persistence=6, clarification=9, exploration=7, divergence=5, critique=6, interruption_tolerance=8.
- Inventor: action_bias=2, edit_authority=4, persistence=5, clarification=4, exploration=6, divergence=10, critique=5, interruption_tolerance=7.
- Explorer: action_bias=3, edit_authority=3, persistence=9, clarification=3, exploration=10, divergence=4, critique=5, interruption_tolerance=4.
- Executor: action_bias=10, edit_authority=10, persistence=10, clarification=2, exploration=5, divergence=2, critique=3, interruption_tolerance=2.
- Breaker: action_bias=2, edit_authority=3, persistence=7, clarification=4, exploration=8, divergence=4, critique=10, interruption_tolerance=5.

## Identity and Personality Per Mode

Hotfix's identity layer ([`prompt/identity/`](../packages/hotfix-harness/src/hotfix_harness/prompt/identity/README.md)) gives every interactive session the same character, and the modes tune how that character behaves. The two layers live in different zones on purpose:

- `SOUL.md` (who Hotfix is, its voice, and its working defaults) is appended to `strategist_interactive.md` in the frozen Zone 1 system prompt. It never names a mode, so Zone 1 stays byte-identical across all seven modes and its KV cache survives every switch. Its defaults say they yield to the session mode block.
- The mode notice in Zone 4 carries the card plus one personality line, for example `Personality: radar off; next steps on.`

`MODE_SPECS` is still the only mode registry. Identity work added two fields to it, each with code that reads it:

- `radar`: whether a reply may close with a one- or two-sentence pitch about a concrete adjacent improvement. Rendered in the personality line, which `SOUL.md` defers to ("when the mode allows radar").
- `next_steps`: whether the Strategist gets the `suggest_next_steps` tool. The tool emits `hotfix_next_steps {steps}` without suspending the session; Neo V7 renders the steps as clickable chips under the finished turn. The mode flag is necessary but not sufficient: the tool is mounted only when the attached client declared the `next_steps` capability (`SessionEngine.declare_client_capabilities`, done by Neo V7 on attach), so clients that cannot draw chips never get it. Called in the same message as the reply, the tool ends the turn with that reply, and Neo logs a `hotfix_next_steps_shown` receipt once the chips are on screen.

| Mode | `radar` | `next_steps` | Why |
| --- | --- | --- | --- |
| Coder | on | on | Baseline character. |
| Thinker | on | on | A thought partner may point at what it noticed. |
| Planner | off | off | `propose_plan` and its approval card are how a planning turn ends. |
| Inventor | off | on | Divergence already covers alternatives; the card asks for one clear recommendation at the end. |
| Explorer | off | on | No asides while leads remain; one report at the end. |
| Executor | off | on | No mid-build pitches; worthwhile extras go in the final report. |
| Breaker | off | on | Findings only, with no softening; warmth never lowers a severity. |

The finer calibration is one sentence on four of the cards: Inventor (options first, then one recommendation), Explorer (no early summaries), Executor (no mid-build pitches), and Breaker (warmth and "we" never blur a finding).

Every notice ends with the same reply reminder (`REPLY_REMINDER`: "Reply: bottom line first, the smallest sufficient answer, then stop."). `SOUL.md` states the full communication discipline in Zone 1: thinking depth and reply length are independent; replies run in descending order of importance; verified facts are kept apart from inference; and the depth held back becomes `suggest_next_steps` chips. The notice is the last thing in the prompt, where small local models weigh instructions most, so a one-line restatement there holds the reply shape across long sessions. Mode cards tune the shape around it; for example, Explorer and Executor send one report at the end.

When a non-English reply language is active (`SessionEngine.set_language`), `render_mode_notice` inserts one `Language:` line right after the personality line and before `REPLY_REMINDER` (for example, `Language: reply to the user in Japanese (keep code, paths, and symbols as-is).`). For `None`, `"en"`, or unknown codes, no line is emitted and output stays byte-identical.

Interactive sessions raise `zone1_frozen_cap_tokens` to 10,000 in `INTERACTIVE_CONFIG`. Zone 1 holds the Depth 0 tool schemas (about 4,200 tokens) as well as the disposition (about 4,200 tokens), and overflow is cut from the end, where `SOUL.md` sits. The eval cap of 3,200 had been silently trimming `strategist_interactive.md` and dropping `SOUL.md`. `test_identity.py` now fails if interactive Zone 1 is ever trimmed. Eval keeps 3,200.
