# Hotfix Coder Neo V7 (`hotfix neo-v7`)

Neo V7 is a copy of [Neo V6](../neo_v6/README.md) and the first Neo built for Hotfix's identity layer. Everything V6 does (pipes, scroll follow, simulated streaming, Undo, Stop, clipboard, the Forge welcome screen, and the credit line) works the same here, and the V6 README remains the reference for it. This file covers only what is new.

## Where identity lives

Hotfix's identity is not drawn by the interface. It lives in the harness, so every interactive client (Neo V7, older Neo versions, Hotfix Studio, and RPC) speaks with the same character:

- `hotfix_harness/prompt/identity/SOUL.md` rides in the frozen Zone 1 system prompt of every interactive session: who Hotfix is, its voice, and its working defaults.
- The deeper reference documents (`ORIGIN.md`, `NATURE.md`, `CRAFT.md`, `COLLABORATION.md`) are attached automatically when the person asks an identity question, and the agent can read them at `@self/prompt/identity/`.
- Each session mode tunes the defaults through the Zone 4 mode notice, including two personality switches from `MODE_SPECS`: `radar` (one-sentence adjacent pitches) and `next_steps` (the `suggest_next_steps` tool).

See [`prompt/identity/README.md`](../../../../hotfix-harness/src/hotfix_harness/prompt/identity/README.md) and [`docs/MODES.md`](../../../../../docs/MODES.md).

## What changed from V6

### Next-step chips (`NextStepChips` in `transcript.py`)

After a meaningful milestone the agent may call `suggest_next_steps` with 2 to 5 short next moves (usually 3; 4 or 5 only when the choices are genuinely distinct). The harness emits `hotfix_next_steps {steps}` without pausing the conversation. Neo V7 handles it like this:

