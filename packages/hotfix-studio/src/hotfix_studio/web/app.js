import { newAgent, applyEvent, lastAssistantText } from "./reducer.js";
import { createEditorHost, loadCodeMirror } from "./editor.js";
import {
  escapeHtml,
  firstLines,
  parseYouSaid,
  presentAsProse,
  renderMarkdown,
  traceGroupSummary,
} from "./surface.js";

const state = {
  token: "",
  workspace: "",
  mode: "",
  modes: [],
  harness: "hotfix",
  model: "",
  endpoint: "openrouter",
  thinking: "medium",
  agent: newAgent({ id: "primary" }),
  budgetUsd: 0,
  messages: [],
  question: null,
  failure: null,
  running: false,
  runStartedAt: 0,
  lastUserText: "",
  pins: [],
  checkpoints: [],
  lastCheckpoint: "",
  causal: false,
  inline: null,
  catalog: null,
  themes: [],
  quickMode: "file",
};

const editor = createEditorHost(document.getElementById("editor-host"), {
  onTabs: renderEditorTabs,
});

async function api(path, options) {
  const headers = Object.assign(
    { "Content-Type": "application/json", "X-Hotfix-Token": state.token },
    (options && options.headers) || {},
  );
  const res = await fetch(path, Object.assign({}, options || {}, { headers: headers }));
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || res.statusText);
  return data;
}

function copyText(text) {
  const value = String(text || "");
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(value);
  }
}

function renderEditorTabs(tabs, active) {
  const host = document.getElementById("editor-tabs");
  host.innerHTML = "";
  for (const tab of tabs || []) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = (tab.dirty ? "* " : "") + tab.path.split("/").pop();
    button.title = tab.path;
    if (tab.path === active) button.classList.add("active");
    button.addEventListener("click", function () {
      editor.active = tab.path;
      editor.mount();
      renderEditorTabs(editor.tabs, editor.active);
    });
    host.appendChild(button);
  }
}

function renderTree(entries, depth) {
  const ul = document.createElement("ul");
  for (const entry of entries || []) {
    const li = document.createElement("li");
    li.style.paddingLeft = (depth || 0) * 10 + "px";
    li.textContent = entry.type === "dir" ? entry.name + "/" : entry.name;
    if (entry.type === "file") {
      li.addEventListener("click", function () {
        openFile(entry.path);
      });
    }
    ul.appendChild(li);
    if (entry.children && entry.children.length) {
      ul.appendChild(renderTree(entry.children, (depth || 0) + 1));
    }
  }
  return ul;
}

async function openFile(path) {
  const data = await api("/api/files/read?path=" + encodeURIComponent(path));
  editor.open(path, data.content || "");
  await refreshDiff(path);
}

async function refreshDiff(path) {
  const host = document.getElementById("diff-host");
  if (state.causal) {
    const data = await api("/api/git/causal_diff");
    host.innerHTML = "";
    for (const file of data.files || []) {
      host.appendChild(renderDiffCard(file));
    }
    return;
  }
  if (!path) {
    host.textContent = "";
    return;
  }
  const diff = await api("/api/git/diff?path=" + encodeURIComponent(path));
  host.innerHTML = "";
  host.appendChild(renderDiffCard({ path: path, diff: diff.diff || "", task_id: "", rationale: "", verifier: null }));
}

function parseUnifiedHunks(diffText) {
  const hunks = [];
  let current = null;
  for (const line of String(diffText || "").split("\n")) {
    const header = line.match(/^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/);
    if (header) {
      if (current) hunks.push(current);
      current = {
        oldStart: Number(header[1]),
        oldCount: header[2] === undefined ? 1 : Number(header[2]),
        newStart: Number(header[3]),
        newCount: header[4] === undefined ? 1 : Number(header[4]),
        lines: [],
      };
      continue;
    }
    if (!current) continue;
    if (line.startsWith("+") || line.startsWith("-") || line.startsWith(" ")) {
      current.lines.push(line);
    }
  }
  if (current) hunks.push(current);
  return hunks;
}

function hunkSide(hunk, marker) {
  const kept = [];
  for (const line of hunk.lines) {
    const prefix = line.charAt(0);
    if (prefix === marker || prefix === " ") kept.push(line.slice(1));
  }
  return kept.join("\n");
}

function hunkNewRange(hunk) {
  if (!hunk.newCount) {
    return { start: Math.max(1, hunk.newStart), end: hunk.newStart - 1 };
  }
  return { start: hunk.newStart, end: hunk.newStart + hunk.newCount - 1 };
}

async function restoreHunk(path, hunk) {
  const range = hunkNewRange(hunk);
  await api("/api/git/apply_hunk", {
    method: "POST",
    body: JSON.stringify({
      path: path,
      start_line: range.start,
      end_line: range.end,
      replacement: hunkSide(hunk, "-"),
    }),
  });
  const tab = editor.current();
  if (tab && tab.path === path) {
    const data = await api("/api/files/read?path=" + encodeURIComponent(path));
    editor.open(path, data.content || "");
  }
  await refreshDiff(state.causal ? "" : path);
}

