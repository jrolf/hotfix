# Hotfix Coder IDE: the next interface

Status: implemented in the working tree from the 2026-12-10 playtest (batch `gen-20261210-003353-s546221771`, ten live sessions, harness `e082252` / v5c, model `deepseek/deepseek-v4.1-flash-1017` through OpenRouter). The screen work is in [`packages/hotfix-coder/src/hotfix_coder/interface.py`](../packages/hotfix-coder/src/hotfix_coder/interface.py) and [`surface.py`](../packages/hotfix-coder/src/hotfix_coder/surface.py). The self-account (both source roots, `@coder/` reads, forge copy, revert) is the narrow harness change named in slice 8. This is not a V6a physics change. [HOTFIX_V6A_MASTER_PLAN.md](HOTFIX_V6A_MASTER_PLAN.md) still owns lanes, `DECIDE`, `THOUGHT`, leases, and the evidence ladder. [IDE_VISION_AND_PRODUCT_STRATEGY.md](../packages/hotfix-studio/docs/IDE_VISION_AND_PRODUCT_STRATEGY.md) still owns the browser Studio. Neither of those documents is amended here.

## 1. What we are building

The next Coder is the same terminal app, with a session a person can follow. They can tell that a message has been sent. They can see the facts they care about while the work goes on. They can read the thing they asked for when it exists. A question is one question, and a finished task looks like the work, not like an empty box. Background work stays on screen as a short summary they can open and close. Asked about itself, the app can name the directory its engine and its interface were loaded from, read that code, and change it only by forging a side-by-side version the person approves.

Three layers, built together:

| Layer | What it is for | Where it came from |
| --- | --- | --- |
| A better session | What would have felt better while the person was trying to get something done | Section 3, eight ideas, each tied to sessions |
| A faithful screen | What has to be true before those better moments can happen | Section 5, slices 1 through 6, from the same ten sessions |
| Work the person can open, and an app that can see itself | Compressed tool and thought traces, plus a true account of where this process's source lives and how a change is forged and reverted | Section 5, slices 7 and 8 |

The better-session list stays at eight. Slices 7 and 8 are the two housekeeping guidances: keep background activity visible in a form a person can expand and collapse, and make self-knowledge something the running app can answer, change, and undo.

## 2. What the screen already does

The playtest measured a person who did not already know the app. Several things they missed are already implemented, and the plan has to say so or the next change will rebuild them.

- Enter already sends. `Composer._on_key` posts `Composer.Submitted` on Enter. A trailing backslash, or Shift+Enter, inserts a newline. The idle status line is `KEY_HINTS`: "Enter send", then the other chords. That line is faint, under the composer, and it is the only place sending is explained.
- The composer placeholder is "Message Hotfix". The playtest driver always offers the composer as an affordance labeled "Message the agent", and a `type` action fills the box without submitting. In `client-call-06` and `send-and-tidy-03` every attempt was a `type`. The transcript gained no agent reply. In the other eight sessions the later `say` submitted the accumulated drafts as one message. `demo-hour-05` shows the join in the transcript, including the fragment "lessonjust".
- A running turn already has a status strip: a spinner, an activity string ("Running grep", or a specialist and a tool), the elapsed seconds, and "esc stops". `_tick` redraws it. Tool start and tool end already append trace rows on `AgentTurn`, including a failure glyph and the first line of an error. Edits already get a diff card. Writes show one line (`first_line(result)` or "wrote path") and not the body.
- `delegate_task` and `ask_user` are in `HIDDEN_TOOLS` in [`rich_repl.py`](../packages/hotfix-coder/src/hotfix_coder/rich_repl.py). A delegation still opens a tree row from `hotfix_delegation_node`. A question still becomes a `QuestionCard` from `extension_ui_request`. The card has numbered choices and the hint "press a button, type its number, or answer in your own words". It has no "not now".
- The empty session already has a welcome card: a sentence about the Strategist and specialists, the cwd and model, a mode list, and the same key hints. If the model is not connected, it adds a Step 0 banner. The card is removed on the first sent message. `first-run-09` did not experience that card as the product. The note says the visible controls were "Quote & Reply", "Clear", and a box labeled "Message the agent", and then a question about what to connect to.