- On attach, `bridge.py` declares the `next_steps` capability (`SessionEngine.declare_client_capabilities`). The Strategist only offers `suggest_next_steps` to a client that declared it, so the REPL, RPC clients, and older Neo builds never get a tool whose chips they cannot draw, and the agent never believes it offered options nobody sees.
- The agent calls the tool last, in the same message as its reply, and the harness ends the turn right there with that reply (no second model call, so no "click the chips above" filler, and the real answer stays the turn's reply and transcript entry).
- Once the chips are on screen, `app.py` sends the engine a receipt (`note_next_steps_shown`), logged as `hotfix_next_steps_shown` in the session's event log, so a trace shows both what was offered and what was drawn.
- `bridge.py` passes the event through and hides the tool's own row (`HIDDEN_TOOLS`), so the chips are its only rendering.
- `app.py` holds the steps until `turn_end`, then mounts one `NextStepChips` row directly below the closed turn pipe. A turn that ends suspended on a question card, or with an error, gets no chips.
- Clicking a chip sends its label as the next message through the normal submit path (slash routing, readiness check, and the wait-for-idle guard all apply). A row can be used once. A step may also name a `mode`; that click switches to the mode, then sends the label.
- The chips disappear when the next message starts, on Undo, and on a new or resumed session. Typing something else is how the person says no; nothing is remembered or repeated. This is the "silence means drop it" rule from `SOUL.md`.
- Each chip is one full-width row, never two side by side. A label that does not fit the row ends in `...` on screen; clicking still sends the full text.

Planner mode has `next_steps` off, because `propose_plan` and its approval card are how a planning turn ends.

### Mode switches (`ModeSwitchCard` in `transcript.py`)

A plan approval card answers with the choice id, so a click works in every language. Typing a short yes (`yes`, `go`, `build`, `do it`, `approved`, `proceed`, `looks good`) also approves and switches to Executor. When that Executor turn finishes, the session returns to Coder and the transcript shows `Plan finished. Switched to Coder.`

A mode offer is a `ModeSwitchCard`: one sentence, two buttons, and no text field. Enter or 1 switches, Esc or 2 stays, and typing a new message counts as staying.

### Polish pass (layout unchanged)

**One ordered presentation timeline (`app.py`).** Agent text always pseudo-streams at the `RevealQueue` rate (10 characters per 0.05 s, faster on large backlogs), even when the model or the final `turn_end` reply arrives in one burst. While prose is still being revealed, every structural event (tool rows, lanes, delegations, questions, notices, and `turn_end`) waits in `_ui_backlog` and is replayed in arrival order once the text ahead of it is written (`RevealQueue(on_drained=...)` calls `_replay_backlog`). Nothing flushes the prose early any more. A `turn_end` whose reply was never streamed feeds the unrevealed part (`_unrevealed_reply`) into the prose queue and re-queues itself behind it, so the footer always lands after the last word. Stop, Undo, a new session, and the next message fast-forward everything (`_flush_stream_queues`, `_discard_backlog`).

**Laser-etch edge (`markdown.py`, `ProseBlock`).** `NeoMarkdown` is Textual's `Markdown` with etch-capable paragraphs and headings. Each revealed character ages from the stage background, through the theme's primary heat hue, to its own final color (body text, or a heading tint) over `ETCH_SECONDS` (the time the reveal takes to write about 50 characters), so the newest ~50 characters glow and a finished reply is exactly its plain render. Motion off turns it off.

Streaming is append-only: `NeoMarkdown.feed` queues chunks into Textual's in-place `Markdown.append`, one call at a time. (`Markdown.update` removes and remounts every block on each call, which meant a full relayout 20 times a second and a frame where the etch was painted on blocks about to be replaced.) Etch cells are indexed forward from the start of the document, counting only visible characters of paragraphs and headings, so appending never moves an existing cell. That gives the etch one invariant, tested in `test_etch_never_re_tints_settled_text_and_never_remounts_blocks`: a cell's gradient position only moves forward in time, and settled text is never tinted again. The earlier version counted source characters back from the end; Markdown syntax, bullets, and tables have source characters but no etch cells, so the glow spilled onto settled text and flashed it from white back to red.

**Moving border on user cards (`UserMessage`).** The card draws its own rounded border so it can carry a gradient (brass, dark red, dark yellow, back to brass) that travels clockwise: a full loop in 6 s with motion full, 12 s with subtle, static with off. One 12 fps app timer advances the phase and repaints only cards on screen.

**Tail spacer (`TailSpacer`, `TranscriptScroll`).** The blank rows that let the newest line sit above the composer are a real widget at the end of the transcript, not scroll padding, so they scroll away when you read history and only show at the very end.

**No strobing anywhere.** Color may only change along a smooth path in time (an etch that ages one way, a gradient that drifts), never by jumping between unrelated hues.

**Thinking pulse (`kit.ThinkingPulse`, `pulse_colors`).** Ten scramble cells, then `Thinking...` and the elapsed seconds. The glyphs churn at about 20 fps, but each cell's color is a pure function of its position and time on a gradient through five colors of the theme (Crimson: ember red, amber, green, ice blue, violet; each theme lists its own under `pulse`). The row spans one stop, so it reads as one color leaning toward the next, and a new color peaks every 2.0 seconds (4.0 in subtle motion): a glide between neighbors, not a strobe. The cells ease in from the left over half a second. Subtle motion halves the rate; motion off shows static `Thinking...  12s`. The pulse is the turn pipe's live row (`PipeFrame.set_live_row`), so it is always the turn's last line until the turn ends.

**Quiet Stop (`kit.TurnLiveRow`, `kit.StopLink`).** Send stays Send for the whole run; it never turns into a red Stop button. Stop lives inside the running turn instead: the live row (`TurnLiveRow`) holds the thinking pulse on the left and a muted `Stop  esc` link on the right, and the row stays for the whole turn even while prose streams and the pulse is hidden. Clicking it (or pressing Esc) calls `stop_run` and the link reads `Stopping...` until the turn closes. The composer placeholder switches to `Steer the agent | Enter send | Esc stop` while a turn runs.

**Live steering (`transcript.SteerCard`, `bridge.py`).** A message sent during a run becomes a steer card inside the running turn, not a new turn. Its faint status line walks the delivery: `Delivered when scout report back` (or `Waiting for the agent`), then `Received` once the Strategist takes it, or `Received - specialists recalled`. In the interactive profile the Strategist answers at once even while specialists or tools are running: the side reply streams into the card (engine `message_update` deltas with channel `steer`, bridged as `steer_delta`), and its decision either lets the specialists finish (`continue`) or recalls them so it can replan (`recall`, the turn keeps going). Bridge mapping: `steering_queued` to `steer_open`, `steering_applied` to `steer_received`, `hotfix_steer_reply` to `steer_reply_end`. Fixture mode shows it with `--scenario steer`, and shot `10_steer_during_lanes.svg` captures it.

**Running and finished processes (`tokens.status_glyph`).** Every concurrent process carries a one-cell status glyph: a braille spinner while it runs (in the role color for lanes), a check in the ok color when it finishes, and a square in the warn color when it fails or is stopped. Lanes show it at the start of their head row (the tail is just the summary and time), tool rows at the start of their line, and the rail's TEAM list next to each member. Parallel groups count `2 running`, then `all done`. All spinners read their frame from the clock, so they turn in sync; one 12 fps app clock (`_tick_animations`) advances the user-card border and repaints only running, on-screen spinners. Lane outcome comes from the delegation status (`bridge.LANE_FAILED_STATUSES`).

**Wheel scrolling (`kit.WHEEL_LINES`).** One row per wheel or trackpad event (Textual's default is two, which terminals sending two events per notch turned into 4-row jumps). Fast flicks still travel because terminals send more events.

**Prose hierarchy (`tokens.heading_colors`, `neo.tcss`).** Body text stays paper. H1 and H2 are bold soft tints of the primary heat hue, H3 and links soft tints of the ice hue, list bullets and the quote bar match H2, and links keep their underline (H2 loses Textual's underline; its color carries it). The tints are derived from each palette, so every theme gets them.

**Theme keys.** Ctrl+T, and Cmd+T in terminals that forward it, cycle to the next theme with no dialog: the header clock shows `Theme: <name>` for 1.5 s. The choice is saved as `neo_palette` in `~/.hotfix/settings.json` (through `save_user_settings`, passed in by `launch_neo_v7`) and restored at startup. Every theme change (Settings, onboarding, the keys) goes through `_set_palette`. The Thinking picker moved to Ctrl+R and still opens from the Think chip. Terminal.app keeps Cmd+T for its own new tab, so use Ctrl+T there.

**Session name.** Clicking the date in the header opens an inline field. Enter saves a name of up to 60 characters, Esc cancels, and an empty name returns to the date. A long name shortens with `...` down to 8 characters before the clock drops its seconds. The resume list has a Name column, and its filter matches name, title, and id. `/rename` and `hotfix --resume` accept a name, an id, or a unique prefix.

**Transcript model (`model.py`).** Each mounted transcript event is also a segment dict (`id`, `turn`, `kind`, `data`, `expanded`, `height`, `width`). The screen still draws the same widgets. Copy Msg, Undo, Fork, and Ctrl+G quoting read the model. Live Copy Chat still copies `engine.transcript_markdown()`. Without that transcript, Copy Chat formats the model's user and prose segments.

**Block segments.** While a reply streams it stays one Markdown document, so the etch can append in place. When the reply finishes, and when a thought is expanded, the text is split at Markdown block boundaries into one widget per block. Thoughts stay Markdown. Copy Chat joins those blocks back into one agent reply.

**Service registry (`skills/capabilities/services.json`).** Interactive sessions pass `skill_dirs` and `credential_slots` to the harness. The registry lists 21 services. The Keys screen shows those extra slots. Guides land in the next capabilities package.

**Sidebar.** A new install starts with the left rail closed. Ctrl+B and Settings both persist the new state as `neo_rail`, and the next launch restores it. Mode chips, the welcome card, and the mode picker show the mode name only; `READ ONLY` and `PLAN ONLY` are gone from those labels. The guards themselves are unchanged, and the picker's Promise column still explains them.

**Fork (`TurnFooter`, `fork_from`, `kit.open_terminal_window`).** The fork icon on each turn footer saves the conversation through that exchange as a new session (`SessionEngine.fork`) and opens it in a new terminal window running `python -m hotfix_coder neo-v7 --resume <id>`: iTerm2, WezTerm, or kitty when you are in one, otherwise Terminal.app on macOS, the usual emulators on Linux, and Windows Terminal or `cmd` on Windows. If no window can be opened, the command is copied to the clipboard instead. The icon only appears with a live engine.

**Copy Snip and Markdown thoughts.** Every fenced code block in prose has a `Copy Snip` button in its top-right corner (`SnipFence`), and streamed code cards say `Copy Snip` too. Expanded thoughts render Markdown (tables, lists, fences), dimmed so they still read below the reply.

**Wording.** The rail's specialist list is headed `TEAM`.

**Multi-language support (`i18n.py`, `locale/*.json`).** Neo V7 supports seven languages (`en`, `es-419`, `pt-BR`, `fr`, `de`, `ja`, `zh-Hans`). `i18n.py` holds the language table, `t()`, `mark()`, `localized()`, and `relabel()` so every widget in the header, rail, welcome card, modals, and transcript updates in place. `Ctrl+O` cycles to the next language, `Settings` -> `Appearance` -> `LANGUAGE` picks one directly, and first-run onboarding opens with an animated greeting and native-name language list that live-previews behind the dialog. The chosen language is saved under `"language"` in `~/.hotfix/settings.json` and forwarded to `SessionEngine.set_language(...)`. `--language <code>` overrides it for CLI and `--shots` runs, and `--shots` now also captures `11_language_greeting.svg`. See [`locale/README.md`](locale/README.md).

**First-run setup and adding a model (`onboarding.py`).** A brand-new install (no language and no provider yet) starts on a welcome splash: the animated wordmark and one Get Started button. The steps that follow share one centered, bordered box sized to fit 80x24 and up, and each step has a filled main button so a mouse alone reaches the first chat. The order is welcome, language, route (Cloud API or Local), provider (Cloud only: OpenRouter, Anthropic, Google Gemini, OpenAI, Cerebras, Groq, DeepSeek, or a custom OpenAI-compatible URL; each named provider is one line with "key saved" in green or "no key" in red, aligned in one column, and Custom shows no status), connect, models, then theme. The Cloud and Local cards share one height, with each button on the bottom row. The Cloud connect step pairs a masked key field with Connect and a "Get a key at <site>" link; for OpenRouter, `openrouter_key_problem` rejects empty, shortened, wrong-prefix, and too-short keys instantly. The Local connect step lists detected servers with their status (ready, needs an API key, running with no model loaded, not running), takes a URL and optional key, and offers "Connect anyway" only after a server is found unreachable. Every check runs in a background worker with a "Checking..." state, and an answer that arrives after Back or any other step change is dropped. A passing check lists the provider's models and drops speech, guard, embedding, and moderation ids. When seven or fewer chat models remain, all of them are registered in `~/.hotfix/models.json` (context and output limits from the provider, price and thinking levels from the packaged catalog when the id is known) and the picking step is skipped. When more remain, or the provider listed nothing, the models step opens as before: catalog rows first, then the rest of the live list, a filter, and a typed-id row. Nothing is written until a passing check; then the connection is saved and only then the key to `secrets.json`, so a failed or abandoned add leaves no half-saved state. A saved custom endpoint whose host is `api.cerebras.ai` or `api.groq.com` resolves as Cerebras or Groq, keeping its saved key slot and models. On first run the theme step opens titled "You're connected" and Start chatting closes setup with the composer focused.

`open_add_connection` (Settings -> Model -> Add a model, Settings -> Replay onboarding, and `+ Add Model` in the picker) runs the same flow without the splash and language steps. Instead of the theme step it ends on a switch question, "Switch to <new> now" or "Keep <current>" (Esc keeps), skipped when the new route is the one already active. Either way the app reopens the model picker with the cursor on the new row.

**Cost only when known (`app.py`, `transcript.TurnFooter`, `rail.py`).** Dollar text appears only when every call in that turn (and, for the session total, every call in the session) had a price table or a provider-reported cost. A stated price of 0 still shows. An unpriced custom connection shows no `$0.0000` in the footer, the Session chip, or the rail.

**Cost only when known (`app.py`, `transcript.TurnFooter`, `rail.py`).** Dollar text appears only when every call in that turn (and, for the session total, every call in the session) had a price table or a provider-reported cost. A stated price of 0 still shows. An unpriced custom connection shows no `$0.0000` in the footer, the Session chip, or the rail.

**Thinking per model (`app.py`, harness `resolve_thinking`).** The Think chip, the rail, and Settings show `thinking_effective` from the engine, which is the level the next interactive request will send. A fresh install uses the ladder medium, then high, then low, then off. Extra high and max are never chosen automatically. The choice is remembered per `"<provider>/<model>"` in `model_thinking`. The picker lists only the active model's levels. A model with no levels shows `Think: none`. A model that cannot turn thinking off appends `(cannot be off)`. Switching model posts a one-line notice when the level moves. Off is sent as an explicit disable in each dialect. Eval sessions keep the old `default_thinking_level` path.

**Model picker and model state (`app.py`, `kit.py`).** The header chip, the rail, and the welcome card all read `SessionEngine.current_model()` (via `model_chip_label`), and `model_changed` events carry that same dict, so they never disagree. The picker (`open_model_modal`, a `ModelPickerModal`) puts connected providers on the left by short name (OpenRouter, Anthropic, Google, OpenAI, Cerebras, Groq, DeepSeek, then local servers and custom providers) and that provider's models on the right, with columns Model, ID, price in, price out, and Context. Price cells stay blank when the price is unknown. The last left rows are Refresh and Add provider. It opens on the provider and model in use. Left, Right, and Tab switch sides. The filter has focus on open and filters models; while filtering, each provider shows its match count. A typed id that matches nothing becomes `Use: <provider>, <id>` and runs `probe_model`; success registers and switches, failure shows the provider error and saves nothing. Below 90 columns the left side narrows and the right side keeps Model and price. Picking the active route is a no-op. Running local servers are probed in a worker (`_probe_local_rows`) and the models they actually serve are added when the probe returns. Opening the picker also refreshes detection at most once a day. The Model tab in Settings shows the chip label and a route line marked "(local)" or "(cloud)", and Left/Right switch Settings tabs unless a text field has focus.

### Diff lines and error containment

**One diff-line shape.** A diff line is a plain string everywhere in Neo V7, exactly as `rich_repl.edit_diff_lines` builds it: `"+ new"`, `"- old"`, `"  context"`, and `"..."` between hunks. The bridge forwards those strings unchanged as `diff_line` events, `DiffCard` streams them, the Files rail stores them as `hunks`, and `ReviewModal` paints them. Every reader styles a line through `tokens.diff_line_style`, never by unpacking it. Until 0.14.6 `DiffCard` unpacked `(lineno, sign, code)` tuples that only the demo fixture produced, so fixture-driven tests passed while every live `edit` raised `ValueError` and closed the app. Three tests now hold the shape in place: `test_demo_fixture_diff_lines_are_strings` (fixtures), `test_bridge_emits_diff_lines_in_edit_diff_lines_shape` (bridge), and `test_live_edit_diff_renders_without_crashing` (a real `edit` event through to the card and the Review modal).

**UI error boundary (`NeoV7App._handle_exception`).** Textual's stock behavior is to exit the whole app on any exception inside a widget handler, timer callback, or event handler. Neo V7 overrides that hook: once `on_mount` has finished (`_ui_ready`), an error is written to View Logs with its full traceback (kind `ui_error`), shown as an error toast, and the widget that raised (found by `_widget_in_traceback`) is hidden, because Textual has already stopped that widget's message loop and it can no longer repaint or prune itself. The session, the agent's turn, and the composer keep running. The stock exit still applies in three cases so real breakage stays loud: errors before the main screen is up (first-run setup opens after that point, so its errors are contained), headless runs such as tests and `--shots` (unless `contain_ui_errors` is set to True), and crash loops of more than `UI_ERROR_BURST` (5) errors inside `UI_ERROR_WINDOW_S` (10) seconds. `_handle_exception` is a private Textual hook, so `test_ui_error_is_contained` pins the behavior; a Textual upgrade that renames it fails that test instead of silently bringing the crash back.

This boundary is for interface bugs only. The agent's own failures (a failing test, a bad command, a rejected edit) already reach it as tool results and never touch this path.

### Launch

`hotfix neo-v7` is registered in the `ENGINE_BOUND_NEO` table in `cli.py`, next to `neo-v5` and `neo-v6`. A new engine-bound Neo version is one more line in that table.

## Known gaps

- Hotfix Studio and the rich REPL ignore `hotfix_next_steps` for now, so sessions there simply show no chips.
- The V6 known gaps still apply (narrow-width `Think` chip clipping, no mode color swatch, and the by-hand terminal key checks).

## Run

```bash
hotfix neo-v7
hotfix neo-v7 --shots /tmp/neo-v7-shots
```

`--shots` writes the same six SVGs as V6. The table shot (`04_table.svg`) also shows the next-step chips under the finished turn, `07_etch_midstream.svg` catches the laser-etch edge while a reply is being written, `08_scrolled_up.svg` shows history read from above with the tail rows scrolled out of view, and `09_essay_headings.svg` shows an essay reply with heading, bullet, quote, and link tints. `02_running_two_lanes.svg` and `03_thinking_expanded.svg` show the lane spinners and the gradient thinking pulse.
