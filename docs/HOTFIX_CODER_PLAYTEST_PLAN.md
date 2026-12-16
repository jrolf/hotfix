# Hotfix Coder playtest: an observer that can see the screen

Status: implemented. The old observer's record is the overnight batch `gen-20261210-003353-s546221771` and the replay `replay-20261210-coder-ide`, both on harness `e082252` / v5c with `deepseek/deepseek-v4.1-flash-1017` through OpenRouter. One instrument check, `instrument-20261210-observer` on `send-and-tidy-03`, used those same pins and the same 12-minute cap. It checks this observer. It is not a comparison with those two batches. The interface is in the working tree ([HOTFIX_CODER_IDE_PLAN.md](HOTFIX_CODER_IDE_PLAN.md)). The engine lives in [`packages/hotfix-coder/src/hotfix_coder/playtest/`](../packages/hotfix-coder/src/hotfix_coder/playtest/). This is not an interface slice, and it is not a V6a physics change.

## 1. What a playtest is allowed to conclude

A playtest supports a claim about a person using the terminal only when three things are true.

The simulated person is shown the text a person at the terminal would be looking at.

An action does what that person's hands would do. Typing adds to the draft. Sending submits the draft that is already there.

A fact describes what was on screen, and it says when a wait was the driver typing rather than the app working.

The engine fails all three. Another ten-session run on this engine cannot tell an interface success from an observer failure. The overnight ten and the replay stay the record of the old instrument. A run after this plan lands is a new instrument, and it is not a statistical comparison with those two batches.

Findings after the upgrade get one of four labels. Perception: the viewport did not contain the thing. Action: the driver's hands did something a person would not do. Clock: the timer mixed keystrokes with the app working. Product: the viewport showed the interface behaving badly. The debrief may say product only for the last one.

## 2. What the engine does today

The loop is `drive` in [`driver.py`](../packages/hotfix-coder/src/hotfix_coder/playtest/driver.py). Each step calls `observe`, asks the policy for one action, applies it through Textual's pilot, then settles. The app is opened at 130 by 46.

`observe` returns the surface name (`composer`, `question`, or `modal`), a list of buttons, the transcript, the last eight engine events, the clock, and the budget. The transcript is `UserMessage.raw_text` and `AgentTurn.raw_text()`. That agent text is the prose plus the latest error line. It does not include the presence line, a trace header, a letter card, or a proof card.

`_persona_user` in [`policies.py`](../packages/hotfix-coder/src/hotfix_coder/playtest/policies.py) then drops the engine events. The model receives the brief, the surface name, the button list, the transcript, the clock, and the budget. The README calls the `user` profile "the screen only". The payload is not the screen.

`affordances` lists real buttons, then always adds the composer as an affordance labeled `Message the agent`. The composer's own placeholder is "Message Hotfix". The status line says `Enter send` or `Draft. Enter sends.` The persona is handed a label the terminal does not paint. A `TraceHeader` is clickable in the app and is not a `Button`, so a collapsed "8 tool calls" line is never something the persona can click. `press` of page up while the composer is focused walks the composer's own history. There is no action that scrolls the transcript.

`screen_signature` is the surface, the modal name, the affordance ids, and the transcript. The draft line, the composer buffer, the presence line, headers, and cards sit outside it. `action_went_nowhere` records a dead end when that tuple is unchanged. The fact sheet then says the action "left the screen unchanged" even when the status line changed, which is what the replay dumps show for every unsent draft.

`say` focuses the composer, presses every character of the new text, then presses Enter. `type` presses every character and does not press Enter. `on_composer_submitted` clears the box only after a submit. So a `type` leaves text sitting there, and the next `say` types more characters into that same box. Enter then sends the join. `lessonjust` in `demo-hour-05` is that join. The interface sent the text that was in the box.

`screen_text` walks `Static`, `Markdown`, and `Button` and calls `str` on the content. A `Live` whose renderable is a Rich `Group` becomes the literal `<rich.console.Group object at 0x...>`. The welcome card and an open trace body are that object in `screen.txt`. The persona never receives `screen_text`. It is only the end dump, and the dump cannot be read for those widgets.

`first_agent_text_s` is stamped when the driver next reads `raw_text` after an action settles. A `say` that hits the turn timeout stamps the end of the wait. A letter that was on screen for minutes can still be "the first agent text arrived at the end." `turns` counts actions named `say`, so a click on Send would not count as a turn.

The busy fact uses the whole elapsed time of `apply_action` plus `settle`. For `type` and `say`, that includes `pilot.press` of every character. The 30 to 90 second "stayed busy after type" lines in the replay are mostly the driver typing. A live settle is allowed to wait up to 180 seconds, and a 12 minute session then spends a large share of its cap on keystrokes rather than on decisions.

