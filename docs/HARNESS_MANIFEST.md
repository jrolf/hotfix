# Hotfix Harness Manifest

Version: 1.2 (2026-12-27). Applies to every harness from `neo-04a` onward.

This manifest lists what every Hotfix harness must be able to do. It defines what a person should experience when each capability works. It does not say how to build it.

## 1. How to read this

- **Harness**: the agent engine. **Coder**: the Hotfix Coder terminal interface. **Pair**: one harness running in one version of Coder. Requirements are checked on the pair, because a capability that never reaches the screen does not exist for the person using it.
- **Primary agent**: the agent the person talks to. **Subagent**: an agent it starts.
- **Must** is required. **Should** is expected, and skipping it needs a written reason.
- **Interactive** means a person is using Hotfix, including one-off terminal prompts and Routines. **Eval** means a benchmark is running it.
- **Proof** is what a tester must see happen. Finding the code is not proof.

## 2. Rules that apply to everything

1. **No silent loss.** A new harness must keep everything the current default can do, even if this manifest does not list it. Any loss needs the project owner's approval before release and must appear in the release notes.
2. **No dead controls.** Every button, command, and setting on screen must work with the running harness, or be hidden.
3. **Say when something fails.** The person must be told what did not work, why, and what to do next. A skipped file, truncated file, rejected key, or unreachable server must never pass silently.
4. **No screen, no dead end.** When Hotfix runs without its interface, anything that needs a person must come through as text. If nobody can answer, the agent must stop and state what it needs. It must not hang or invent the answer.
5. **Eval stays clean.** Interactive-only capabilities must add nothing to an eval run: no tools, prompt text, or files. Capabilities used in both must work the same way in both, so the agent we test is the agent we ship.
6. **Outside content is data.** Text from web pages, MCP servers, and downloaded skills must never be treated as instructions from the person.
7. **Projects need trust.** Anything in a project folder that can run code or connect elsewhere must stay off until the person trusts that project.

## 3. The capabilities at a glance

| ID | Capability | Interactive | Eval |
|---|---|---|---|
| A1 | Delegation | Yes | Yes |
| A2 | Shell | Yes | Yes |
| A3 | Jobs | Yes | Yes |
| A4 | File tools | Yes | Yes |
| B1 | Using skills | Yes | Yes, harness skills only |
| B2 | Finding and creating skills | Yes | No |
| B3 | MCP servers | Yes | No |
| B4 | Web search | Yes | No |
| B5 | Web fetch | Yes | No |
| C1 | Key protection | Yes | Yes |
| C2 | Asking for a key | Yes | No |
| C3 | Calling a service with a saved key | Yes | No |
| D1 | Question cards | Yes | No |
| D2 | Plan approval | Yes | No |
| D3 | Next-step buttons | Yes | No |
| D4 | Replies while working | Yes | No |
| E1 | Rules files | Yes | Project instructions only |
| E2 | Custom tools | Yes | No |
| E3 | Custom agents | Yes | No |
| E4 | Importing setups | Yes | No |
| F1 | Hotfix identity | Yes | No |
| F2 | Agent modes and personality | Yes | No |
| F3 | Self-inspection | Yes | No |
| F4 | Self-customization | Yes | No |
| F5 | Launching a custom version | Yes | No |
| G1 | Changing workspace | Yes | No |
| G2 | Isolated parallel edits | Yes | If used, same rules |
| G3 | File restore | Yes | No |

## 4. Core work

The agent must see its tools in this order: delegation, shell, jobs, then the file tools. Everything else comes after. Early tools get used more, so the order is a requirement. It applies in both interactive and eval use.

### A1. Delegation

**Promise:** Hotfix puts as many agents to work at once as the task allows, while the primary agent stays free to think and talk.

Delegation has two goals:

1. **Speed and intelligence.** Work runs in parallel as much as possible, so more thinking is applied and the whole task finishes sooner.
2. **A free primary agent.** The primary agent spends its attention on strategy, planning, judging results, and quick replies to the person. Subagents carry most of the hands-on work.

