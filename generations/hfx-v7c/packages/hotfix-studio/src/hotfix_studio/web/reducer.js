// reducer.js - turns the raw stream of Pi RPC events into a plain "agent view" object.
//
// This module is PURE: no DOM, no network. It is unit-tested with `node --test`.
//
// THE BIG IDEA
// ------------
// The server sends every agent's events through one SSE stream, and replays a compacted log when
// the browser reconnects. `applyEvent(agent, event)` folds one event into the agent view, so
// "live" and "replayed" histories produce the same result:
//
//     live:     message_start, message_update x N, message_end
//     replayed: message_start,                      message_end     (updates were compacted away)
//
// Both end in the same finished item, because `message_end` carries the authoritative message.
//
// THE AGENT VIEW (all plain data)
//     id, summary          the spawn-time summary from the server
//     status               "idle" | "working" | "exited"
//     items                the transcript, in order. Each item has { key, ver, kind, ... } where
//                          kind is "user" | "assistant" | "bash" | "summary" | "custom" | "notice".
//                          `ver` increases every time the item changes, so the renderer can skip
//                          unchanged items (cheap incremental DOM updates while streaming).
//     tools                { toolCallId: { id, name, args, status, partial, result, isError, ... } }
//                          Tool calls live inside assistant items; results arrive separately and
//                          are attached here, then the owning item's `ver` is bumped.
//     pi                   latest get_state data (model, thinkingLevel, sessionFile, ...)
//     stats                latest get_session_stats data (tokens, cost, contextUsage)
//     queue                { steering: [], followUp: [] } pending queued messages
//     systemPrompt         { text, sections } from the leading system message, if seen
//     pendingUi            { requestId: extension_ui_request } dialogs Pi is blocked on
//     notices              recent notices (also appended into `items` as kind "notice")
//     terminal             { requestId: {command, output, done, exitCode} } direct bash runs
//     decisions, plans, turnResults, failures, meta
//                          hotfix_decision / hotfix_plan / hotfix_turn_result /
//                          turn_failure, plus mode, model, thinking, theme, harness_switch

export function newAgent(summary) {
  return {
    id: summary.id,
    summary: summary,
    status: "idle",
    items: [],
    tools: {},
    itemOfTool: {},
    open: {},
    nextKey: 0,
    pi: null,
    stats: null,
    queue: { steering: [], followUp: [] },
    systemPrompt: null,
    commands: null,
    pendingUi: {},
    uiStatus: {},
    terminal: {},
    decisions: [],
    plans: [],
    turnResults: [],
    failures: [],
    meta: { mode: "", model: "", thinking: "", theme: "", harnessSwitch: null },
    compacting: false,
    retry: null,
    exit: null,
    removed: false,
    lastActivity: "",
    runStartedAt: 0,
    runs: 0,
    lastEventAt: 0,
    liveCost: 0,
    tfc: {
      workGraph: null,
      delegationNodes: {},
      mmuByAgent: {},
      artifacts: [],
      verifierGates: [],
    },
  };
}

// ---------------------------------------------------------------------------------------------
// Small helpers
// ---------------------------------------------------------------------------------------------

/** Join the text blocks of a message's content (string or block list) into one string. */
export function contentText(content) {
  if (typeof content === "string") return content;
  if (!Array.isArray(content)) return "";
  return content
    .filter((block) => block && block.type === "text")
    .map((block) => block.text || "")
    .join("");
}

/** Count image blocks in a content list. */
export function imageCount(content) {
  if (!Array.isArray(content)) return 0;
  return content.filter((block) => block && block.type === "image").length;
}

function addItem(agent, item) {
  item.key = "i" + agent.nextKey;
  item.ver = 1;
  agent.nextKey += 1;
  agent.items.push(item);
  return item;
}

function findItem(agent, key) {
  for (let index = agent.items.length - 1; index >= 0; index--) {
    if (agent.items[index].key === key) return agent.items[index];
  }
  return null;
}

function bump(item) {
  if (item) item.ver += 1;
}

function addNotice(agent, level, text, detail) {
  addItem(agent, { kind: "notice", level: level, text: text, detail: detail || "" });
}

/** Remember which transcript item owns each tool call in an assistant item. */
function indexToolCalls(agent, item) {
  for (const block of item.blocks) {
    if (block && block.type === "toolCall" && block.id) {
      agent.itemOfTool[block.id] = item.key;
      const known = agent.tools[block.id];
      if (known && known.status === "pending" && block.arguments && Object.keys(block.arguments).length) {
        known.args = block.arguments;
      }
      if (!known) {
        agent.tools[block.id] = {
          id: block.id, name: block.name, args: block.arguments || {}, status: "pending",
          partial: null, result: null, isError: false, durationMs: null, startedAt: 0,
        };
      }
    }
  }
}