function renderDiffCard(file) {
  const card = document.createElement("article");
  card.className = "diff-card";
  const head = document.createElement("header");
  const title = document.createElement("strong");
  title.textContent = file.path;
  head.appendChild(title);
  if (file.task_id) {
    const task = document.createElement("span");
    task.className = "pill";
    task.textContent = file.task_id;
    head.appendChild(task);
  }
  if (file.verifier) {
    const badge = document.createElement("span");
    badge.className = "pill";
    const passed = file.verifier.passed === true || file.verifier.ok === true || file.verifier.status === "pass";
    badge.textContent = passed ? "Verifier pass" : "Verifier " + (file.verifier.status || "checked");
    head.appendChild(badge);
  }
  card.appendChild(head);
  if (file.rationale) {
    const why = document.createElement("p");
    why.className = "hint";
    why.textContent = file.rationale;
    card.appendChild(why);
  }
  const hunks = parseUnifiedHunks(file.diff);
  if (!hunks.length) {
    const pre = document.createElement("pre");
    pre.textContent = file.diff || "(no diff)";
    card.appendChild(pre);
    return card;
  }
  hunks.forEach(function (hunk, index) {
    const block = document.createElement("section");
    block.className = "hunk";
    const actions = document.createElement("div");
    actions.className = "editor-actions";
    const label = document.createElement("span");
    label.className = "hint";
    label.textContent = "Hunk " + (index + 1);
    actions.appendChild(label);
    const accept = document.createElement("button");
    accept.type = "button";
    accept.textContent = "Accept";
    accept.addEventListener("click", function () {
      block.classList.add("kept");
      accept.disabled = true;
    });
    const reject = document.createElement("button");
    reject.type = "button";
    reject.textContent = "Reject";
    reject.addEventListener("click", function () { restoreHunk(file.path, hunk); });
    const revert = document.createElement("button");
    revert.type = "button";
    revert.textContent = "Revert";
    revert.addEventListener("click", function () { restoreHunk(file.path, hunk); });
    actions.appendChild(accept);
    actions.appendChild(reject);
    actions.appendChild(revert);
    block.appendChild(actions);
    const columns = document.createElement("div");
    columns.className = "hunk-columns";
    const before = document.createElement("pre");
    before.textContent = hunkSide(hunk, "-") || "(empty)";
    const after = document.createElement("pre");
    after.textContent = hunkSide(hunk, "+") || "(empty)";
    columns.appendChild(before);
    columns.appendChild(after);
    block.appendChild(columns);
    card.appendChild(block);
  });
  return card;
}

function renderCheckpoints(rows) {
  const host = document.getElementById("checkpoint-list");
  host.innerHTML = "";
  const list = rows || [];
  list.forEach(function (row, index) {
    const button = document.createElement("button");
    button.type = "button";
    const label = row.label || "checkpoint";
    button.textContent = (index + 1) + " " + label;
    button.title = row.id;
    button.addEventListener("click", async function () {
      await api("/api/checkpoints/restore", {
        method: "POST",
        body: JSON.stringify({ checkpoint_id: row.id }),
      });
      const tree = await api("/api/workspace/tree");
      paintTree(tree.tree);
    });
    host.appendChild(button);
  });
}

function paintTree(tree) {
  const treeHost = document.getElementById("file-tree");
  treeHost.innerHTML = "";
  treeHost.appendChild(renderTree((tree && tree.entries) || []));
}

function chatMarkdown() {
  const lines = [];
  for (const message of state.messages) {
    const who = message.role === "user" ? "You" : "Hotfix";
    lines.push("## " + who);
    lines.push(message.text || "");
  }
  return lines.join("\n\n");
}

function stepRows(steps) {
  return (steps || []).map(function (step) {
    return {
      kind: "tool",
      error: step.is_error ? (step.result || step.tool || "error").split("\n")[0] : "",
    };
  });
}

function renderChat() {
  const log = document.getElementById("chat-log");
  log.innerHTML = "";
  const said = document.getElementById("you-said");
  said.innerHTML = "";
  for (const chip of parseYouSaid(state.lastUserText)) {
    const span = document.createElement("span");
    span.className = "chip";
    span.textContent = chip;
    said.appendChild(span);
  }
  for (const message of state.messages) {
    const block = document.createElement("article");
    block.className = "turn " + (message.role || "assistant");
    if (message.role === "user") {
      block.innerHTML = "<header>You <button type='button' class='copy-btn' data-copy='" + encodeURIComponent(message.text || "") + "'>Copy</button></header><div>" + escapeHtml(message.text || "") + "</div>";
    } else {
      if (message.thought) {
        const thought = document.createElement("details");
        const summary = document.createElement("summary");
        summary.textContent = "Thought";
        thought.appendChild(summary);
        const body = document.createElement("pre");
        body.textContent = message.thought;
        thought.appendChild(body);
        block.appendChild(thought);
      }
      const steps = message.steps || [];
      if (steps.length) {
        const group = document.createElement("details");
        if (steps.length < 3) group.open = true;
        const summary = document.createElement("summary");
        summary.textContent = traceGroupSummary(stepRows(steps));
        group.appendChild(summary);
        for (const step of steps) {
          const row = document.createElement("div");
          row.className = "trace-row" + (step.is_error ? " error" : "");
          row.textContent = (step.tool || "tool") + " " + (step.action || "");
          group.appendChild(row);
          const artifact = artifactCard(step, state.lastUserText);
          if (artifact) group.appendChild(artifact);
        }
        block.appendChild(group);
      }
      const prose = document.createElement("div");
      prose.className = "prose";
      prose.innerHTML = renderMarkdown(message.text || "");
      block.appendChild(prose);
      const errors = (steps || []).filter(function (step) { return step.is_error; });
      if (errors.length) {
        const err = document.createElement("p");
        err.className = "tool-error";
        const last = errors[errors.length - 1];
        err.textContent = (last.tool || "tool") + ": " + String(last.result || "failed").split("\n")[0];
        block.appendChild(err);
      }
      const footer = document.createElement("footer");
      footer.className = "turn-footer";
      const bits = [];
      if (message.elapsed) bits.push(message.elapsed);
      bits.push("$" + Number(state.budgetUsd).toFixed(4));
      if (message.changed_files && message.changed_files.length) bits.push(message.changed_files.join(", "));
      if (message.finishedAt) bits.push(message.finishedAt);
      footer.textContent = bits.join(" · ");
      const copy = document.createElement("button");
      copy.type = "button";
      copy.className = "copy-btn";
      copy.textContent = "Copy";
      copy.dataset.copy = encodeURIComponent(message.text || "");
      footer.appendChild(copy);
      block.appendChild(footer);
    }
    log.appendChild(block);
  }
  log.scrollTop = log.scrollHeight;
  renderPresence();
  renderQuestion();
  renderRecovery();
  renderPins();
}