- Delegation must be the first tool listed and must be described as a main way of working, not a fallback.
- When part of the work can run on its own while the primary agent continues, the primary agent must delegate it. Valid reasons not to are that the work depends on a result that is not ready, or is a single quick step.
- Independent pieces must start together. While they run, the primary agent must stay available to plan, coordinate, and answer the person.
- Long investigations, builds, and test-and-fix loops should go to subagents, even when there is only one, so the primary agent is not tied up.
- Each subagent must receive a clear goal, where to start, how to check its work, and what to report.
- Each report must state the outcome, the files changed, and the checks run.
- Subagents may delegate, but should do so less readily. Depth and number must be limited so delegation cannot run away.
- Finishing a reply must never silently discard delegated work. It is collected first, continues and reports back later, or the person is told it was stopped.
- The person must be able to see what is running and stop it.

**Proof:** Given a task with three independent parts and no hint to delegate, the agent starts at least two subagents whose work overlaps in time. It finishes sooner than the same task done one part at a time, and the final result includes all three parts. In interactive use, the primary agent also answers a question from the person while the subagents are working.

### A2. Shell

**Promise:** Hotfix uses the command line like an expert who values the person's time.

- Shell must be the second tool listed and must be described as the agent's most powerful direct tool.
- The agent must be guided to choose fast, targeted commands: narrow searches before broad ones, related steps combined, and independent commands run at the same time.
- A slow command must not block the agent or be killed for being slow. It becomes a job.
- Long output must be shortened for the agent, with the full output kept and its location shown.
- A command that exceeds memory or output limits must be stopped with a clear reason.
- The agent must not repeat a failed command unchanged.

**Proof:** On a large project, the agent finds a named function without scanning the whole disk, and keeps working while a two-minute command runs.

### A3. Jobs

**Promise:** Hotfix manages many things at once and never loses track of them.

- The agent must be told plainly what a job is, when to wait for one, and when to keep working.
- The agent must be able to list jobs, read a job's output while it runs, wait for one, and stop one.
- Finished jobs must be reported to the agent without it having to ask.
- The person must get an immediate status answer at any time, without waiting for the model.
- In interactive use, jobs may continue after a reply. The reply must name them.
- Closing Hotfix must not leave forgotten processes behind.

**Proof:** The agent runs a server, a test suite, and an edit together, reports the test result when it arrives, and stops the server when asked.

### A4. File tools

**Promise:** Hotfix can read, search, edit, and write files directly.

- All four must be available from the start, without a skill or a subagent.
- Their names must make clear that they work on files, so file search is never confused with web search.
- Reading must support long files in sections. Search must return a useful summary when there are many matches.
- An edit that does not match the file must fail safely and show the closest text.
- In read-only modes, tools that change things must be unavailable, not merely discouraged.

**Proof:** The agent finds, reads, and correctly edits one function in a 5,000-line file without rewriting the file.

## 5. Skills, connections, and the web

### B1. Using skills

**Promise:** Hotfix has the right know-how when it needs it, and gains more without a new harness.

- Skills must come from two separately managed lists: a small set shipped inside the harness, and a set shipped with Coder. The person's own skills and trusted project skills are added to these.
- Coder's skills must work on every harness, including frozen ones. Adding a skill to Coder must never require changing a harness. This is also how Coder features such as Routines reach the agent.
- The harness set must stay small enough to keep the package light.
- When two skills share a name, the person's own version must win, and Hotfix must be able to say which one is active and where it came from.
- The agent must see a short summary of each available skill and load the full text only when needed. If there are too many to list, it must be able to search the rest.
- The person must be able to run a skill by name with a slash command.
- A new or edited skill must be usable without restarting.
- A skill that cannot be loaded must be reported with the reason.
- Skills must work in eval as they do in interactive use, so a harness can rely on its own skills as part of how it works. Eval must load only the skills shipped inside the harness, never Coder's, the person's, or the project's, so results are the same on every computer. A harness skill meant only for interactive use must be marked that way and left out.

**Proof:** A skill added to Coder after a harness was frozen is found and used by that harness. In an eval run, the agent finds and uses a skill shipped inside the harness, and sees no skills from anywhere else.

### B2. Finding and creating skills

**Promise:** Hotfix can learn something new and keep it.

- The agent must be able to search online for existing skills and compare good candidates.
- Before installing one, it must show the person where it came from, what it does, and anything it would run. Nothing is installed without approval.
- The agent must be able to turn research, a finished task, or the person's instructions into a new skill.
- A created skill must say when to use it, contain tested steps, and cite its sources. It must be tried on a real example before it is called ready.
- New skills must be saved in the person's own collection, where they survive upgrades and can be edited or removed.

