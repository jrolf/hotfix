import { newAgent, applyEvent } from "./reducer.js";

const state = {
  token: "",
  workspace: "",
  mode: "agent",
  harness: "hotfix",
  model: "",
  endpoint: "openrouter",
  openPath: "",
  lastCheckpoint: "",
  agent: newAgent({ id: "primary" }),
  budgetUsd: 0,
};

async function api(path, options = {}) {
  const headers = Object.assign(
    { "Content-Type": "application/json", "X-Hotfix-Token": state.token },
    options.headers || {},
  );
  const res = await fetch(path, Object.assign({}, options, { headers }));
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || res.statusText);
  return data;
}

function renderTree(entries, depth = 0) {
  const ul = document.createElement("ul");
  for (const entry of entries || []) {
    const li = document.createElement("li");
    li.style.paddingLeft = depth * 10 + "px";
    li.textContent = entry.type === "dir" ? entry.name + "/" : entry.name;
    if (entry.type === "file") {
      li.addEventListener("click", () => openFile(entry.path));
    }
    ul.appendChild(li);
    if (entry.children && entry.children.length) {
      ul.appendChild(renderTree(entry.children, depth + 1));
    }
  }
  return ul;
}

async function openFile(path) {
  state.openPath = path;
  const data = await api("/api/files/read?path=" + encodeURIComponent(path));
  document.getElementById("editor").value = data.content || "";
  const diff = await api("/api/git/diff?path=" + encodeURIComponent(path));
  document.getElementById("diff-view").textContent = diff.diff || "";
}

function appendChat(role, text) {
  const log = document.getElementById("chat-log");
  const line = document.createElement("div");
  line.textContent = "[" + role + "] " + text;
  log.appendChild(line);
  log.scrollTop = log.scrollHeight;
}

function connectSSE() {
  const source = new EventSource("/api/events");
  source.onmessage = (msg) => {
    try {
      const envelope = JSON.parse(msg.data);
      const type = envelope.type || "";
      const data = envelope.data || {};
      if (type.startsWith("session_")) {
        if (type === "session_text") appendChat("assistant", data.delta || "");
        if (type === "session_user") appendChat("user", data.text || "");
        if (type === "session_settled") appendChat("assistant", data.reply || "");
        if (type === "session_harness" && data.event) {
          state.agent = applyEvent(state.agent, data.event);
          document.getElementById("dock-graph").textContent = JSON.stringify(state.agent.tfc, null, 2);
        }
      }
      if (type === "llm_telemetry") {
        const totals = (data.totals || {});
        state.budgetUsd = totals.cost_usd || totals.wire_cost_usd || 0;
        document.getElementById("budget-meter").textContent = "$" + Number(state.budgetUsd).toFixed(4);
        document.getElementById("dock-mmu").textContent = JSON.stringify(data, null, 2);
      }
      if (type === "terminal_output") {
        const term = document.getElementById("terminal-log");
        term.textContent += (data.text || "") + "\n";
        term.scrollTop = term.scrollHeight;
      }
    } catch (_err) {
      // ignore malformed frames
    }
  };
}

async function bootstrap() {
  const qs = new URLSearchParams(location.search);
  const boot = await api("/api/bootstrap");
  state.token = qs.get("csrf") || boot.csrf_token;
  state.workspace = boot.workspace_dir;
  document.getElementById("workspace-label").textContent = state.workspace;
  document.getElementById("git-branch").textContent = (boot.git && boot.git.branch) || "no-git";
  const treeHost = document.getElementById("file-tree");
  treeHost.innerHTML = "";
  treeHost.appendChild(renderTree(boot.tree.entries));

  const harnessSel = document.getElementById("harness-select");
  harnessSel.innerHTML = "";
  for (const row of boot.catalog.harnesses || []) {
    const opt = document.createElement("option");
    opt.value = row.id;
    opt.textContent = row.name + (row.health.installed ? "" : " (missing)");
    harnessSel.appendChild(opt);
  }
  harnessSel.value = boot.catalog.defaults.harness_id || "hotfix";
  state.harness = harnessSel.value;

  const modelSel = document.getElementById("model-select");
  modelSel.innerHTML = "";
  for (const row of boot.catalog.models || []) {
    const opt = document.createElement("option");
    opt.value = row.id;
    opt.textContent = row.provider + "/" + row.id;
    modelSel.appendChild(opt);
  }
  modelSel.value = boot.catalog.defaults.model_id || "";
  state.model = modelSel.value;

  const cr = await api("/api/control-room");
  document.getElementById("dock-control").textContent = JSON.stringify(cr.control_room, null, 2);
  connectSSE();
}

document.getElementById("btn-save").addEventListener("click", async () => {
  if (!state.openPath) return;
  await api("/api/files/write", {
    method: "POST",
    body: JSON.stringify({ path: state.openPath, content: document.getElementById("editor").value }),
  });
});

document.getElementById("btn-send").addEventListener("click", async () => {
  const text = document.getElementById("chat-input").value.trim();
  if (!text) return;
  await api("/api/session/send", {
    method: "POST",
    body: JSON.stringify({
      harness_id: state.harness,
      model_id: state.model,
      endpoint_id: state.endpoint,
      mode: state.mode,
      text,
    }),
  });
  document.getElementById("chat-input").value = "";
});

document.getElementById("btn-checkpoint").addEventListener("click", async () => {
  const res = await api("/api/checkpoints/create", { method: "POST", body: JSON.stringify({ label: "manual" }) });
  state.lastCheckpoint = res.checkpoint_id;
});

document.getElementById("btn-restore-cp").addEventListener("click", async () => {
  if (!state.lastCheckpoint) return;
  await api("/api/checkpoints/restore", {
    method: "POST",
    body: JSON.stringify({ checkpoint_id: state.lastCheckpoint }),
  });
});

document.getElementById("terminal-input").addEventListener("keydown", async (ev) => {
  if (ev.key !== "Enter") return;
  const command = ev.target.value;
  ev.target.value = "";
  await api("/api/terminal/run", { method: "POST", body: JSON.stringify({ command }) });
});

document.querySelectorAll("[data-mode]").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("[data-mode]").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    state.mode = btn.dataset.mode;
    api("/api/session/mode", { method: "POST", body: JSON.stringify({ mode: state.mode }) });
  });
});

document.querySelectorAll("[data-dock]").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("[data-dock]").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    document.querySelectorAll(".dock-view").forEach((panel) => {
      panel.hidden = panel.id !== "dock-" + btn.dataset.dock;
    });
  });
});

document.getElementById("btn-arena-spawn").addEventListener("click", async () => {
  const slot = "slot-" + Date.now();
  const res = await api("/api/arena/create", {
    method: "POST",
    body: JSON.stringify({ slot_id: slot, label: "compare" }),
  });
  document.getElementById("arena-status").textContent = JSON.stringify(res.scratch, null, 2);
});

bootstrap().catch((err) => {
  document.body.innerHTML = "<pre>Failed to start Hotfix Studio: " + err.message + "</pre>";
});