function assistantFields(item, message) {
  item.blocks = (message.content || []).map((block) => Object.assign({}, block));
  item.usage = message.usage || item.usage || null;
  item.stopReason = message.stopReason || "";
  item.errorMessage = message.errorMessage || "";
  item.model = message.model || item.model || "";
  item.provider = message.provider || item.provider || "";
  item.timestamp = message.timestamp || item.timestamp || 0;
}

function settleTool(agent, toolCallId, patch) {
  const tool = agent.tools[toolCallId];
  if (!tool) return;
  Object.assign(tool, patch);
  bump(findItem(agent, agent.itemOfTool[toolCallId]));
}

// ---------------------------------------------------------------------------------------------
// Messages
// ---------------------------------------------------------------------------------------------

/**
 * Fold one finished message (from message_end or a get_messages history) into the view.
 * `reuseKey` is the item key created at message_start, if any, so the item is replaced in place.
 */
function applyMessage(agent, message, reuseKey) {
  const role = message.role;

  if (role === "system") {
    agent.systemPrompt = {
      text: contentText(message.content),
      sections: message.sections || {},
    };
    return;
  }

  if (role === "toolResult") {
    if (!agent.tools[message.toolCallId]) {
      agent.tools[message.toolCallId] = {
        id: message.toolCallId, name: message.toolName, args: {}, status: "pending", partial: null,
        result: null, isError: false, durationMs: null, startedAt: 0,
      };
    }
    settleTool(agent, message.toolCallId, {
      status: message.isError ? "error" : "done",
      result: message,
      isError: !!message.isError,
      durationMs: message.durationMs !== undefined ? message.durationMs : agent.tools[message.toolCallId].durationMs,
      partial: null,
    });
    return;
  }

  let item = reuseKey ? findItem(agent, reuseKey) : null;

  if (role === "assistant") {
    if (!item) item = addItem(agent, { kind: "assistant", blocks: [] });
    assistantFields(item, message);
    item.streaming = false;
    indexToolCalls(agent, item);
    if (message.usage && message.usage.cost) agent.liveCost += message.usage.cost.total || 0;
    bump(item);
    return;
  }

  if (role === "user") {
    if (!item) item = addItem(agent, { kind: "user" });
    item.text = contentText(message.content);
    item.images = imageCount(message.content);
    item.timestamp = message.timestamp || 0;
    bump(item);
    return;
  }

  if (role === "bashExecution") {
    if (!item) item = addItem(agent, { kind: "bash" });
    Object.assign(item, {
      command: message.command, output: message.output || "", exitCode: message.exitCode,
      cancelled: !!message.cancelled, truncated: !!message.truncated, timestamp: message.timestamp || 0,
    });
    bump(item);
    return;
  }

  if (role === "compactionSummary" || role === "branchSummary") {
    if (!item) item = addItem(agent, { kind: "summary" });
    item.title = role === "compactionSummary" ? "Earlier conversation was compacted" : "Branch summary";
    item.text = message.summary || "";
    item.tokensBefore = message.tokensBefore || 0;
    bump(item);
    return;
  }

  if (role === "custom") {
    if (message.display === false) return;
    if (!item) item = addItem(agent, { kind: "custom" });
    item.customType = message.customType || "custom";
    item.text = contentText(message.content);
    bump(item);
  }
}

/** Replace the whole transcript from a get_messages history. */
function rebuildFromHistory(agent, messages) {
  agent.items = [];
  agent.tools = {};
  agent.itemOfTool = {};
  agent.open = {};
  agent.liveCost = 0;
  for (const message of messages) applyMessage(agent, message, null);
}

// ---------------------------------------------------------------------------------------------
// Streaming deltas
// ---------------------------------------------------------------------------------------------

function streamingItem(agent) {
  const key = agent.open.assistant;
  let item = key ? findItem(agent, key) : null;
  if (!item) {
    item = addItem(agent, { kind: "assistant", blocks: [], streaming: true });
    agent.open.assistant = item.key;
  }
  return item;
}