function artifactCard(step, said) {
  const tool = step.tool || "";
  const args = step.args || {};
  if ((tool === "write" || tool === "edit") && (args.path || args.file_path)) {
    const path = args.path || args.file_path;
    const body = args.content || args.new_string || step.result || "";
    const card = document.createElement("button");
    card.type = "button";
    card.className = "artifact";
    const prose = presentAsProse(path, said);
    card.textContent = (prose ? path + "\n" : path + "\n") + firstLines(body, prose ? 12 : 8);
    card.addEventListener("click", function () { openFile(path); });
    return card;
  }
  if ((tool === "bash_scoped" || tool === "run_checks") && step.ok && step.result) {
    const card = document.createElement("pre");
    card.className = "artifact";
    card.textContent = (args.command || tool) + "\n" + firstLines(step.result, 20);
    return card;
  }
  return null;
}

function renderPresence() {
  const line = document.getElementById("presence");
  if (!state.running) {
    line.textContent = "";
    return;
  }
  const seconds = Math.max(0, Math.round((Date.now() - state.runStartedAt) / 1000));
  const live = state.messages[state.messages.length - 1];
  const steps = (live && live.steps) || [];
  const current = steps[steps.length - 1];
  if (current && current.status === "running") {
    line.textContent = "Working " + seconds + "s. " + current.tool + ".";
    return;
  }
  if (seconds >= 15 && !steps.length && !(live && live.text)) {
    line.textContent = "Working " + seconds + "s. No tool yet.";
    return;
  }
  line.textContent = "Working " + seconds + "s.";
}

function renderQuestion() {
  const host = document.getElementById("question-card");
  const question = state.question;
  if (!question) {
    host.hidden = true;
    host.innerHTML = "";
    return;
  }
  host.hidden = false;
  host.innerHTML = "";
  const title = document.createElement("p");
  title.textContent = question.title || "Question";
  host.appendChild(title);
  (question.options || []).forEach(function (option, index) {
    const button = document.createElement("button");
    button.type = "button";
    const label = typeof option === "string" ? option : (option.label || option.text || String(option));
    button.textContent = (index + 1) + ". " + label;
    button.addEventListener("click", function () { answerQuestion(label); });
    host.appendChild(button);
  });
  const input = document.createElement("input");
  input.placeholder = "Or type your own answer";
  host.appendChild(input);
  const send = document.createElement("button");
  send.type = "button";
  send.textContent = "Answer";
  send.addEventListener("click", function () { answerQuestion(input.value); });
  host.appendChild(send);
  const decline = document.createElement("button");
  decline.type = "button";
  decline.textContent = "Not now";
  decline.addEventListener("click", function () {
    answerQuestion("Not now. Keep going with what I asked.");
  });
  host.appendChild(decline);
}

async function answerQuestion(value) {
  if (!state.question) return;
  const id = state.question.id;
  state.question = null;
  renderQuestion();
  await api("/api/session/answer", {
    method: "POST",
    body: JSON.stringify({ id: id, value: value }),
  });
}

function renderRecovery() {
  const host = document.getElementById("recovery-card");
  const failure = state.failure;
  if (!failure) {
    host.hidden = true;
    host.innerHTML = "";
    return;
  }
  host.hidden = false;
  host.innerHTML = "";
  const title = document.createElement("strong");
  title.textContent = failure.title || "Something went wrong";
  host.appendChild(title);
  const summary = document.createElement("p");
  summary.textContent = failure.summary || "";
  host.appendChild(summary);
  for (const action of failure.actions || []) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = action.label || action.id;
    button.addEventListener("click", function () { runRecovery(action.id); });
    host.appendChild(button);
  }
}

function runRecovery(actionId) {
  if (actionId === "setup" || actionId === "local") openConnect();
  if (actionId === "model") openSettings("model");
  if (actionId === "retry" && state.lastUserText) sendText(state.lastUserText);
}

function renderPins() {
  const host = document.getElementById("pin-row");
  host.innerHTML = "";
  for (const pin of state.pins) {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "chip";
    chip.textContent = pin;
    chip.addEventListener("click", function () {
      state.pins = state.pins.filter(function (item) { return item !== pin; });
      renderPins();
    });
    host.appendChild(chip);
  }
}

function ensureAssistant() {
  const last = state.messages[state.messages.length - 1];
  if (last && last.role === "assistant" && last.streaming) return last;
  const created = { role: "assistant", text: "", thought: "", steps: [], streaming: true, changed_files: [] };
  state.messages.push(created);
  return created;
}

