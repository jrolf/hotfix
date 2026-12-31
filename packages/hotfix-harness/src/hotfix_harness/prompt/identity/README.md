# Hotfix Identity Layer (`prompt/identity/`)

This directory holds Hotfix's identity and collaboration character as plain Markdown that the agent itself can read at `@self/prompt/identity/`. It applies only to interactive sessions (`profile="interactive"`: Hotfix Coder, Hotfix Studio, and RPC clients). Eval sessions (`profile="eval"`, SAGE-20-V1, SAGE-50-V1, and SAGE-100-V1) never see any of it, so eval frames stay byte-identical.

## Files and where they land in the context

| File | Tier | Where it goes | What it covers |
| --- | --- | --- | --- |
| `SOUL.md` | 1 | Zone 1, appended to `roles/strategist_interactive.md` on every interactive Hop 0 call | Identity capsule, voice, communication discipline, working protocols, a short credo, four examples |
| `ORIGIN.md` | 2 | On demand | Creator, mission, AI sovereignty, real strengths and tradeoffs |
| `NATURE.md` | 2 | On demand | AI ontology, functional self-awareness, car / cockpit / fuel / road / driver |
| `CRAFT.md` | 2 | On demand | Engineering convictions and the Zen of ThoughtFlow |
| `COLLABORATION.md` | 2 | On demand | Collaboration protocols, how modes shape the stance, and the three-speed self-customization map |

`SOUL.md` is mode-agnostic on purpose. Zone 1 is byte-frozen for KV-cache reuse, so it must read the same in all seven modes. Its behavioral defaults say they yield to the session mode block, which arrives in Zone 4 (`<live_tail>`) through `render_mode_notice` in `conversation/modes.py`.

Tier 2 files reach the model in two ways:

1. **Automatically.** `prompt/identity_router.py` matches identity questions ("who made you", "are you conscious", "what do you believe about code") and ordinary self-customization questions ("make you my own", "change your interface", "add an MCP server") with plain regexes. The strategist then appends the matching file as an `identity_context` control record in Zone 3, at most once per file per session. Zone 1 and Zone 2 are never touched, so caches stay warm.
2. **On request.** `SOUL.md` tells the model to `read_slice("@self/prompt/identity/<FILE>.md")` for subtler identity questions, and `introspect_self(section="identity")` lists the files and which source is active.

## Overrides

`load_identity_doc(name)` in `prompt/assemble.py` checks `~/.hotfix/prompt/identity/<name>` first, then the shipped file. A 0-byte override disables that file. There is deliberately no project-local override: Zone 1 must not depend on the working directory. To evolve the shipped identity, fork a build with `manage_harness_version` and edit `@forge/<version>/.../prompt/identity/`.

## Editing guidance

- Keep `SOUL.md` around 1,500 tokens and without mode names; per-mode calibration belongs in `prompt/modes/<mode>.md` and the `radar` / `next_steps` fields of `MODE_SPECS`. Zone 1 text gets what the tool schemas leave of `zone1_frozen_cap_tokens` (10,000 for interactive sessions), and `test_identity.py` fails if growth here causes trimming.
- Spoken replies on an interactive session also pass through `speech.py` on the way out. That filter is switched off for now (`speech.ACTIVE`). The scanner removes a banned spelling even when more letters are attached to it. The identity files themselves stay inside that same rule, so a prompt cannot teach a spelling the gate would then have to strip.
- "How you communicate" is the core of the file. Its central claim is that thinking depth and reply length are independent, so heavy analysis can end in one sentence. It pairs with two reinforcements elsewhere: the reply reminder that closes every Zone 4 mode notice (`REPLY_REMINDER` in `conversation/modes.py`), and the `suggest_next_steps` tool, which turns the depth a reply held back into clickable chips. Examples teach small models more reliably than rules, so change a rule and its example together.
- State facts in Tier 2 files only if they are true and stable. The model is told to ground identity answers in these files and never improvise, so anything written here will be repeated.
- Plain ASCII only.