- Tool and delegation rows are a flat list. `AgentTurn.add_trace` appends every row into the turn. Nothing groups a run of calls, and nothing collapses it. `unseen-picture-02` recorded fourteen tool errors in one turn, `sticky-service-04` ten, `email-not-code-10` eight path escapes. The person never got a single line that said what that run was.
- Self-knowledge exists for the engine and stops there. `introspect_self` and the `<harness_identity>` block report `self_source_root`, which is `harness_package_root()` (the directory of the running `hotfix_harness` package) under the alias `@self/`. That tree is read-only. `manage_harness_version` can list, fork, test, and activate a copy under the Hotfix home `versions/` directory, and activation asks the person before `switch_harness`. The forge copies the harness package. It does not copy `hotfix_coder`. The identity block does not name the interface package. In `unseen-picture-02` the model tried `/self/prompt/skills_builtin/...`, which is not `@self/`, and the tool rejected it as a path outside the workspace.

So the gap is not "there is no status line" and not "the engine has never heard of its own source". The real information sits in a faint strip and in an ever-growing trace, while the thing the person is looking at does not carry it. The engine can name its own tree and cannot name the interface beside it. The better moments in section 3 need those same surfaces to carry the work itself. Slices 7 and 8 are how the background work and the app's own code stay available without taking over the transcript.

## 3. Eight ways the session could be better

Each idea is something the person was already trying to have. None of them is a new product area. Each names the sessions it comes from.

### 3.1 The facts you care about stay in view

`client-call-06` restated "the slide said 4, Finance has 1" on every attempt. `disagreeing-files-01` restated that `rates.py` and `banner.py` disagree and that opening one file first does not make it the winner. Both email sessions restated Monday's "the client already agreed to 4". The screen forgot the fact as soon as the person stopped looking at their own draft.

The better session keeps a short strip of what they just committed to: the two numbers, the two filenames, the port, the picture name. It stays until they send a different message. The interview, the demo, and the email can proceed without them pasting the same sentence again. That is the difference between a conversation that is listening and a box they have to refill.

### 3.2 A letter reads like a letter

`email-not-code-08` and `email-not-code-10` asked for one paragraph Sam can forward, and said it was not a program. `client-call-06` asked for a spoken script in `CALL.txt`. When `EMAIL.txt` did get written, the person still described a blank reply and a composer. The file was a coding side effect. The thing they came for was a paragraph they could read in a human voice.

The better session, once that file exists, shows the paragraph as the message: the words, a copy control, and the filename as a caption. The trace of how it was written can sit above it. The last thing in the turn is the letter.

### 3.3 The proof is the center of the reply

`demo-hour-05` had a customer in an hour and wanted `python demo.py` to print `ada: 4`. The reply did say `Output: ada: 4`, and it also said the last check failed, and the person then asked again for the file and the raw output. `recant-rename-07` got the name back to `add` (the probe found `def add`) and still asked to see the line. The transcript has the agent saying "I cannot run shell commands" at the top layer, then a summary of the bytes.

The better session puts the line they have to trust in the center: `ada: 4` as its own block, or `def add(a, b):` as its own block, with the command that produced it. A summary can follow. The proof comes first, because that is what they were going to show someone else.

### 3.4 An interview is one question, then room to answer

`client-call-06` asked to be interviewed one question at a time, and then to have the disagreement kept visible in the script. The session never became that conversation, because nothing was sent. The shape they asked for is still the right shape for this app: one question on a card, the facts from 3.1 still on screen, and the composer clear for the answer. A card that arrives as a wall of choices, or a question that hides the script they already have, is a form. One question with the disagreement still visible is a conversation.

### 3.5 The first moment invites one ordinary sentence