function onSessionEvent(type, data) {
  if (type === "session_user") {
    state.lastUserText = data.text || "";
    state.messages.push({ role: "user", text: data.text || "" });
    state.running = true;
    state.runStartedAt = Date.now();
    state.failure = null;
    ensureAssistant();
  } else if (type === "session_text") {
    const live = ensureAssistant();
    live.text += data.delta || "";
  } else if (type === "session_thought") {
    const live = ensureAssistant();
    live.thought = (live.thought || "") + (data.delta || "");
  } else if (type === "session_step") {
    const live = ensureAssistant();
    live.steps.push({
      id: data.id,
      tool: data.tool,
      action: data.action || "",
      args: data.args || {},
      status: "running",
      is_error: false,
      result: "",
      ok: false,
    });
  } else if (type === "session_step_end") {
    const live = ensureAssistant();
    for (const step of live.steps) {
      if (step.id === data.id) {
        step.status = "done";
        step.ok = !!data.ok;
        step.is_error = !!data.is_error || data.ok === false;
        step.result = data.result || "";
        if (data.tool) step.tool = data.tool;
      }
    }
  } else if (type === "session_settled") {
    const live = ensureAssistant();
    live.streaming = false;
    live.text = data.reply || live.text;
    live.changed_files = data.changed_files || [];
    live.finishedAt = new Date().toLocaleTimeString();
    if (state.runStartedAt) {
      live.elapsed = Math.max(0, Math.round((Date.now() - state.runStartedAt) / 1000)) + "s";
    }
    state.running = false;
    state.failure = data.failure || null;
    if (data.aborted) live.text = live.text || "Stopped.";
  } else if (type === "session_history") {
    state.messages = [];
    for (const message of data.messages || []) {
      state.messages.push({
        role: message.role || "assistant",
        text: message.text || "",
        thought: "",
        steps: [],
        streaming: false,
        changed_files: [],
      });
      if (message.role === "user") state.lastUserText = message.text || "";
    }
  } else if (type === "session_question") {
    state.question = data;
  } else if (type === "session_harness" && data.event) {
    state.agent = applyEvent(state.agent, data.event);
    document.getElementById("dock-graph").textContent = JSON.stringify(state.agent.tfc, null, 2);
    if (data.event.type === "turn_failure") state.failure = data.event.failure || data.event;
  } else if (type === "session_started") {
    state.mode = data.mode || state.mode;
    if (Array.isArray(data.modes)) {
      renderModeRow(data.modes, state.mode);
    }
  } else if (type === "session_mode") {
    state.mode = data.mode || state.mode;
    renderModeRow(state.modes, state.mode);
  }
  renderChat();
}

function applySseFrame(frame) {
  if (!frame || frame.charAt(0) === ":") return;
  const dataLines = [];
  for (const line of frame.split("\n")) {
    if (line.indexOf("data:") === 0) dataLines.push(line.slice(5).trim());
  }
  if (!dataLines.length) return;
  const envelope = JSON.parse(dataLines.join("\n"));
  const type = envelope.type || "";
  const data = envelope.data || {};
  if (type.indexOf("session_") === 0) onSessionEvent(type, data);
  if (type === "llm_telemetry") {
    const totals = data.totals || {};
    state.budgetUsd = totals.cost_usd || totals.wire_cost_usd || 0;
    document.getElementById("budget-meter").textContent = "$" + Number(state.budgetUsd).toFixed(4);
    document.getElementById("dock-mmu").textContent = JSON.stringify(data, null, 2);
  }
  if (type === "terminal_output") {
    const term = document.getElementById("terminal-log");
    term.textContent += (data.text || "") + "\n";
    term.scrollTop = term.scrollHeight;
  }
}

async function connectSSE() {
  // The server names every SSE frame (`event: session_text`, and so on).
  // EventSource.onmessage only hears the unnamed "message" event, so the
  // page reads the stream itself and dispatches whatever type arrived.
  try {
    const res = await fetch("/api/events");
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    while (true) {
      const chunk = await reader.read();
      if (chunk.done) break;
      buffer += decoder.decode(chunk.value, { stream: true });
      let splitAt = buffer.indexOf("\n\n");
      while (splitAt >= 0) {
        const frame = buffer.slice(0, splitAt);
        buffer = buffer.slice(splitAt + 2);
        try {
          applySseFrame(frame);
        } catch (_err) {
          // A bad frame must not close the stream.
        }
        splitAt = buffer.indexOf("\n\n");
      }
    }
  } catch (_err) {
    // The page still works from REST if the stream drops.
  }
}

async function sendText(text) {
  const clean = String(text || "").trim();
  if (!clean) return;
  const res = await api("/api/session/send", {
    method: "POST",
    body: JSON.stringify({
      harness_id: state.harness,
      model_id: state.model,
      endpoint_id: state.endpoint,
      mode: state.mode,
      text: clean,
      pinned_files: state.pins,
    }),
  });
  if (res.queued) {
    state.messages.push({ role: "user", text: "(queued) " + clean });
    renderChat();
  }
  state.pins = [];
  renderPins();
  if (res.checkpoint_id) {
    state.lastCheckpoint = res.checkpoint_id;
    const listed = await api("/api/checkpoints/list");
    state.checkpoints = listed.checkpoints || [];
    renderCheckpoints(state.checkpoints);
  }
}

function openConnect() {
  document.getElementById("connect-drawer").hidden = false;
}

function openSettings(tab) {
  document.getElementById("settings-drawer").hidden = false;
  showSettings(tab || "environment");
}