function applyDelta(agent, event) {
  const delta = event.assistantMessageEvent;
  if (!delta) return;
  const item = streamingItem(agent);
  item.streaming = true;
  if (event.usage) item.usage = event.usage;
  const index = delta.contentIndex === undefined ? item.blocks.length - 1 : delta.contentIndex;

  switch (delta.type) {
    case "text_start":
      item.blocks[index] = { type: "text", text: "" };
      break;
    case "text_delta":
      item.blocks[index] = item.blocks[index] || { type: "text", text: "" };
      item.blocks[index].text += delta.delta || "";
      break;
    case "text_end":
      item.blocks[index] = { type: "text", text: delta.content !== undefined ? delta.content : (item.blocks[index] || {}).text || "" };
      break;
    case "thinking_start":
      item.blocks[index] = { type: "thinking", thinking: "" };
      break;
    case "thinking_delta":
      item.blocks[index] = item.blocks[index] || { type: "thinking", thinking: "" };
      item.blocks[index].thinking += delta.delta || "";
      break;
    case "thinking_end":
      item.blocks[index] = { type: "thinking", thinking: delta.content !== undefined ? delta.content : (item.blocks[index] || {}).thinking || "" };
      break;
    case "toolcall_start":
      item.blocks[index] = { type: "toolCall", id: delta.id, name: delta.toolName, arguments: {}, argsText: "" };
      break;
    case "toolcall_delta":
      item.blocks[index] = item.blocks[index] || { type: "toolCall", id: "", name: "", arguments: {}, argsText: "" };
      item.blocks[index].argsText = (item.blocks[index].argsText || "") + (delta.delta || "");
      break;
    case "toolcall_end":
      if (delta.toolCall) item.blocks[index] = Object.assign({}, delta.toolCall);
      break;
    default:
      break;
  }
  indexToolCalls(agent, item);
  bump(item);
}

// ---------------------------------------------------------------------------------------------
// Responses to commands (get_state, get_messages, ...)
// ---------------------------------------------------------------------------------------------

function applyResponse(agent, event) {
  if (!event.success) {
    if (typeof event.id === "string" && event.id.startsWith("studio-")) {
      addNotice(agent, "warn", "Command " + event.command + " failed: " + (event.error || "unknown error"));
    }
    return;
  }
  const data = event.data || {};
  switch (event.command) {
    case "get_state":
      agent.pi = data;
      agent.queue = agent.queue || { steering: [], followUp: [] };
      break;
    case "get_session_stats":
      agent.stats = data;
      break;
    case "get_messages":
      rebuildFromHistory(agent, data.messages || []);
      break;
    case "get_commands":
      agent.commands = data.commands || [];
      break;
    case "get_work_graph":
      if (data.graph) agent.tfc.workGraph = data.graph;
      break;
    case "bash": {
      const run = agent.terminal[event.id];
      if (run) {
        run.done = true;
        run.exitCode = data.exitCode;
        run.cancelled = !!data.cancelled;
        if (!run.output) run.output = data.output || "";
      }
      break;
    }
    default:
      break;
  }
}

// ---------------------------------------------------------------------------------------------
// The main entry point
// ---------------------------------------------------------------------------------------------

/**
 * Fold one server event into an agent view (mutates and returns it).
 *
 * `event` is a Pi RPC record, or one of Studio's own records whose type starts with "studio_".
 * `now` is injectable so tests are deterministic.
 */