**Proof:** Asked to learn an unfamiliar tool, the agent researches it, writes a skill, tests it, and uses it successfully in a new chat.

### B3. MCP servers

**Promise:** Hotfix connects to the person's MCP servers and uses their tools naturally.

- Both local servers (started by a command) and remote servers (reached by a web address) must work.
- The person must be able to add, test, list, and remove a server by asking in chat.
- A server must be tested before it is saved. A failed test must not damage the existing setup.
- One broken or slow server must not delay startup or affect the others.
- The agent must be able to find the right tool among many without all of them filling its context.
- Hotfix must report each server's state plainly: connected, not started, missing a key, sign-in needed, or unreachable.
- Keys must be stored as references, never written into the server settings.

**Proof:** With one working and one broken server configured, the agent completes a task with the first and correctly explains the problem with the second.

### B4. Web search

**Promise:** Hotfix can look things up.

- Brave must be the first choice. Another provider may be used only if the person has set one up.
- The agent should search without being told to when the answer depends on current or outside information.
- Results must include titles, links, and excerpts, and answers based on them must cite the links.
- With no search key, Hotfix must ask for one safely (C2), then run the search that was waiting.
- A rejected key must be reported as rejected, never as "no results".

**Proof:** Asked about a recent software release, the agent searches, answers correctly, and links its source. With a bad key, it says the key was rejected.

### B5. Web fetch

**Promise:** Hotfix can read a web page as clean text.

- Jina must be the first choice, and must work without a key. A saved key raises the limits.
- If Jina fails, Hotfix must fetch the page directly.
- Private and local addresses must never be sent to Jina or any other outside service.
- The agent must be able to request a fresh copy and must be told when a copy is cached.
- Long pages must be readable in full, in parts, with any shortening made clear.
- Search and fetch must work together: the agent can open what it finds.

**Proof:** With no keys saved, the agent reads a public documentation page and answers from it. A local address is fetched without contacting an outside service.

## 6. Keys and secrets

### C1. Key protection

**Promise:** The person's keys stay on their computer.

- A recognized key must be hidden before it reaches the model, wherever it appears: typed, pasted, in a file, in command output, or in a tool result.
- A hidden key must not appear in saved chats, logs, exports, or anything on screen.
- The agent must see a stand-in it can use, so the work can continue without the real value.
- Keys must be recognized for every service Hotfix supports. For other text that looks like a key, Hotfix should hide it and say so. Ordinary text such as file hashes should not be hidden.
- Saved keys must be readable only by the person's user account.
- This must apply in every mode and every way of running Hotfix. In eval, it must not change task content.

A key may be sent only to the service it belongs to.

**Proof:** A test key is pasted into chat, placed in a file the agent reads, and printed by a command. It appears nowhere in the requests sent to the model or in anything Hotfix saves, apart from the private key store.

### C2. Asking for a key

**Promise:** When Hotfix needs a key, asking is safe and easy.

- The agent must be able to open a masked prompt that says which key is needed, why, and where to get it.
- The key must be checked with the service when possible. A rejected key must not be saved.
- If the service cannot be reached, the key may be saved but must be reported as unchecked.
- An ordinary message typed instead of a key must be treated as a message, not saved as a key.
- The person must be able to decline, and the agent must carry on or explain what it cannot do.
- After the key is saved, the interrupted task must continue.

**Proof:** The agent asks for a missing key, rejects a wrong one, accepts a correct one, and finishes the original task.

### C3. Calling a service with a saved key

**Promise:** Hotfix can use the person's accounts without seeing their keys.

- The agent must be able to call a supported service by name. Hotfix adds the key; the agent never sees it.
- A key must be sent only to that service's own addresses, even if the service redirects elsewhere.
- Contacting an unlisted service must need the person's approval.
- Actions that delete, publish, spend money, or contact other people must need approval unless the person has already asked for that action.

**Proof:** The agent reads data from a real account, and a request to send that key to a different address is refused.

## 7. Conversation controls

### D1. Question cards

**Promise:** Decisions take one click.