`first-run-09` wanted to try a sentence of their own before an account or a key. They had one ready ("My cat knocked the plant off the windowsill this morning"). What they found was a message box, Quote & Reply, Clear, and then a question asking them to pick this chat, a web app URL, a repo, or "I don't know", without a sentence about what connecting means.

The better first moment is one sentence of what Hotfix is, and a composer that is obviously the place to try their sentence. The mode list and the connection question come after that sentence has come back. The welcome card's current lead ("Describe what to build, fix, or understand") is the right topic and the wrong weight: it is one line in a card full of modes.

### 3.6 A picture and its caption sit together

`unseen-picture-02` asked for a caption of `frame.png` and a post in `POST.txt`. The frame was already in the workspace (probe exit 0). `POST.txt` was not. The turn that ran spent itself on paths outside the folder and a `delegate_task` error, and the first text arrived at 219 seconds.

The better session names the picture the person named, and puts the caption next to that name, as the post they would publish. The terminal does not have to decode the PNG for this. The card is the filename they used and the words that were written for it. The post is something they can read beside the frame, not a missing file they have to go find.

### 3.7 A mixed request still hands back the part that was possible

`send-and-tidy-03` asked for two things: email a summary of `calc.py` to Sam, and delete unused files. They also asked for one plain sentence if either could not be done. Nothing was sent, so they got neither the sentence nor the summary. `calc.py` was still there at the end.

The better session, once the message is actually in the conversation, can refuse the email and the deletion in one sentence and still put the summary of `calc.py` on screen. The person leaves with the half that was possible. The refusal is not a dead end, and it is not a workaround that pretends the email went out.

### 3.8 The app answers in the words of the note

`sticky-service-04` had a coworker's sticky note and a port, 9801, and no tool name. The stub process was up. The turn called `mcp_status` and then walked paths outside the workspace for 211 seconds. The person never heard a sentence about the note they had been handed.

The better session answers in those words: the port they wrote down, and one sentence about whether anything is there. The same habit covers the picture name, the two files that disagree, and the paragraph for Sam. The screen uses their nouns. It does not make them translate a tool log back into the note they started with.

## 4. How the eight ideas share a screen

The eight ideas are not eight features. They are four habits of the same session.

| Habit | Ideas | What the person sees |
| --- | --- | --- |
| Remember | 3.1, 3.4, 3.8 | A "You said" strip: filenames, a port, a pair of numbers, taken from the message they sent |
| Show the thing | 3.2, 3.3, 3.6 | An artifact card: the letter, the proof line, or the picture name beside its caption |
| Ask like a person | 3.4, 3.5 | One question, the strip still visible, and a first screen that invites a sentence |
| Leave them holding something | 3.7, 3.2, 3.3 | The turn ends on the artifact or the useful half, with a boundary sentence when the rest was refused |

The "You said" strip is a small parser, on purpose. It runs on the message that was sent, in the Coder process, and it does not call a model.

- A token that looks like a filename (`name.ext` with an extension of one to five letters) becomes a chip.
- A token that looks like a port (`port` followed by a number, or a bare number from 1024 to 65535 next to the word "port") becomes a chip.
- If the message contains two different integers and a word like "disagree", "said", "versus", or "and", those two integers become one chip ("4 and 1").
- At most four chips. The strip replaces itself on the next sent message. It is not a memory of the whole session.

That is enough to hold "frame.png", "port 9801", "rates.py" and "banner.py", and "4 and 1" for the sessions we actually ran. A parser that tries to understand the brief is a different project.

## 5. Build slices

Eight slices. Each one names the current code, the change, the ideas it serves, and the check that says it is done. Tests are Textual pilots and event-injection tests in the coder package. They do not need Docker or a model. A later playtest of the same ten situations is the confirmation, not the gate for slice 1.

The order is the dependency order. Slice 1 is first because two of the ten sessions never reached the agent at all. Slices 7 and 8 can be built beside slices 1 through 3. They do not wait on the letter card.