The persona pin in [`generate.py`](../packages/hotfix-coder/src/hotfix_coder/playtest/generate.py) is the same model as the agent. The file already says a batch may point the persona elsewhere. The default does not.

## 3. What accurate means

The person sees one viewport. It is the 130 by 46 cells Textual has just painted, as plain text. The source is the same compositor update `App.export_screenshot` already renders into a recording Rich `Console`, then `export_text` instead of `export_svg`. No new dependency. When the welcome is on screen, the viewport contains "Try one sentence of your own." When a draft is unsent, the viewport contains `Draft. Enter sends.` and the words in the box. When a header, a letter, a proof, or `Not now` is inside the window, the viewport contains those words.

The person does not see widget ids, the engine event list, files they have not opened, or text that has scrolled off. They also do not see a walk of every `Static` in the tree, because that walk includes off-screen widgets and stringifies Rich groups.

They can scroll the transcript. The action scrolls `#stream` by one page. It does not send a key to the composer, because those keys recall draft history. The next observation is the new viewport.

The observation also includes the composer string on its own, so a wrapped line is not a guess, and a short list of the actions this person has already taken, so they can see that they already typed. Both are things a person at the keyboard knows.

Hands:

`type` inserts into the focused field and does not send. A string longer than 80 characters is placed in one edit. A short string may still go through keys. The session budget is decisions, not Textual's per-key delay.

`send` presses Enter. It inserts nothing. Clicking the button whose label is `Send` is the same act.

`say` stays for scripts and for a model that still emits it. It clears the field, inserts the given text, and sends. A script that says `hello` into an empty box still sends `hello`. A dirty box is replaced, not extended.

`click` hits a control whose visible text was in the viewport. Buttons keep working. A trace header is a control, labeled with its visible line.

`press` is a key that is not a stand-in for scrolling the transcript.

Clocks:

`keystroke_s` is how long the driver spent applying the edit.

`settle_s` is how long the app stayed busy after the edit.

"The screen stayed busy" is `settle_s`, and only when the engine was running or a question or a modal was up.

Facts:

An unsent draft is one sentence quoting composer text that a later send or say left in the box. A send or say whose box is empty afterwards clears the earlier drafts. A send that leaves the text in the box does not. Two types and then a stop produce one sentence, the text that remained.

"The viewport did not change" is the dead-end sentence. It is false when the draft line or the composer text changed.

A tool error whose first line is in the viewport is "on screen". The same error present only in the event list is "in the log only".

The first time a reply or a card is visible is stamped from the viewport, not from `raw_text` at the end of a timeout.

The analyst still gets a full plain-text scrollback at the end of the session, each renderable passed through Rich so a `Group` is its text. That file is not given to the persona.

## 4. What this will not do

No change to the product interface. If the viewport shows a real gap, that gap is a later interface change with its own evidence.

No vision model, and no SVG as the persona's eyes. The terminal is text. An SVG screenshot may be written beside the debrief for a human reader. It is not the observation.

No retune of the scenario briefs to force a click on Send. The persona prompt changes only so the actions mean what they say.

No claim that a future ten-session run is comparable to `gen-20261210-003353-s546221771` or `replay-20261210-coder-ide`. Those batches used this blind observer.

No new dependency. Rich and Textual already belong to `hotfix-coder`.

No second local model server, and no new default persona model. The same-model limit is named in section 7. Choosing a different persona model is a batch-file pin, and it waits until one is named.

The harness tree under test stays the committed export the runner already mounts. This plan edits the playtest package in `hotfix-coder`.

## 5. Build order

### Slice 1. The viewport is the observation

In `driver.py`, add `viewport_text`. It renders one full compositor update into a recording Rich console at the app's size and returns `export_text`. `observe` adds `viewport` and `composer_text`. `_persona_user` includes both. It stops omitting the screen.

The end-of-session `screen.txt` becomes that viewport. A sibling `scrollback.txt` walks the stream and renders each renderable through Rich as plain text, including a `Group`.

Done when a fresh app's first viewport contains `Try one sentence of your own.`, the persona payload contains that sentence, and the payload contains `Message the agent` only when those words are actually painted.

### Slice 2. Hands match a person

`send` focuses the composer and presses Enter.

`say` loads the given text, replacing whatever is there, then presses Enter.

`type` inserts. Over 80 characters, it loads the text in one edit and records `method: paste`. Under that, it may use keys and records `method: keys`.