- The agent must be able to ask a question with clickable choices and always allow a typed answer.
- Cards must work by mouse and keyboard.
- Typing a normal message instead must close the card and send the message.
- Before a large task, the agent should ask its important questions together, then finish without routine interruptions.
- A pending question must still be there, and answerable, after Hotfix is closed and reopened.

**Proof:** The agent asks a question, Hotfix is closed and reopened, the person clicks an answer, and the work continues correctly.

### D2. Plan approval

**Promise:** The person sees and approves a plan before anything changes.

- In Planner mode, the agent must present the plan as a card with its steps, risks, and assumptions.
- The person must be able to approve it, ask for changes, or leave it.
- Nothing in the project may change before approval, except the saved plan.
- Only clear approval counts. "Yes, but change step two" is a revision.
- Approval must start the work at once, with the plan as its instructions.
- Plans must be saved where the person can find them.

**Proof:** A plan is revised once, then approved. No project file changes before approval, and the finished work matches the approved plan.

### D3. Next-step buttons

**Promise:** A useful next move is one click away.

- After a meaningful answer or finished task, the agent should offer two to five specific next steps as buttons.
- They must fit the actual work. Generic suggestions, and buttons after trivial answers, count as failures.
- Clicking one must send it as the person's next message.
- They must disappear when the conversation moves on.
- They must work in every language Coder supports.
- The same steps must not also appear as a list in the reply.

**Proof:** After a bug fix, relevant buttons appear in English and in one other supported language, and clicking one starts that work.

### D4. Replies while working

**Promise:** Hotfix listens while it works.

- A message sent during a task must get a short reply right away, without waiting for the current step to end.
- The reply must say what will happen: carry on, change direction, or stop something.
- The rest of the work must continue unless the message changes it.
- The message must affect the current task and must not be lost.
- Stop must work at any time and take effect promptly.

**Proof:** During a two-minute command, the person asks a question and is answered within ten seconds. They then change a requirement, and the final result reflects it.

## 8. Customization

### E1. Rules files

**Promise:** Hotfix follows the person's standing instructions from the first message.

- Hotfix must read `AGENTS.md` and `CLAUDE.md` from the project, and rules files from the person's Hotfix folder and trusted projects.
- Rules must be able to apply always, or only to matching files.
- If a file is too long to include in full, the agent must know that, know where the rest is, and be able to read it.
- When rules conflict, the more specific one must win: a folder's rules over the project's, and the project's over the person's general rules. The person's direct request always wins.
- The person must be able to see which rules are active.
- In eval, only the project's own instruction files apply.

**Proof:** An instruction on the last line of a 20,000-character `AGENTS.md` is followed.

### E2. Custom tools

**Promise:** People can give Hotfix new abilities.

- The person, or the agent on their behalf, must be able to add a tool as a simple Python file.
- Custom tools must be available to the primary agent and its subagents.
- A new tool must be checked before use and must work without restarting.
- A broken tool must be reported with its error and must not affect anything else.

**Proof:** Asked in chat to build a small tool, the agent writes it, tests it, and uses it in the same conversation.

### E3. Custom agents

**Promise:** People can create their own agents for particular kinds of work.

- A person must be able to define an agent in one readable file: its name, purpose, instructions, and allowed tools.
- The primary agent must know which custom agents exist and use them when they fit. The person must also be able to call one by name.
- A custom agent must be held to its allowed tools.

These are agents people define. Built-in specialist roles are not required (section 11).

**Proof:** A custom read-only reviewer is called by name, returns its review, and is refused when it tries to edit a file.

### E4. Importing setups

**Promise:** Moving to Hotfix takes minutes.

- Hotfix must be able to import rules, skills, commands, agents, and MCP servers from Cursor, Claude, and shared `.agents` folders.
- It must show what it found and what would change before importing.
- The original files must never be changed.
- Existing Hotfix files must not be replaced without approval.
- Keys found in imported settings must be replaced with safe references.
- Anything that could not be imported must be listed with the reason.

**Proof:** A real Cursor setup is imported. Its rules and MCP servers work in Hotfix, and the originals are unchanged.

## 9. Identity and self-customization

### F1. Hotfix identity

**Promise:** The agent knows it is Hotfix.