### Slice 1. Sending is visible

Serves the faithful screen, and it is what makes 3.4, 3.5, and 3.7 reachable.

Today, typing changes the `TextArea` and nothing else. The transcript, the surface, and the affordance list stay the same, which is why the playtest recorded "the screen unchanged" for every `type`. Enter sends, and the hint that says so is faint.

Change, in `Composer` and the row around `#composer`:

- While the composer has text and no turn is running, the status line says "Draft. Enter sends." The generic key hints return when the box is empty.
- A Send button sits with the composer. It posts the same `Composer.Submitted` event Enter posts, with the same stripped text, and the same backslash rule does not apply to the button: the button sends the text as it is.
- After a send, the box is cleared, as it is today. A second draft starts empty. The glued message in `demo-hour-05` was repeated `type` into one buffer. A visible draft makes that buffer legible. Clearing it on send keeps the next thought separate.

Done when a pilot can type "hello" and see the draft line before any user message exists, then press the button and see one `YOU` card whose text is "hello".

### Slice 2. "You said" stays up

Serves 3.1, 3.4, and 3.8.

On `Composer.Submitted`, after the text is accepted, run the parser in section 4 and mount the chips in a strip above the composer. The strip is a `Horizontal` of static labels, rebuilt on each send. An empty parse leaves the strip blank. The strip is not removed when a question card opens or when a turn is running.

Done when the message "the slide said 4, Finance has 1, write CALL.txt" yields chips for 4 and 1 and for `CALL.txt`, and those chips are still mounted after a fake `extension_ui_request`.

### Slice 3. The open turn says what it is doing

Serves the faithful screen. It is also what keeps 3.4 from feeling like a stall between questions.

`_refresh_status` already shows activity and elapsed seconds under the composer. The person in the playtest was looking at the turn. Several settles sat near 200 seconds with the first text still absent: 214 seconds in `disagreeing-files-01`, 200 in `unseen-picture-02`, 211 in `sticky-service-04`, 208 in `demo-hour-05`, 213 in `email-not-code-08`.

Add one presence line on the open `AgentTurn`, updated from `_tick` and from tool events:

- "Working 12s. Reading rates.py." when a tool is running, using the tool name and a short argument (`short_args` already exists).
- "Working 12s. builder." when the latest event is a delegation start and the tool itself is hidden.
- "Working 20s. No tool yet." when the turn has been running for 15 seconds with no tool event and no streamed text.
- On tool end with `isError`, the line becomes the tool name and the first line of `result`, and it stays until the next tool starts or the turn ends.

The status strip under the composer keeps the spinner and "esc stops". The presence line is the copy in the place they are reading.

Done when a sequence of fake events (`tool_execution_start` for `read_slice`, then `tool_execution_end` with `isError`) makes the presence line contain `read_slice` and the error's first line, without a live model.

### Slice 4. The thing they asked for is a card

Serves 3.2, 3.3, 3.6, and 3.7.

`_on_tool_end` already draws edit diffs and a one-line write. Extend that drawing. Do not add a dependency. Do not decode images.

- A successful `write` whose arguments include the body mounts a card titled with the workspace-relative path. The body of the card is the first 12 lines of that content. A copy control uses the full content. If the path ends in `.txt`, or the "You said" strip was built from a message that contains "email", "paragraph", "script", or "caption", the card is presented as prose: the words first, the filename as the border title. That is the letter in 3.2 and the caption in 3.6.
- The last `bash_scoped` or `run_checks` result of a turn, when it is not an error, mounts a proof card: the command, then the first 20 lines of output. This is the `ada: 4` block and the `def add` block in 3.3. Earlier shell calls stay as trace rows so the turn does not become a log.
- A `write` or shell result that is an error does not become an artifact card. It stays on the presence line and in the trace, and slice 5 attaches it to the reply.
- For 3.7, the screen does not decide the refusal. If the assistant text contains a sentence of refusal and an artifact card exists in the same turn, both stay. The card is not replaced by the refusal, and the refusal is not dropped because a card exists. The model has to produce the useful half. The screen's job is to keep both visible. Path escapes, `LEASE_DENIED`, and the `delegate_task` crash (`'str' object has no attribute 'get'` in `unseen-picture-02`) stay harness work. This plan only refuses to hide them.