export function applyEvent(agent, event, now = Date.now()) {
  agent.lastEventAt = now;

  switch (event.type) {
    case "studio_agent":
      agent.summary = event.agent;
      break;

    case "studio_exit":
      agent.status = "exited";
      agent.exit = { code: event.code, stderr: event.stderr_tail || [] };
      closeStreaming(agent, true);
      addNotice(agent, event.code === 0 ? "info" : "error", "The agent process exited (code " + event.code + ").", (event.stderr_tail || []).join("\n"));
      break;

    case "studio_raw":
      addNotice(agent, "info", event.line);
      break;

    case "studio_notice":
      addNotice(agent, event.level || "info", event.text);
      break;

    case "studio_ui_answered":
      delete agent.pendingUi[event.id];
      break;

    case "studio_removed":
      agent.removed = true;
      break;

    case "response":
      applyResponse(agent, event);
      break;

    case "agent_start":
      agent.status = "working";
      agent.runStartedAt = now;
      agent.runs += 1;
      agent.lastActivity = "Working";
      break;

    case "agent_settled":
      agent.status = agent.status === "exited" ? "exited" : "idle";
      agent.lastActivity = event.aborted ? "Stopped" : "Idle";
      closeStreaming(agent, !!event.aborted);
      if (event.aborted) addNotice(agent, "info", "Run stopped.");
      break;

    case "turn_start":
      agent.lastActivity = "Thinking";
      break;

    case "message_start": {
      const message = event.message || {};
      if (message.role === "assistant") {
        const item = addItem(agent, { kind: "assistant", blocks: [], streaming: true });
        assistantFields(item, message);
        item.streaming = true;
        agent.open.assistant = item.key;
        break;
      }
      if (message.role === "user" || message.role === "bashExecution") {
        const before = agent.items.length;
        applyMessage(agent, message, null);
        if (agent.items.length > before) agent.open[message.role] = agent.items[agent.items.length - 1].key;
      }
      break;
    }

    case "message_update":
      applyDelta(agent, event);
      break;

    case "message_end": {
      const message = event.message || {};
      const reuse = agent.open[message.role];
      applyMessage(agent, message, reuse);
      delete agent.open[message.role];
      break;
    }

    case "tool_execution_start":
      if (!agent.tools[event.toolCallId]) {
        agent.tools[event.toolCallId] = {
          id: event.toolCallId, name: event.toolName, args: event.args || {}, status: "running",
          partial: null, result: null, isError: false, durationMs: null, startedAt: now,
        };
      }
      settleTool(agent, event.toolCallId, { status: "running", args: event.args || {}, startedAt: now });
      agent.lastActivity = "Running " + event.toolName;
      break;

    case "tool_execution_update":
      settleTool(agent, event.toolCallId, { partial: event.partialResult || null });
      break;

    case "tool_execution_end":
      settleTool(agent, event.toolCallId, {
        status: event.isError ? "error" : "done", result: event.result || null,
        isError: !!event.isError, durationMs: event.durationMs === undefined ? null : event.durationMs, partial: null,
      });
      agent.lastActivity = "Thinking";
      break;

    case "queue_update":
      agent.queue = { steering: event.steering || [], followUp: event.followUp || [] };
      break;

    case "session_info_changed":
      agent.pi = Object.assign({}, agent.pi || {}, { sessionName: event.name });
      break;

    case "thinking_level_changed":
      agent.pi = Object.assign({}, agent.pi || {}, { thinkingLevel: event.level || event.thinking_level });
      agent.meta.thinking = event.level || event.thinking_level || "";
      break;

    case "compaction_start":
      agent.compacting = true;
      agent.lastActivity = "Compacting";
      break;

    case "compaction_end":
      agent.compacting = false;
      if (event.result) {
        addNotice(agent, "info", "Compacted the conversation: " + (event.result.tokensBefore || 0) + " tokens down to about " + (event.result.estimatedTokensAfter || 0) + ".", event.result.summary || "");
      } else if (event.aborted) {
        addNotice(agent, "info", "Compaction was cancelled.");
      } else {
        addNotice(agent, "warn", "Compaction failed: " + (event.errorMessage || "unknown error"));
      }
      break;

    case "auto_retry_start":
      agent.retry = { attempt: event.attempt, max: event.maxAttempts, delayMs: event.delayMs, error: event.errorMessage };
      addNotice(agent, "warn", "Provider error, retrying (" + event.attempt + "/" + event.maxAttempts + "): " + (event.errorMessage || ""));
      break;

    case "auto_retry_end":
      agent.retry = null;
      if (!event.success) addNotice(agent, "error", "Gave up after retries: " + (event.finalError || ""));
      break;

    case "extension_ui_request":
      applyUiRequest(agent, event);
      break;

    case "extension_error":
      addNotice(agent, "warn", "Extension error (" + (event.event || "") + "): " + (event.error || ""));
      break;

    case "bash_execution_update": {
      const run = agent.terminal[event.id] || (agent.terminal[event.id] = { command: "", output: "", done: false, exitCode: null });
      run.output += event.delta || "";
      break;
    }

    case "tfc_work_graph":
    case "hotfix_work_graph":
      if (event.graph) agent.tfc.workGraph = event.graph;
      break;

    case "tfc_delegation_node":
    case "hotfix_delegation_node": {
      const rid = event.run_id || "";
      if (rid) {
        agent.tfc.delegationNodes[rid] = Object.assign({}, agent.tfc.delegationNodes[rid] || {}, event);
        agent.lastActivity = (event.phase === "started" ? "Delegating " : "Finished ") + (event.role || "specialist");
      }
      break;
    }

    case "tfc_mmu_telemetry":
    case "hotfix_mmu_telemetry": {
      const aid = event.agent_id || "strategist_hop0";
      agent.tfc.mmuByAgent[aid] = Object.assign({}, event);
      break;
    }

    case "tfc_artifact":
    case "hotfix_artifact":
      if (event.artifact_id && !agent.tfc.artifacts.some((item) => item.artifact_id === event.artifact_id)) {
        agent.tfc.artifacts.push(Object.assign({}, event));
      }
      break;

    case "tfc_verifier_gate":
    case "hotfix_verifier_gate":
      agent.tfc.verifierGates.push(Object.assign({}, event));
      break;

    case "hotfix_decision":
      agent.decisions.push(Object.assign({}, event));
      addItem(agent, {
        kind: "custom",
        customType: "decision",
        text: event.summary || event.reason || event.decision || "",
      });
      break;

    case "hotfix_plan":
    case "tfc_plan":
      agent.plans.push(Object.assign({}, event));
      addItem(agent, {
        kind: "custom",
        customType: "plan",
        text: event.markdown || event.title || "",
      });
      break;

    case "hotfix_turn_result":
      agent.turnResults.push(Object.assign({}, event));
      break;

    case "hotfix_user_message":
      addItem(agent, { kind: "user", text: event.text || event.message || "", images: 0, timestamp: now });
      break;

    case "mode_changed":
      agent.meta.mode = event.mode || "";
      break;

    case "model_changed":
      agent.meta.model = event.model || event.model_id || "";
      break;

    case "theme_changed":
      agent.meta.theme = event.theme || event.theme_id || "";
      break;

    case "harness_switch":
      agent.meta.harnessSwitch = {
        target: event.target || "",
        sessionId: event.sessionId || "",
      };
      addNotice(agent, "info", "Switched Hotfix runtime" + (event.target ? " to " + event.target : "") + ".");
      break;

    case "turn_failure":
      agent.failures.push(Object.assign({}, event.failure || event));
      break;

    default:
      break;
  }
  return agent;
}