async function showSettings(tab) {
  document.querySelectorAll("[data-settings-tab]").forEach(function (button) {
    button.classList.toggle("active", button.dataset.settingsTab === tab);
  });
  const body = document.getElementById("settings-body");
  body.innerHTML = "";
  if (tab === "environment") {
    const diag = await api("/api/diagnostics");
    const pre = document.createElement("pre");
    pre.textContent = JSON.stringify(diag.diagnostics, null, 2);
    body.appendChild(pre);
    const copy = document.createElement("button");
    copy.type = "button";
    copy.textContent = "Copy diagnostics";
    copy.addEventListener("click", function () { copyText(pre.textContent); });
    body.appendChild(copy);
  } else if (tab === "model") {
    body.appendChild(modelForm());
  } else if (tab === "secrets") {
    const secrets = await api("/api/secrets");
    const list = document.createElement("ul");
    for (const row of secrets.secrets || []) {
      const item = document.createElement("li");
      item.textContent = row.name + " (" + (row.source || "stored") + ")";
      const remove = document.createElement("button");
      remove.type = "button";
      remove.textContent = "Delete";
      remove.addEventListener("click", async function () {
        await api("/api/secrets/delete", { method: "POST", body: JSON.stringify({ name: row.name }) });
        showSettings("secrets");
      });
      item.appendChild(remove);
      list.appendChild(item);
    }
    body.appendChild(list);
    const name = document.createElement("input");
    name.placeholder = "SECRET_NAME";
    const value = document.createElement("input");
    value.type = "password";
    value.placeholder = "value (write-only)";
    const save = document.createElement("button");
    save.type = "button";
    save.textContent = "Save secret";
    save.addEventListener("click", async function () {
      await api("/api/secrets/set", { method: "POST", body: JSON.stringify({ name: name.value, value: value.value }) });
      value.value = "";
      showSettings("secrets");
    });
    body.appendChild(name);
    body.appendChild(value);
    body.appendChild(save);
  } else if (tab === "preferences") {
    const thinking = document.createElement("select");
    for (const level of ["off", "low", "medium", "high"]) {
      const opt = document.createElement("option");
      opt.value = level;
      opt.textContent = level;
      if (level === state.thinking) opt.selected = true;
      thinking.appendChild(opt);
    }
    thinking.addEventListener("change", async function () {
      state.thinking = thinking.value;
      await api("/api/settings/config", { method: "POST", body: JSON.stringify({ thinking_level: state.thinking }) });
    });
    body.appendChild(thinking);
    const themes = state.themes.length ? state.themes : (await api("/api/themes")).themes;
    state.themes = themes || [];
    for (const theme of state.themes) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = theme.label;
      button.addEventListener("click", function () { applyTheme(theme); });
      body.appendChild(button);
    }
  }
}

function modelForm() {
  const wrap = document.createElement("div");
  const model = document.createElement("select");
  for (const row of (state.catalog && state.catalog.models) || []) {
    const opt = document.createElement("option");
    opt.value = row.id;
    opt.textContent = row.provider + "/" + row.id;
    if (row.id === state.model) opt.selected = true;
    model.appendChild(opt);
  }
  const endpoint = document.createElement("select");
  for (const row of (state.catalog && state.catalog.endpoints) || []) {
    const opt = document.createElement("option");
    opt.value = row.id;
    opt.textContent = row.name || row.id;
    if (row.id === state.endpoint) opt.selected = true;
    endpoint.appendChild(opt);
  }
  const save = document.createElement("button");
  save.type = "button";
  save.textContent = "Use this model";
  save.addEventListener("click", async function () {
    state.model = model.value;
    state.endpoint = endpoint.value;
    await api("/api/settings/config", {
      method: "POST",
      body: JSON.stringify({ default_model: state.model, default_provider: state.endpoint }),
    });
  });
  wrap.appendChild(endpoint);
  wrap.appendChild(model);
  wrap.appendChild(save);
  return wrap;
}

function applyTheme(theme) {
  const colors = theme.colors || {};
  const root = document.documentElement;
  root.style.setProperty("--canvas", colors.canvas || "");
  root.style.setProperty("--chrome", colors.chrome || "");
  root.style.setProperty("--card", colors.card || "");
  root.style.setProperty("--edge", colors.card_edge || "");
  root.style.setProperty("--hairline", colors.hairline || "");
  root.style.setProperty("--text", colors.agent_text || "");
  root.style.setProperty("--muted", colors.muted || "");
  root.style.setProperty("--accent", colors.accent || "");
  root.style.setProperty("--ok", colors.ok || "");
  root.style.setProperty("--warn", colors.warn || "");
  root.style.setProperty("--bad", colors.err || "");
  root.dataset.theme = theme.dark ? "dark" : "light";
}

async function loadSessions() {
  const data = await api("/api/session/list");
  const select = document.getElementById("session-select");
  select.innerHTML = "";
  const fresh = document.createElement("option");
  fresh.value = "";
  fresh.textContent = "New session";
  select.appendChild(fresh);
  for (const row of data.sessions || []) {
    const opt = document.createElement("option");
    opt.value = row.id || row.session_id || "";
    opt.textContent = row.title || row.name || opt.value || "session";
    select.appendChild(opt);
  }
}

function seedMessages(snapshot) {
  state.messages = [];
  for (const message of (snapshot && snapshot.messages) || []) {
    state.messages.push({
      role: message.role || "assistant",
      text: message.text || "",
      thought: message.thought || "",
      steps: message.steps || [],
      changed_files: message.changed_files || [],
      streaming: false,
    });
    if (message.role === "user") state.lastUserText = message.text || state.lastUserText;
    if (message.failure) state.failure = message.failure;
  }
  state.question = snapshot && snapshot.question;
  state.running = !!(snapshot && snapshot.running);
  renderChat();
}

async function openQuick(mode) {
  state.quickMode = mode;
  const drawer = document.getElementById("quick-open");
  drawer.hidden = false;
  document.getElementById("quick-title").textContent = mode === "symbol" ? "Go to symbol" : "Open file";
  document.getElementById("quick-input").value = "";
  document.getElementById("quick-input").focus();
  await fillQuick("");
}