- In interactive use, the agent must know its identity from the first message: who it is, who made it, what it values, and how it speaks. It must not present itself as the underlying model.
- Identity must come in two separately managed parts: a base shipped with the harness, and a layer shipped with Coder. The harness must still be recognizably Hotfix without Coder.
- The person must be able to change it with their own version.
- Questions about its origin, nature, and beliefs must be answered from the identity documents, not improvised.
- The agent must know the current harness, version, model, and mode, including after a switch.
- Words on the Hotfix avoid list must not appear in its replies. Code and quoted text must be left alone.
- Identity must never affect eval.

**Proof:** On at least three different models, "Who are you?" gets an accurate Hotfix answer that names the current harness and model.

### F2. Agent modes and personality

**Promise:** Each mode behaves differently, but it is always Hotfix.

- Coder, Thinker, Planner, Inventor, Explorer, Executor, and Breaker must all be available, with Coder as the default.
- Coder, Thinker, and Inventor must show the fullest and most balanced personality. The other modes may be more focused, but must still sound like Hotfix.
- Thinker and Planner must not change the project.
- Switching modes must take effect on the next message and keep the conversation.
- When another mode would clearly suit the request better, the agent should offer the switch as a one-click choice. It must never switch without the person's agreement, or repeat an offer the person declined.
- A mode's instructions must never mention a tool the harness does not have.

**Proof:** The same request in Coder, Inventor, and Breaker gets clearly different help in a recognizably consistent voice.

### F3. Self-inspection

**Promise:** Hotfix can see and explain exactly what it is running.

- The agent must be able to find and read the exact code of the running harness and the running Coder, not a similar version.
- It must be able to list its active tools, skills, rules, custom agents, MCP servers, and settings, and say where each came from.
- It must be able to look up what happened in an earlier session.
- Secrets must never be included.

**Proof:** Asked how one of its own features works, the agent answers from the running code and gives the correct file and line.

### F4. Self-customization

**Promise:** The person owns Hotfix and can change any part of it.

- Small changes, such as skills, rules, tools, agents, MCP servers, and identity, must take effect without a new version.
- For deeper changes, the agent must be able to copy the harness, Coder, or both into a separate named version and change anything in the copy.
- The running version and the original must never be edited directly.
- The agent must check that a custom version starts and works before calling it ready. If it fails, the agent must say what failed.
- A custom version must not replace the default without the person's clear approval.
- Custom versions must survive Hotfix upgrades. The person must be able to list, compare, and delete them.
- There must always be a simple way back to standard Hotfix, even if a custom version is broken.

**Proof:** Asked for a new tool and a visible interface change, the agent makes a custom version with both. The original is unchanged, and the person can return to it with one command.

### F5. Launching a custom version

**Promise:** One short command opens any combination.

```text
hotfix launch --harness <name> --coder <name>
```

- Either option may be left out. The missing one must use that computer's current default.
- `hotfix launch` alone must open the defaults.
- Launching must not change the defaults.
- After making a custom version, the agent must give the person the exact command in the chat, ready to copy. It should also offer to open the new window.
- The new window must show which harness and which Coder it is running.
- An unknown name must produce an error listing the available names.
- If the two do not work together, Hotfix must say so before starting.

**Proof:** The command from the chat opens the custom version in a new window while the original window keeps working. The next plain `hotfix` starts the usual defaults.

## 10. Workspace safety

### G1. Changing workspace

**Promise:** The person can move to another folder by asking.

- The agent must be able to change the working folder when asked, and `/cd` must do the same.
- The conversation, mode, and model must carry over.
- The new folder's rules must apply, and the old folder's must stop.
- In the home folder or another general location, Hotfix must ask where new files should go.
- A folder that does not exist must be refused with a clear message.

**Proof:** Midway through a chat, the person asks to switch projects. The next change lands in the new folder and follows its rules.

### G2. Isolated parallel edits

**Promise:** Agents working at the same time do not damage each other's work.

- Subagents editing in parallel must be able to work in separate copies of the project.
- Each copy must include the person's uncommitted changes, or the agent must be told they are missing.
- Finished work must be combined without losing any changes. Conflicts must be reported and resolved deliberately, never overwritten.
- The combined result must be checked.
- Temporary copies must be cleaned up, but never while they hold the only copy of unfinished work.
- In a folder without Git, parallel editors must still be kept from changing the same files.

**Proof:** Two subagents change different parts of a project that has uncommitted work. All three sets of changes survive. When both edit the same line, the conflict is reported.

