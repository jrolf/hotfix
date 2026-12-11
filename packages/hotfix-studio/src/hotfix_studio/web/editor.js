// editor.js - multi-tab code surface.
//
// The host prefers the self-contained CodeMirror bundle in ./vendor/codemirror.js
// when that file is present. Without it, a textarea still supports the same
// commands (tabs, save, selection for Cmd+K and Cmd+L) so the IDE is usable
// offline before the bundle is added. Business rules for transforms stay in
// editor_ops.py on the server.

const LANGUAGE_BY_EXT = {
  py: "python",
  js: "javascript",
  jsx: "javascript",
  ts: "typescript",
  tsx: "typescript",
  json: "json",
  md: "markdown",
  css: "css",
  html: "html",
  rs: "rust",
  go: "go",
};

export function languageForPath(path) {
  const ext = String(path || "").split(".").pop().toLowerCase();
  return LANGUAGE_BY_EXT[ext] || "";
}

/**
 * One open buffer. `view` is a CodeMirror EditorView when the bundle loaded,
 * otherwise null and `textarea` holds the text.
 */
export function createEditorHost(parent, hooks) {
  const host = {
    parent: parent,
    hooks: hooks || {},
    tabs: [],
    active: "",
    cm: null,
    useCm: false,
    textarea: null,
  };

  host.open = function open(path, content) {
    let tab = host.tabs.find((item) => item.path === path);
    if (!tab) {
      tab = { path: path, content: content || "", dirty: false };
      host.tabs.push(tab);
    } else {
      tab.content = content || "";
      tab.dirty = false;
    }
    host.active = path;
    host.mount();
    if (host.hooks.onTabs) host.hooks.onTabs(host.tabs, host.active);
  };

  host.current = function current() {
    return host.tabs.find((item) => item.path === host.active) || null;
  };

  host.text = function text() {
    if (host.useCm && host.cm) return host.cm.state.doc.toString();
    if (host.textarea) return host.textarea.value;
    const tab = host.current();
    return tab ? tab.content : "";
  };

  host.selection = function selection() {
    const body = host.text();
    const lines = body.split("\n");
    if (host.useCm && host.cm) {
      const range = host.cm.state.selection.main;
      const start = host.cm.state.doc.lineAt(range.from).number;
      const end = host.cm.state.doc.lineAt(range.to).number;
      return { start: start, end: end, text: body.slice(range.from, range.to) };
    }
    if (!host.textarea) return { start: 1, end: 1, text: "" };
    const startOffset = host.textarea.selectionStart || 0;
    const endOffset = host.textarea.selectionEnd || startOffset;
    const start = body.slice(0, startOffset).split("\n").length;
    const end = body.slice(0, endOffset).split("\n").length;
    return { start: start, end: end, text: body.slice(startOffset, endOffset) };
  };

  host.setText = function setText(next) {
    const tab = host.current();
    if (tab) {
      tab.content = next;
      tab.dirty = false;
    }
    if (host.useCm && host.cm) {
      host.cm.dispatch({
        changes: { from: 0, to: host.cm.state.doc.length, insert: next },
      });
    } else if (host.textarea) {
      host.textarea.value = next;
    }
  };

  host.markDirty = function markDirty() {
    const tab = host.current();
    if (tab) tab.dirty = true;
    if (host.hooks.onTabs) host.hooks.onTabs(host.tabs, host.active);
  };

  host.close = function close(path) {
    host.tabs = host.tabs.filter((item) => item.path !== path);
    if (host.active === path) {
      host.active = host.tabs.length ? host.tabs[host.tabs.length - 1].path : "";
    }
    host.mount();
    if (host.hooks.onTabs) host.hooks.onTabs(host.tabs, host.active);
  };

  host.mount = async function mount() {
    parent.innerHTML = "";
    const tab = host.current();
    if (!tab) {
      parent.textContent = "Open a file from the tree.";
      return;
    }
    if (host.cmFactory) {
      host.useCm = true;
      host.cm = host.cmFactory(parent, tab.content, languageForPath(tab.path), function () {
        tab.content = host.cm.state.doc.toString();
        host.markDirty();
      });
      return;
    }
    host.useCm = false;
    const area = document.createElement("textarea");
    area.id = "editor";
    area.spellcheck = false;
    area.value = tab.content;
    area.addEventListener("input", function () {
      tab.content = area.value;
      host.markDirty();
    });
    parent.appendChild(area);
    host.textarea = area;
  };

  return host;
}

/** Load the optional CodeMirror bundle. Missing file is not an error. */
export async function loadCodeMirror(host) {
  try {
    const mod = await import("./vendor/codemirror.js");
    if (mod && typeof mod.mountEditor === "function") {
      host.cmFactory = mod.mountEditor;
      host.mount();
    }
  } catch (_err) {
    host.cmFactory = null;
  }
}