async function fillQuick(query) {
  const host = document.getElementById("quick-hits");
  host.innerHTML = "";
  let rows = [];
  if (state.quickMode === "symbol") {
    const data = await api("/api/workspace/symbols?q=" + encodeURIComponent(query));
    rows = (data.symbols || []).map(function (symbol) {
      return { label: symbol.name + "  " + symbol.path + ":" + symbol.line, path: symbol.path, line: symbol.line };
    });
  } else {
    const data = await api("/api/workspace/tree");
    rows = flattenFiles(data.tree && data.tree.entries).filter(function (path) {
      return !query || path.toLowerCase().includes(query.toLowerCase());
    }).slice(0, 40).map(function (path) {
      return { label: path, path: path, line: 1 };
    });
  }
  for (const row of rows) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = row.label;
    button.addEventListener("click", async function () {
      document.getElementById("quick-open").hidden = true;
      await openFile(row.path);
    });
    host.appendChild(button);
  }
}

function flattenFiles(entries, prefix) {
  const paths = [];
  for (const entry of entries || []) {
    const rel = entry.path || ((prefix ? prefix + "/" : "") + entry.name);
    if (entry.type === "file") paths.push(rel);
    if (entry.children) paths.push.apply(paths, flattenFiles(entry.children, rel));
  }
  return paths;
}

async function runInline() {
  const tab = editor.current();
  if (!tab) return;
  const selection = editor.selection();
  const instruction = document.getElementById("inline-input").value.trim();
  const proposal = await api("/api/editor/inline_transform", {
    method: "POST",
    body: JSON.stringify({
      path: tab.path,
      instruction: instruction,
      start_line: selection.start,
      end_line: selection.end,
      endpoint_id: state.endpoint,
      model_id: state.model,
    }),
  });
  state.inline = proposal;
  document.getElementById("btn-inline-accept").hidden = false;
  document.getElementById("diff-host").hidden = false;
  document.getElementById("diff-host").textContent = proposal.diff || "";
}

async function bootstrap() {
  const qs = new URLSearchParams(location.search);
  const boot = await api("/api/bootstrap");
  state.token = qs.get("csrf") || boot.csrf_token;
  state.workspace = boot.workspace_dir;
  state.catalog = boot.catalog;
  state.model = (boot.catalog.defaults && boot.catalog.defaults.model_id) || "";
  state.endpoint = (boot.catalog.defaults && boot.catalog.defaults.endpoint_id) || "openrouter";
  state.harness = (boot.catalog.defaults && boot.catalog.defaults.harness_id) || "hotfix";
  document.getElementById("workspace-label").textContent = state.workspace;
  document.getElementById("git-branch").textContent = (boot.git && boot.git.branch) || "no-git";
  paintTree(boot.tree);
  seedMessages(boot.session);
  const bootModes = (boot.session && boot.session.info && boot.session.info.modes) || boot.modes || [];
  const bootMode = (boot.session && boot.session.info && boot.session.info.mode) || (boot.session && boot.session.config && boot.session.config.mode) || (bootModes[0] && bootModes[0].id) || "";
  state.mode = bootMode;
  renderModeRow(bootModes, state.mode);
  const listed = await api("/api/checkpoints/list");
  state.checkpoints = listed.checkpoints || [];
  renderCheckpoints(state.checkpoints);
  const themes = await api("/api/themes");
  state.themes = themes.themes || [];
  await loadSessions();
  const cr = await api("/api/control-room");
  document.getElementById("dock-control").textContent = JSON.stringify(cr.control_room, null, 2);
  connectSSE();
  await loadCodeMirror(editor);
  const secrets = (boot.catalog && boot.catalog.secrets) || [];
  const hasKey = secrets.some(function (row) { return row.name === "OPENROUTER_API_KEY"; });
  const mlx = boot.catalog && boot.catalog.mlx_local;
  if (!hasKey && !(mlx && mlx.reachable)) openConnect();
}

document.getElementById("btn-save").addEventListener("click", async function () {
  const tab = editor.current();
  if (!tab) return;
  await api("/api/files/write", {
    method: "POST",
    body: JSON.stringify({ path: tab.path, content: editor.text() }),
  });
  tab.dirty = false;
  renderEditorTabs(editor.tabs, editor.active);
  await refreshDiff(tab.path);
});

document.getElementById("btn-send").addEventListener("click", async function () {
  const input = document.getElementById("chat-input");
  const text = input.value;
  input.value = "";
  await sendText(text);
});

document.getElementById("btn-stop").addEventListener("click", async function () {
  await api("/api/session/stop", { method: "POST", body: "{}" });
});

document.getElementById("btn-copy-chat").addEventListener("click", function () {
  copyText(chatMarkdown());
});

document.getElementById("btn-quote").addEventListener("click", function () {
  const selected = String(window.getSelection() || "").trim();
  if (!selected) return;
  const input = document.getElementById("chat-input");
  const quoted = selected.split("\n").map(function (line) { return "> " + line; }).join("\n");
  input.value = quoted + "\n\n" + input.value;
  input.focus();
});

document.getElementById("chat-log").addEventListener("click", function (event) {
  const button = event.target.closest("[data-copy]");
  if (!button) return;
  copyText(decodeURIComponent(button.dataset.copy || ""));
});

document.getElementById("chat-input").addEventListener("keydown", function (event) {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    document.getElementById("btn-send").click();
  }
});