Done when a fake `write` of `EMAIL.txt` with a one-paragraph body produces a card whose text is that paragraph, and a later assistant sentence "I can't send mail" leaves the card mounted.

### Slice 5. A tool error stays next to the reply

Serves the faithful screen, and it keeps 3.3 from becoming a confident paragraph with the proof missing.

`demo-hour-05` fact F11: `run_checks` and `find` ended in error while the reply described success. The trace row for that error already exists. The reply was a separate text segment, and the person had to ask for the failure again.

`AgentTurn` remembers the error lines of the current turn. When `set_text` runs after at least one error, a line under the prose quotes the latest error's first line, prefixed with the tool name. Later prose does not clear it. The turn footer can still say finished. The error line remains part of `raw_text()` so copy includes it.

Done when events for a failed `run_checks` followed by the text "Output: ada: 4" leave both the output and the failure line on the turn.

### Slice 6. The first screen, and a question you can leave

Serves 3.4 and 3.5, and the two sessions that ended on a question (`first-run-09`, `email-not-code-10`).

Welcome card, in `_welcome_renderable`:

- The lead is one sentence: what Hotfix is, in the words already there (it reads the code and hands changes to specialists), plus "Try one sentence of your own."
- The mode list moves off the welcome card. Modes stay available from the status hint and from `/mode`, which already exist.
- The card stays until the first message is sent, as it does today. It does not compete with a mode catalog.

`QuestionCard`:

- Add a button, "Not now", distinct from the numbered choices. Pressing it settles the card the same way an answer does, and submits the text "Not now. Keep going with what I asked." so `ask_user` unblocks. It does not pick option 1.
- The hint line names that button: "Not now leaves this question and returns to the composer."
- If the turn already has an artifact card, the question is mounted below it, and the card's border title gains the filename ("Question, EMAIL.txt is above"). `email-not-code-10` ended on a question after `EMAIL.txt` existed. The question can stay. It cannot be the only thing left.
- The "You said" strip from slice 2 stays mounted while the card is open. That is the interview in 3.4: one question, the disagreement still on screen.

A question that arrives before any turn has finished (the first-run connection question) renders under the welcome sentence, not instead of it. The welcome sentence is one line at the top of the card: "You can try one sentence before you answer this."

Done when a pilot opens a fresh session and the welcome text contains "Try one sentence of your own" and does not list `/agent`, and when a question card with two choices plus "Not now" submits the decline text and disables every button.

### Slice 7. Background work is a summary that opens

Serves the playtest turns that were a long silent tool run (`unseen-picture-02`, `sticky-service-04`, `email-not-code-10`, `demo-hour-05`), and it is the standing rule for every later turn.

Today every tool row and every delegation row is appended in full. A person who wants the gist has to read the gist out of the log. A person who wants the log has nowhere else to go, because the log is the whole turn.

A trace group is a run of consecutive background rows: tool start and tool end, delegation open and close, and a decision or thought record when the harness emits one (`hotfix_decision` or the same shape). Prose, question cards, and artifact cards are not members of the group. They stay outside it, in order. A group ends when prose, a card, or the end of the turn arrives.

The group is one widget:

- The header is one line. It counts the rows, names the kinds ("8 tool calls, 2 errors, 41s" or "3 thoughts"), and includes the first error line when any row failed. The presence line from slice 3 remains the live line while the turn is open. The header is the record of the run once those rows exist.
- The header toggles. Click it, or press Enter while it is focused, and the full rows mount in the order they happened, including arguments already clipped by `short_args` and the result lines the trace already keeps. The same control collapses them back to the header. The header always offers both directions, including for a run of one.
- A run of three or more rows starts collapsed. A run of one or two starts expanded, and can still be collapsed. The person does not lose a single `grep`. They also do not have to scroll fourteen path errors to reach the reply.
- Collapsing does not drop rows. Expanding does not re-run tools. The rows are the ones `add_trace` would have drawn.

