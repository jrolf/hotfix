# Hotfix Coder Neo V6 (`hotfix neo-v6`)

Neo V6 builds on the live, engine-bound `neo_v5` interface with a sharper visual identity, full thinking-trace visibility, strategist/subagent pipes, and rate-limited simulated streaming. The "V6 Rework" section below describes the second pass (pipes, scroll follow, Undo, Stop, clipboard, credit fit) and supersedes the first-pass bullets where they disagree.

## What Changed from V5

- **Short model names**: Every display site (chip, rail, picker, onboarding, settings) renders `short_model_name(model_id)` (text after `/`), while keeping provider and full ID confirmation in the picker columns, chip tooltip, and Settings `Model route` row.
- **Unified smooth `HeatLine`**: Idle ambient drift is 25% faster (`0.0109375` per 0.1s tick) and running mode reuses the same cosine-bell painter at 30 fps (`0.04` step) with a continuous phase across state transitions.
- **Forge welcome screen (`WelcomeForge`)**: Animated ember-gradient block-letter `HOTFIX CODER` wordmark (`wordmark.py`), tagline, clickable seven-mode chip rows, `New chat` / `Resume a session` / `Connect a model` buttons, and a dim status line. Past sessions live inside `ResumeSessionModal`. Alternative concepts (`Forge`, `Pipeworks`, `Marquee`) are documented in `WELCOME_CONCEPTS.md` and selected via `welcome_style`.
- **Composer**: `#neo-composer` has `min-height: 3`, and clicking anywhere in `#neo-composer-box` focuses it.
- **Visual hierarchy**: Added `.neo-quiet` for low-contrast secondary rows, themed `MarkdownTableContent` borders via `$neo-table-line`, and colored `_BrandLink` in the top bar with `BRAND_GRADIENT`.
- **Thinking animation & traces**: Added `ThinkingPulse` (evolving-hash indicator), `ThoughtBlock` (collapsed-by-default expandable reasoning for hop 0 strategist and hop > 0 subagents), `bridge.py` passthrough for hop > 0 `message_update` events, and restored `PlanCard`, `ArtifactCard`, `hotfix_decision`, and `hotfix_verifier_gate` rows.
- **Message actions**: Removed `Quote` buttons (kept `Ctrl+G` selection quoting), standardized `Copy Msg`, and wired the `TurnFooter` trace button to copy the 16-char `event_id` while displaying the first 4 characters (`Trace: abcd...`).
- **Jump to Latest**: `#neo-jump-latest` lives in `#neo-dock` as an overlay directly above `#neo-composer-box`.
- **V5 gaps closed**: Added `CredentialEditModal` for `edit_credential` in Settings and `/sessions` + `/new` slash routing.

## V6 Rework

### Pipes (`PipeFrame` in `transcript.py`)

`TurnPipe`, `LaneCard`, and the parallel group no longer use CSS borders. Each is a `PipeFrame` that draws its own gutter in `render_line`: a rounded top elbow on the header row, a vertical rail down the body, and a rounded bottom elbow on the footer row. Children always start exactly three columns to the right of their parent's rail, so curves line up by construction at any nesting depth and any width. The painted-screen check that once measured pipe geometry at three widths lived in the deleted Neo V6 Textual suite and is not in the default unit battery. See [`docs/TESTING.md`](../../../../../docs/TESTING.md). `ThoughtBlock` timers stop when the block closes.

### Scroll follow (`TranscriptScroll` in `kit.py`)

The transcript follows the tail while `follow` is on. Following is driven by user intent, not position polling: wheel up, scroll up, page up, Home, or dragging the scrollbar upward turns follow off, and the Jump to Latest button appears. Scrolling back down to the tail, pressing End, clicking Jump to Latest, or sending a message turns it back on. Growth is caught in `watch_virtual_size`, so new content never leaves the view stranded. The stage keeps a 7-line bottom pad (`TAIL_PAD`) so the newest line never hugs the composer. The welcome screen calls `park_top()` so the wordmark stays visible.

### Rates

- Simulated streaming reveals 10 characters every 0.05 s (`STREAM_CHARS_PER_TICK = 10`, `STREAM_TICK_SECONDS = 0.05`), with a 2x catch-up once the backlog exceeds 4000 characters. Queues flush before tool, lane, and turn-end boundaries.
- `ThinkingPulse` ticks every 0.18 s (3x slower than V6.0, a 7.2 s loop).
- The welcome wordmark ember gradient advances 0.09 per frame (3x faster than V6.0).

### Messages and footer