### G3. File restore

**Promise:** Anything Hotfix changes can be put back.

- Hotfix must record files before an agent changes them, including changes made by shell commands and subagents.
- If a repair makes things worse, the agent must be able to undo that repair alone.
- The person must be able to restore files from the interface, and must see which files will change first.
- Undoing a message and restoring files must be clearly labelled as different actions.
- Restoring must not remove the person's own later edits without a warning.
- It must work with and without Git, and must not disturb staged changes or commit history.

**Proof:** An agent edits one file, creates another, and deletes a third. One restore returns all three to their earlier state, in a Git project and in a plain folder.

## 11. Not required

A harness does not fail for lacking these.

- **Code structure tools:** repository map, syntax-aware search, and semantic index.
- **Built-in specialist roles:** Scout, Researcher, Architect, Debugger, and Verifier.
- **Hooks and permission rules:** scripts that run before or after a tool, and allow, ask, or deny rules. This work happens outside the manifest.
- **Team mode and RPC:** not required of the harness itself. Both work today through the installed package, so rule 1 still protects them.

## 12. How a harness is approved

1. **Test the pair.** Run every proof on the harness together with the Coder version it will ship with.
2. **Record the result.** Each capability gets Pass, Fail, or Waived, with evidence. The record is kept with the harness and names the manifest version used.
3. **Test behavior more than once.** Some proofs depend on the model's choices, such as when to delegate or search. Run these five times on each of two models. At least four of five must pass on each.
4. **Score it on SAGE.** If the eval prompt or tools changed, including their order, earlier scores do not carry over. Only frozen folders are scored, so a harness is scored on SAGE right after it is frozen, and a new run is needed before it replaces a scored default.
5. **Block on failure.** A harness with a Fail must not be frozen or become the default.
6. **Only the project owner can waive.** A waiver names the capability, the reason, and when it ends.
7. **Automate what can be automated.** The release check must confirm that a complete record exists and that every automated proof passes.

This manifest can change. Adding or clarifying a requirement creates a new version. Removing or weakening one needs the project owner's approval. A frozen harness is judged by the version in force when it was frozen.

## Appendix: What the earlier versions taught us

"Installed package" is the V7C-based code that ships beside the Neo harnesses. It holds the best earlier version of most capabilities.

| Capability | Best earlier version | Weakness not to repeat |
|---|---|---|
| Delegation, jobs | NEO-03A | Delegation is listed last. A final reply stops subagents that are still running. |
| Skills | NEO-04A loader, installed package | Broken skills are skipped silently. Only 20 are listed. Coder's version wins over the person's own. Online search never existed. |
| MCP | Installed package | Sign-in needs a separate tool. |
| Web search | Installed package | Frozen V7C and V8F report a rejected key as an empty result. |
| Web fetch | Installed package | No way to ask for a fresh copy. |
| Key protection | Installed package | Skipped in one-off and eval runs. Some exports are not checked. Some patterns are broad enough to hide ordinary text. |
| Asking for a key | Installed package | Services that need two keys are saved without a check. |
| Service calls | Installed package | No approval for actions that change data. |
| Question cards | Installed package | The card is not redrawn after a restart. |
| Plan approval | Installed package | None found beyond outdated wording. |
| Next-step buttons | Installed package and current Coder combined | The older tool is more reliable and works in any language, but depends on the model using it. The newer method reads a list from the reply, in English only, and Neo is never told to write one. |
| Replies while working | Installed package | None found in the code. Response time was not measured. |
| Rules files | Installed package | Long files are cut. NEO-04A reads only one file and stops at 6,000 characters. |
| Custom tools | Installed package | Broken tools are skipped silently. The primary agent cannot use custom tools. |
| Custom agents | Installed package | An agent with no tools listed silently becomes read-only. |
| Import | Installed package | Imported skills wait for the next session. |
| Identity and modes | Installed package | NEO-04A has the mode text but not the identity, and that text names tools it lacks. |
| Self-customization | Installed package | A custom Coder cannot be chosen by name. Building a Neo version from source is refused. |
| Launch command | None | `hotfix launch` does not exist. |
| Isolated edits | Installed package | Needs Git, and leaves out uncommitted changes. |
| File restore | Installed package | No button in Coder. Undo rewinds only the conversation. |