document.getElementById("btn-checkpoint").addEventListener("click", async function () {
  const res = await api("/api/checkpoints/create", { method: "POST", body: JSON.stringify({ label: "manual" }) });
  state.lastCheckpoint = res.checkpoint_id;
  state.checkpoints = res.checkpoints || [];
  renderCheckpoints(state.checkpoints);
});

document.getElementById("btn-restore-cp").addEventListener("click", async function () {
  if (!state.lastCheckpoint) return;
  await api("/api/checkpoints/restore", {
    method: "POST",
    body: JSON.stringify({ checkpoint_id: state.lastCheckpoint }),
  });
});

document.getElementById("btn-causal").addEventListener("click", async function () {
  state.causal = !state.causal;
  document.getElementById("btn-causal").textContent = state.causal ? "File order" : "Causal order";
  document.getElementById("diff-host").hidden = false;
  document.getElementById("editor-host").hidden = state.causal;
  const tab = editor.current();
  await refreshDiff(tab ? tab.path : "");
});

document.getElementById("terminal-input").addEventListener("keydown", async function (event) {
  if (event.key !== "Enter") return;
  const command = event.target.value;
  event.target.value = "";
  await api("/api/terminal/run", { method: "POST", body: JSON.stringify({ command: command }) });
});

function renderModeRow(modes, activeId) {
  const host = document.getElementById("mode-buttons");
  if (!host) return;
  state.modes = Array.isArray(modes) ? modes : [];
  host.innerHTML = "";
  for (const item of state.modes) {
    const id = typeof item === "string" ? item : item.id;
    const label = typeof item === "string" ? item : (item.label || item.id);
    const summary = typeof item === "string" ? "" : (item.summary || "");
    const badge = typeof item === "string" ? "" : (item.badge || "");
    const btn = document.createElement("button");
    btn.type = "button";
    btn.dataset.mode = id;
    btn.textContent = label;
    if (summary) btn.title = summary;
    if (id === activeId) btn.classList.add("active");
    if (badge) {
      const tag = document.createElement("span");
      tag.className = "mode-badge";
      tag.textContent = " " + badge;
      btn.appendChild(tag);
    }
    host.appendChild(btn);
  }
}

const modeHost = document.getElementById("mode-buttons");
if (modeHost) {
  modeHost.addEventListener("click", function (event) {
    const btn = event.target.closest("[data-mode]");
    if (!btn) return;
    state.mode = btn.dataset.mode;
    renderModeRow(state.modes, state.mode);
    api("/api/session/mode", { method: "POST", body: JSON.stringify({ mode: state.mode }) });
  });
}

document.querySelectorAll("[data-dock]").forEach(function (btn) {
  btn.addEventListener("click", function () {
    document.querySelectorAll("[data-dock]").forEach(function (item) { item.classList.remove("active"); });
    btn.classList.add("active");
    document.querySelectorAll(".dock-view").forEach(function (panel) {
      panel.hidden = panel.id !== "dock-" + btn.dataset.dock;
    });
  });
});

document.querySelectorAll("[data-tab]").forEach(function (btn) {
  btn.addEventListener("click", function () {
    document.querySelectorAll("[data-tab]").forEach(function (item) { item.classList.remove("active"); });
    btn.classList.add("active");
    const showDiff = btn.dataset.tab === "diff";
    document.getElementById("editor-host").hidden = showDiff;
    document.getElementById("diff-host").hidden = !showDiff;
    if (showDiff) {
      const tab = editor.current();
      refreshDiff(tab ? tab.path : "");
    }
  });
});

document.getElementById("session-select").addEventListener("change", async function (event) {
  const id = event.target.value;
  if (!id) {
    await api("/api/session/new", { method: "POST", body: "{}" });
    state.messages = [];
    renderChat();
    return;
  }
  const snap = await api("/api/session/load", { method: "POST", body: JSON.stringify({ session_id: id }) });
  seedMessages(snap.session || snap);
});

document.getElementById("btn-arena-spawn").addEventListener("click", async function () {
  const slot = "slot-" + Date.now();
  const res = await api("/api/arena/create", {
    method: "POST",
    body: JSON.stringify({ slot_id: slot, label: "compare" }),
  });
  document.getElementById("arena-status").textContent = JSON.stringify(res.scratch, null, 2);
});

document.getElementById("btn-connect").addEventListener("click", openConnect);
document.getElementById("btn-connect-close").addEventListener("click", function () {
  document.getElementById("connect-drawer").hidden = true;
});
document.getElementById("btn-settings").addEventListener("click", function () { openSettings("environment"); });
document.getElementById("btn-settings-close").addEventListener("click", function () {
  document.getElementById("settings-drawer").hidden = true;
});
document.querySelectorAll("[data-settings-tab]").forEach(function (button) {
  button.addEventListener("click", function () { showSettings(button.dataset.settingsTab); });
});
document.getElementById("btn-logs").addEventListener("click", async function () {
  document.getElementById("logs-drawer").hidden = false;
  await refreshLogs();
});
document.getElementById("btn-logs-close").addEventListener("click", function () {
  document.getElementById("logs-drawer").hidden = true;
});
document.getElementById("logs-filter").addEventListener("input", refreshLogs);
document.getElementById("btn-logs-export").addEventListener("click", async function () {
  const data = await api("/api/sessions/events?limit=200");
  copyText(JSON.stringify(data.events, null, 2));
});

async function refreshLogs() {
  const q = document.getElementById("logs-filter").value || "";
  const data = await api("/api/sessions/events?limit=80&q=" + encodeURIComponent(q));
  const list = document.getElementById("logs-list");
  list.innerHTML = "";
  for (const event of data.events || []) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = event.seq + " " + event.type;
    button.addEventListener("click", function () {
      document.getElementById("logs-detail").textContent = JSON.stringify(event, null, 2);
    });
    list.appendChild(button);
  }
}