`UserMessage` has one header row: `YOU`, the time, `Undo`, and `Copy Msg`. There is no border title or subtitle. The user box uses the brass accent. `TurnFooter` is a single row that closes the strategist pipe: status, duration, cost, session cost, Review changes, trace, and Copy Msg.

### Brand and color

The top bar brand is the fire emoji followed by `Hotfix Coder`. Each palette has three warm accent roles (`ACCENT_ROLES` in `tokens.py`, exposed as `$neo-brass`, `$neo-brass-deep`, `$neo-ember-deep`): gold for the user box and the Send label, dark gold for the Send border and the running composer, and dark red for Stop. Bright red and construction orange are no longer used on the user box or Send.

### Wordmark (`wordmark.py`)

The wordmark has five variants, chosen by `choose_wordmark(width, height)` as the first one that fits the stage: a 5-row single line `HOTFIX CODER` (79x5), a 5-row stacked version (41x11), a 3-row half-block line (46x3), a 3-row stacked version (23x7), and plain text. Mode chips and action buttons are packed into centered rows by `pack_rows`, so a chip wraps whole and is never partially shown.

### Mode picker

The mode chip opens a `TablePickerModal` with Mode, Promise, and Current columns, navigable with the arrow keys and Enter.

### Undo

`Undo` on a user message removes that message and everything after it, then leaves an empty, focused composer. The UI calls `SessionEngine.rewind(turn_index)` in the harness. Rewind rebuilds the session memory from the events before that user message (`rewind_memory` in `conversation/turns.py`), so it also works on resumed sessions that have no in-memory checkpoints. If a turn is running, Undo stops it first and waits for the engine to go idle.

### Stop

Stop (Esc or the Stop button) calls `engine.abort()`. The button immediately reads `Stopping...`, and the UI drops late content events from the aborting turn (`LATE_EVENT_KINDS`). If the engine does not end the turn within `STOP_WATCHDOG_S` (5 s), the UI closes the turn locally with a `Stopped` footer and ignores that turn's eventual real end. A message sent while the engine is still unwinding is held and sent once the engine is idle. On the harness side, `bash_scoped` refuses unpruned recursive scans of the filesystem root or home directory (`recursive_scan_refusal`): `grep -r`, `rg`, `ag`, `fd`, `find`, `du`, and `ls -R`. Its error points the model to the `grep` tool with a subpath. `test_abort_reliability.py` shows that abort interrupts a `sleep 60` shell call in both delegated and monolithic turns within 3 s.

### Clipboard and terminal keys

`NeoV6App.copy_to_clipboard` sends OSC 52 (Textual's default) and also writes the native clipboard through `copy_native_clipboard` in `kit.py`: `pbcopy` on macOS, `clip` on Windows, then `wl-copy`, `xclip`, or `xsel` on Linux. This matters because Terminal.app ignores OSC 52. The composer inherits Textual's `TextArea` bindings for cut (`ctrl+x`, `super+x`) and copy (`ctrl+c`, `super+c`), and adds `super+a` select-all.

Whether Cmd keys reach the app depends on the terminal. Terminal.app keeps Cmd+X, Cmd+C, and Cmd+A for itself, so use Ctrl+X to cut in the composer there. Ghostty, kitty, and WezTerm forward Cmd as `super`. In iTerm2, map Cmd+X to send the matching escape sequence in Profiles > Keys if you want it.

### Credit line

The credit is fitted to the measured open cells in its row (`_fit_credit`), tried in order as `James Rolfsen`, then `James`, then omitted. After painting, `_verify_credit` checks for clipping and steps down. The session cost in the controls row also shows only when it fits whole.

## Wordmark & Font Findings

A terminal emulator cannot change font faces mid-screen. Charm's terminal UI gets that look through Lip Gloss by applying a per-character truecolor gradient to ordinary text and hand-drawn block-character letterforms for the large logo. Neo V6 implements both natively in Textual/Rich (`tokens.gradient_text` and `wordmark.py`).

## Known Gaps

- At very narrow widths (around 60 columns) the `Think` chip in the composer controls row clips.
- The mode picker does not yet show a color swatch per mode.
- Real-terminal checks still to do by hand: Cmd+X and Ctrl+X cut in Terminal.app, native copy and paste into another app, and a live Stop during a slow tool call.
- Workspace switcher modal, harness-switch picker, and metadata export UI remain out of scope for V6 and are deferred.

## Run

```bash
hotfix neo-v6
hotfix neo-v6 --shots /tmp/neo-v6-shots
```

`--shots` writes six SVGs: welcome, two running lanes, expanded thinking, a table reply, the 80-column narrow layout, and a six-specialist turn in expanded density that shows every pipe elbow.