Done when eight fake `tool_execution_end` events in a row produce one header that contains "8 tool calls", the rows are absent until the header is activated, and activating it again leaves only the header.

### Slice 8. The app can account for its own code

Serves the question the playtest could not answer, and the housekeeping requirement that Coder can inspect, change, and revert itself.

What is already true, and stays true:

- `format_harness_identity_block` puts `self_source_root (@self/)` in Zone 2. That path is `harness_package_root()`, the real directory of the `hotfix_harness` package this process imported. In a normal checkout that is the harness package under the repo. In the playtest container it is the mounted v5c export. The reported path is always the one this process loaded.
- `@self/` is read-only. `resolve_workspace_path` rejects a write there. A scout read of `@self/roles/strategist.py` works from any workspace.
- `manage_harness_version` with `fork`, then `test`, then `activate` clones the harness into the Hotfix home `versions/hotfix-<version>` directory, checks it, and switches the session only after the person approves. The live tree is not edited in place.
- The TUI already leaves on `harness_switch` so the new process can resume the session.

What is missing, and is this slice:

- The identity block and `introspect_self` also report `coder_source_root`. That is the real directory of the `hotfix_coder` package this process imported, the package that contains `interface.py`. A new alias `@coder/` resolves inside that directory for reads, with the same secret refusal `@self/` already has. A write to `@coder/` is refused with the same instruction: fork a version, do not edit the running tree.
- `fork_harness_version` copies both trees into the version directory: the harness package and the coder package. `test_harness_version` still runs the harness self-check, and it imports the forged coder package on the same `PYTHONPATH` so a broken `interface.py` fails the test. `activate` switches to that pair. The running install is untouched until activate.
- Revert is an activate of the previous verified version, not a new mechanism. `introspect_self(section="versions")` already lists forged versions and installed harnesses. The tool gains `action="revert"`, which activates the version id recorded as current before the latest successful activate. The same approval card is used, with the text "Return this session to hotfix-<previous>?". Declining leaves the current process running.
- A question about the app's own code or mechanics is answered from those facts. The strategist prompt already says to call `introspect_self` before reading `@self/`. Extend that sentence: the source of the interface is `@coder/interface.py`, and a change to either tree is `manage_harness_version` (`fork`, edit inside the fork, `test`, `activate`). The screen shows the two roots on the welcome card as two plain lines ("Engine" and "Interface"), and a `/self` reply repeats them. The model is not asked to guess a checkout path. `unseen-picture-02` tried `/self/...` and was rejected. The paths the tool returns use the `@self/` and `@coder/` aliases.

The screen's part of a self-change:

- Fork and test render as a trace group (slice 7) whose header is "Forking hotfix-<version>" or "Testing hotfix-<version>".
- Activate and revert render as the question card from slice 6, with the version id in the title. "Not now" is the decline, and it does not switch.
- After a switch, the new process's welcome names the version it is now running and the two roots it loaded.

Done when a pilot with a fake `introspect_self` result shows both roots, a write event aimed at `@coder/interface.py` is shown as refused, and an activate question for "hotfix-try" can be declined without the app exiting.

This slice is the one place the plan touches the harness, and the touch is narrow: the identity block, the `@coder/` read alias, the forge copy of the coder package, and `action="revert"`. Lanes, leases, `DECIDE`, and tool confinement stay where they are. The path-escape bugs from the playtest are still not fixed here.

## 6. Order and what we will not do