function applyUiRequest(agent, event) {
  const method = event.method;
  if (["select", "confirm", "input", "editor"].includes(method)) {
    agent.pendingUi[event.id] = event;
  } else if (method === "notify") {
    addNotice(agent, event.notifyType === "error" ? "error" : event.notifyType === "warning" ? "warn" : "info", event.message || "");
  } else if (method === "setStatus") {
    if (event.statusText) agent.uiStatus[event.statusKey] = event.statusText;
    else delete agent.uiStatus[event.statusKey];
  }
}

/** When a run ends, no assistant item or tool may still look "live". */
function closeStreaming(agent, aborted) {
  for (const item of agent.items) {
    if (item.kind === "assistant" && item.streaming) {
      item.streaming = false;
      bump(item);
    }
  }
  agent.open = {};
  for (const id of Object.keys(agent.tools)) {
    const tool = agent.tools[id];
    if (tool.status === "running" || tool.status === "pending") {
      settleTool(agent, id, { status: aborted ? "aborted" : tool.status === "running" ? "done" : "pending" });
    }
  }
}

/** The text of a tool's output (final result if present, otherwise the latest partial). */
export function toolOutputText(tool) {
  const source = tool.result || tool.partial;
  if (!source) return "";
  return contentText(source.content);
}

/**
 * Files the agent has read, written or edited, newest first: [{path, read, write, edit}].
 * Derived from tool calls whose arguments carry a `path` (Pi's read/write/edit tools).
 */
export function touchedFiles(agent) {
  const byPath = {};
  const order = [];
  for (const id of Object.keys(agent.tools)) {
    const tool = agent.tools[id];
    const path = tool.args && (tool.args.path || tool.args.file_path);
    const kind = tool.name === "read_slice" ? "read" : tool.name;
    if (!path || !["read", "write", "edit"].includes(kind)) continue;
    if (!byPath[path]) {
      byPath[path] = { path: path, read: 0, write: 0, edit: 0 };
      order.push(path);
    }
    byPath[path][kind] += 1;
  }
  return order.reverse().map((path) => byPath[path]);
}

/** The most recent assistant text in the transcript (used for "copy last answer"). */
export function lastAssistantText(agent) {
  for (let index = agent.items.length - 1; index >= 0; index--) {
    const item = agent.items[index];
    if (item.kind === "assistant") {
      const text = contentText(item.blocks);
      if (text) return text;
    }
  }
  return "";
}

/** Context window usage as {percent, tokens, window} or null when unknown. */
export function contextUsage(agent) {
  const usage = agent.stats && agent.stats.contextUsage;
  if (!usage) return null;
  return { percent: usage.percent, tokens: usage.tokens, window: usage.contextWindow };
}

/** Total cost: prefer Pi's own session figure, fall back to the sum seen in this browser. */
export function totalCost(agent) {
  if (agent.stats && typeof agent.stats.cost === "number") return agent.stats.cost;
  return agent.liveCost;
}