The persona system prompt lists `type`, `send`, `click`, `scroll`, `press`, `note`, and `stop`. It tells the person to send the draft they can already see, rather than type it a second time. `say` stays accepted and means replace-and-send, so an old reply cannot glue.

Done when `type` of `hello` followed by `send` yields one user message, `hello`, and `type` of `hello` followed by `say` of `world` yields one user message, `world`.

### Slice 3. Facts and clocks tell the truth

`screen_signature` includes the viewport text and the composer text.

`apply_action` records `keystroke_s` separately from `settle_s`.

`build_facts` writes an unsent-draft sentence that quotes the composer. "Stayed busy" uses `settle_s` only, and only when the engine was running or a question or modal was up. A tool error is tagged on screen or log only. The first visible reply is the first viewport that contains agent text beyond the welcome. `turns` counts submitted messages, whatever the action was named.

The existing fact test that expects "left the screen unchanged: click choice:0" stays for a click whose viewport did not change. A new test covers a `type` that only updates the draft: that action is not a dead end, and a long keystroke time does not become "stayed busy".

### Slice 4. The person can point at what they see

Affordances include every enabled `Button` and every `TraceHeader`, labeled with the line that is visible. `click` with `match` resolves against that label. A header can be opened by the text `8 tool calls` without the persona knowing a widget id.

`scroll` takes `up` or `down` and moves `#stream` by one page. It does not call `Composer._recall`.

Done when eight fake tool rows start collapsed, a click on the header text expands them, and the next viewport shows a row. A scroll does not change the composer history.

### Slice 5. The debrief may cite only what was visible

Each action in `actions.jsonl` stores a clipped viewport from after the settle, so a later reader can see what the persona saw at that step.

The writer instructions in [`debrief.py`](../packages/hotfix-coder/src/hotfix_coder/playtest/debrief.py) require a sentence about what the person saw to pin a viewport fact. A tool error that is log-only is cited as the log. The deterministic drafter uses the same split, so a missing writer still cannot call a log line something the person saw.

[`playtests/README.md`](../packages/hotfix-coder/playtests/README.md) stops saying the `user` profile is "the screen only" and describes the viewport.

### Slice 6. Prove the instrument, then one live check

From `packages/hotfix-coder`, run `python -m unittest tests.test_playtest tests.test_ide_session -v`. `question_card` still passes.

Add one scripted scenario `playtests/scenarios/draft_visible.json`. It types, the recorded viewport contains the draft line and the typed words, it sends, and the transcript contains that text once.

After those are green, run one live scenario already in the catalog, `send-and-tidy` or `first-run`, at its existing cap, one container, the same model pins, no local server. Read the debrief for one question: did the notes refer to words that were in the viewport, and did a send submit only the draft. That session is a check of the instrument. It is not a grade of the interface, and it is not a rerun of the ten.

## 6. How we know the engine is accurate

The scripted session is the gate. The viewport contains the draft line. The persona payload contains that line. Send does not glue. A header opens by its visible text. A log-only error is labeled log-only. `question_card` still passes.

The live check answers a different question. If the persona still types and never sends, and the stored viewport shows `Send` and the draft, that is a persona-policy finding. If the viewport does not show the draft line, that is a product finding. The record has to make those two sentences possible. Today it cannot: the persona never receives the draft line, and the fact sheet calls the type unchanged.

## 7. The limit this plan leaves in place

The default persona model is the same model as the agent. A true viewport does not remove shared blind spots. The pin already lives on the person block in the batch file. Changing the default is a one-line edit once a persona model is chosen. This plan does not choose it.

Pasting a long draft in one edit is slightly less like watching fingers. It is the act of a person who has composed the sentence and put it in the box. The per-key path remains for a test that wants it. The default cutoff is 80 characters.

## 8. The contemplation record

`persona.jsonl` in the session cache is one row per persona model call, including a failed reply and its one repair. The row holds the viewport and composer text the person was looking at, the raw reply, the reasoning scratchpad, the one-line why, and the impression. The catalog persona call asks for a medium scratchpad on `deepinfra/fp8` with fallbacks off. A scenario file that names that model and omits the field still gets that route. The impression is a fact sentence beginning `The person expected:`. The scratchpad is not copied into the debrief, and the writer prompt says so. A Docker run writes the merged scenario, including the writer pin and without `api_key`, to `scenario.json` on the record mount and runs that file. The original path is passed as `--origin` so fixtures still resolve from the scenario's own directory. The debrief's first line says it was written by the pinned model, or that it was drafted from the fact sheet when the writer was absent or rejected. The ten-session batch that uses this file is a new instrument. The overnight batch and the replay stay the record of the old observer.