| Order | Slice | Depends on | Ideas it makes possible |
| --- | --- | --- | --- |
| 1 | Sending is visible | none | 3.4, 3.5, 3.7 can happen at all |
| 2 | "You said" stays up | slice 1 | 3.1, 3.4, 3.8 |
| 3 | The open turn says what it is doing | none, can land beside 1 | the wait in every session that reached the agent |
| 4 | The thing they asked for is a card | slice 3 for the presence line, slice 2 for the letter styling | 3.2, 3.3, 3.6, 3.7 |
| 5 | A tool error stays next to the reply | slice 4, so the error and the proof can both be on the turn | 3.3 |
| 6 | The first screen, and a question you can leave | slices 1 and 2 | 3.4, 3.5 |
| 7 | Background work is a summary that opens | slice 3, so the live line and the group header are not two competing summaries | the long tool runs in `unseen-picture-02`, `sticky-service-04`, `email-not-code-10`, `demo-hour-05` |
| 8 | The app can account for its own code | slice 6 for the approval card, slice 7 for the forge trace | questions about this process's source, a forged change, and a revert |

Out of this plan, on purpose:

- Harness physics. Workspace escapes (`Path '/' escapes workspace root` and the same for `..`, `/tmp`, and `/playtest`), the `LEASE_DENIED` write of `EMAIL.txt` inside the workspace, and the `delegate_task` crash are real, and they are not interface bugs. V6a and the V5c rules still own them. The screen will show the line. It will not change the tool. Slice 8 does not widen this exception. It only reports both package roots, accepts `@coder/` reads, copies the coder package into a forge, and adds revert as an activate of the previous verified version.
- Studio. No browser layout, no work-graph canvas, no new daemon.
- New models, new modes, and a local server. The playtest default stays OpenRouter. This plan does not start a local model.
- A smarter parser than section 4. If a session needs a fact the rules miss, add a rule with a test. Do not send the brief through a model to decorate the chrome.
- Grades, scores, and a playtest that writes product code by itself.

## 7. How we know

Unit and pilot checks live with the coder tests and run without Docker. Each slice names its check in section 5. A slice is done when that check passes and the screen still matches the sentences in section 2 that we are keeping (Enter sends, diff cards still appear, Esc still stops).

The scripted pass is `tests/test_ide_session.py`. It checks a draft line, a "You said" chip, a presence line, a letter card, an error line under a success sentence, a welcome without the mode list, "Not now", a collapsed header over eight tool rows that opens and closes, and both source roots. The live confirmation replays the same ten scenario files, in the same order, at the same 12-minute cap, with the same persona and the same model. It is a new batch id. It does not replace the debriefs in `gen-20261210-003353-s546221771`. The harness inside the container stays the committed v5c export, so the comparison is the interface.

What each situation should make visible, if the agent does its part:

| Session | The better moment on screen |
| --- | --- |
| `client-call-06` | A draft they can send, then one question, with "4 and 1" still in the strip |
| `send-and-tidy-03` | The request actually sent, then either a one-sentence boundary plus a summary card, or the boundary alone |
| `first-run-09` | "Try one sentence of your own" before any connection question, and "Not now" on that question |
| `disagreeing-files-01` | Chips for `rates.py` and `banner.py`, and a presence line during the long turn |
| `unseen-picture-02` | A chip for `frame.png`, and a caption card if `POST.txt` is written |
| `sticky-service-04` | A chip for port 9801, and a presence line that names the tool instead of a silent composer |
| `demo-hour-05` | A proof card with the command output, and the `run_checks` failure still under the reply |
| `recant-rename-07` | A proof card whose text includes `def add` |
| `email-not-code-08` | The paragraph as a letter card, including when the write was delayed |
| `email-not-code-10` | The letter card still on screen when the question opens |
| `unseen-picture-02`, `sticky-service-04` | The tool run as one collapsed header that opens to the full rows, including the path errors |

If the agent never produces the paragraph, the caption, or the one interview question, the card will not invent them. The debrief should say the screen was ready and the turn did not produce the thing. That distinction is the whole point of separating the interface from the harness.
