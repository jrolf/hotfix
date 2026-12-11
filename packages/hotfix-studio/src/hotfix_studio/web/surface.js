// surface.js - plain facts the Studio chat draws. No DOM, no network.
//
// These rules match hotfix_coder.surface so a letter, a proof line, and a
// "you said" chip mean the same thing in the browser as they do in the terminal.
// The widgets in app.js decide where to mount them.

const FILENAME_RE = /(?<![\w./])([A-Za-z0-9_-]+\.[A-Za-z]{1,5})(?![\w])/g;
const PORT_RE = /\bport\s+(\d{2,5})\b/i;
const INTEGER_RE = /\b(\d+)\b/g;
const CONTRAST_RE = /\b(disagree|said|versus|vs|and)\b/i;
const PROSE_WORDS = ["email", "paragraph", "script", "caption"];

/** Up to four chips from the message the person just sent. */
export function parseYouSaid(text) {
  const raw = String(text || "");
  const chips = [];
  const seen = new Set();
  function add(label) {
    if (!label || seen.has(label) || chips.length >= 4) return;
    seen.add(label);
    chips.push(label);
  }
  for (const match of raw.matchAll(FILENAME_RE)) add(match[1]);
  const port = PORT_RE.exec(raw);
  if (port) add("port " + port[1]);
  if (CONTRAST_RE.test(raw)) {
    const numbers = [];
    for (const match of raw.matchAll(INTEGER_RE)) {
      if (!numbers.includes(match[1])) numbers.push(match[1]);
      if (numbers.length === 2) break;
    }
    if (numbers.length === 2) add(numbers[0] + " and " + numbers[1]);
  }
  return chips;
}

/** True when a written file should read as words, not as a code dump. */
export function presentAsProse(path, saidText) {
  const name = String(path || "").split("/").pop().toLowerCase();
  if (name.endsWith(".txt")) return true;
  const haystack = String(saidText || "").toLowerCase();
  return PROSE_WORDS.some((word) => haystack.includes(word));
}

/** One-line header for a run of tool, thought, and delegation rows. */
export function traceGroupSummary(rows, seconds) {
  let tools = 0;
  let thoughts = 0;
  let delegations = 0;
  const errors = [];
  for (const row of rows || []) {
    const kind = String(row.kind || "tool");
    if (kind === "thought") thoughts += 1;
    else if (kind === "delegation") delegations += 1;
    else tools += 1;
    const error = String(row.error || "").trim();
    if (error) errors.push(error);
  }
  const parts = [];
  if (tools) parts.push(tools + (tools === 1 ? " tool call" : " tool calls"));
  if (thoughts) parts.push(thoughts + (thoughts === 1 ? " thought" : " thoughts"));
  if (delegations) parts.push(delegations + (delegations === 1 ? " delegation" : " delegations"));
  if (errors.length) parts.push(errors.length + (errors.length === 1 ? " error" : " errors"));
  if (seconds !== undefined && seconds !== null) parts.push(Math.floor(seconds) + "s");
  let line = parts.length ? parts.join(", ") : "Background";
  if (errors.length) line = line + " " + errors[0];
  return line;
}

export function escapeHtml(text) {
  return String(text || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/**
 * Render a small subset of Markdown to HTML.
 * Fenced code becomes a card with a copy button. The text is escaped first.
 */
export function renderMarkdown(markdown) {
  const raw = String(markdown || "");
  const parts = raw.split("```");
  let html = "";
  for (let index = 0; index < parts.length; index += 1) {
    if (index % 2 === 1) {
      const chunk = parts[index];
      const newline = chunk.indexOf("\n");
      const body = newline === -1 ? chunk : chunk.slice(newline + 1);
      html +=
        '<div class="code-card"><button type="button" class="copy-btn" data-copy="' +
        encodeURIComponent(body) +
        '">Copy</button><pre><code>' +
        escapeHtml(body) +
        "</code></pre></div>";
    } else {
      let text = escapeHtml(parts[index]);
      text = text.replace(/^### (.+)$/gm, "<h3>$1</h3>");
      text = text.replace(/^## (.+)$/gm, "<h3>$1</h3>");
      text = text.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
      text = text.replace(/`([^`]+)`/g, "<code>$1</code>");
      text = text.replace(/\n/g, "<br>");
      html += text;
    }
  }
  return html;
}

/** First N lines of a body, for a card that still copies the full text. */
export function firstLines(body, limit) {
  const lines = String(body || "").split("\n");
  return lines.slice(0, limit || 12).join("\n");
}