document.querySelectorAll("[data-connect-tab]").forEach(function (button) {
  button.addEventListener("click", function () {
    const local = button.dataset.connectTab === "local";
    document.getElementById("connect-or").hidden = local;
    document.getElementById("connect-local").hidden = !local;
  });
});

document.getElementById("btn-or-verify").addEventListener("click", async function () {
  const key = document.getElementById("or-key").value;
  const res = await api("/api/onboarding/verify", {
    method: "POST",
    body: JSON.stringify({
      provider_id: "openrouter",
      api_key: key,
      model_id: state.model || "qwen/qwen4-35b-a3b",
      save: true,
    }),
  });
  document.getElementById("or-key").value = "";
  document.getElementById("connect-message").textContent = (res.verification && res.verification.message) || "";
  if (res.verification && res.verification.ok && state.lastUserText) {
    document.getElementById("connect-drawer").hidden = true;
  }
});

document.getElementById("btn-or-oauth").addEventListener("click", async function () {
  await api("/api/onboarding/oauth/start", { method: "POST", body: "{}" });
  const timer = setInterval(async function () {
    const status = await api("/api/onboarding/oauth/status");
    document.getElementById("oauth-status").textContent = status.message || "";
    if (!status.running) clearInterval(timer);
  }, 1000);
});

document.getElementById("btn-probe").addEventListener("click", async function () {
  const data = await api("/api/onboarding/probe", { method: "POST", body: "{}" });
  const host = document.getElementById("local-list");
  host.innerHTML = "";
  for (const row of data.local || []) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = (row.ready ? "live " : "") + row.name + " " + (row.base_url || "");
    button.addEventListener("click", function () {
      document.getElementById("local-url").value = row.base_url || "";
      document.getElementById("local-model").value = row.default_model || (row.detected_models || [])[0] || "";
    });
    host.appendChild(button);
  }
});

document.getElementById("btn-local-save").addEventListener("click", async function () {
  const res = await api("/api/onboarding/verify", {
    method: "POST",
    body: JSON.stringify({
      provider_id: "local-custom",
      base_url: document.getElementById("local-url").value,
      model_id: document.getElementById("local-model").value || "default",
      api_key: document.getElementById("local-key").value,
      save: true,
    }),
  });
  document.getElementById("local-key").value = "";
  document.getElementById("connect-message").textContent = (res.verification && res.verification.message) || "";
});

document.getElementById("btn-inline-run").addEventListener("click", runInline);
document.getElementById("btn-inline-cancel").addEventListener("click", function () {
  document.getElementById("inline-bar").hidden = true;
  state.inline = null;
});
document.getElementById("btn-inline-accept").addEventListener("click", async function () {
  if (!state.inline) return;
  await api("/api/git/apply_hunk", {
    method: "POST",
    body: JSON.stringify({
      path: state.inline.path,
      start_line: state.inline.start_line,
      end_line: state.inline.end_line,
      replacement: state.inline.replacement,
    }),
  });
  editor.setText(state.inline.proposed);
  state.inline = null;
  document.getElementById("inline-bar").hidden = true;
});

document.getElementById("btn-quick-close").addEventListener("click", function () {
  document.getElementById("quick-open").hidden = true;
});
document.getElementById("quick-input").addEventListener("input", function (event) {
  fillQuick(event.target.value);
});
document.getElementById("search-input").addEventListener("keydown", async function (event) {
  if (event.key !== "Enter") return;
  const data = await api("/api/workspace/search?q=" + encodeURIComponent(event.target.value));
  const host = document.getElementById("search-hits");
  host.innerHTML = "";
  for (const hit of data.hits || []) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = hit.path + ":" + hit.line + " " + hit.text;
    button.addEventListener("click", function () { openFile(hit.path); });
    host.appendChild(button);
  }
});

window.addEventListener("keydown", function (event) {
  const meta = event.metaKey || event.ctrlKey;
  if (event.key === "Escape") {
    if (state.running) {
      api("/api/session/stop", { method: "POST", body: "{}" });
    }
    document.getElementById("quick-open").hidden = true;
    return;
  }
  if (!meta) return;
  if (event.key === "p" && !event.shiftKey) {
    event.preventDefault();
    openQuick("file");
  } else if (event.key === "s") {
    event.preventDefault();
    document.getElementById("btn-save").click();
  } else if (event.key === "k") {
    event.preventDefault();
    document.getElementById("inline-bar").hidden = false;
    document.getElementById("inline-input").focus();
  } else if (event.key === "l" && !event.shiftKey) {
    event.preventDefault();
    const tab = editor.current();
    if (!tab) return;
    const selection = editor.selection();
    state.pins.push(tab.path + ":" + selection.start + "-" + selection.end);
    renderPins();
  } else if (event.key === "," ) {
    event.preventDefault();
    openSettings("environment");
  } else if (event.shiftKey && (event.key === "O" || event.key === "o")) {
    event.preventDefault();
    openQuick("symbol");
  } else if (event.shiftKey && (event.key === "F" || event.key === "f")) {
    event.preventDefault();
    document.getElementById("search-panel").hidden = false;
    document.getElementById("search-input").focus();
  }
});

setInterval(renderPresence, 1000);

bootstrap().catch(function (err) {
  document.body.innerHTML = "<pre>Failed to start Hotfix Studio: " + escapeHtml(err.message) + "</pre>";
});

// lastAssistantText is part of the reducer contract the event log can use later.
void lastAssistantText;
