/* Owl Agent UI — vanilla JS, fully offline (no CDN assets). */
(() => {
"use strict";

/* ------------------------------------------------------------- helpers */
const $ = (s, el) => (el || document).querySelector(s);
const $$ = (s, el) => Array.from((el || document).querySelectorAll(s));

const OWL_SVG = `<svg viewBox="0 0 64 64" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
<defs><linearGradient id="owlg" x1="0" y1="0" x2="1" y2="1">
<stop offset="0" stop-color="#fbbf24"/><stop offset="1" stop-color="#f59e0b"/></linearGradient></defs>
<path d="M14 16 L9 3 L23 10 Z" fill="#d97706"/>
<path d="M50 16 L55 3 L41 10 Z" fill="#d97706"/>
<path d="M32 8 C47 8 56 20 56 34 C56 48 46 58 32 58 C18 58 8 48 8 34 C8 20 17 8 32 8 Z" fill="url(#owlg)"/>
<path d="M32 18 C40 18 46 24 46 31 C46 39 40 45 32 45 C24 45 18 39 18 31 C18 24 24 18 32 18 Z" fill="#fff7e6"/>
<circle cx="25.5" cy="31" r="6.3" fill="#fff"/><circle cx="38.5" cy="31" r="6.3" fill="#fff"/>
<circle cx="26.6" cy="32" r="2.9" fill="#111827"/><circle cx="37.4" cy="32" r="2.9" fill="#111827"/>
<circle cx="27.6" cy="30.9" r="1" fill="#fff"/><circle cx="38.4" cy="30.9" r="1" fill="#fff"/>
<path d="M32 36.5 L28.4 41.6 H35.6 Z" fill="#f97316"/>
</svg>`;

function esc(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;")
    .replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" }, ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    try { const j = await res.json(); msg = j.detail || j.message || msg; } catch {}
    throw new Error(msg);
  }
  return res.json();
}

function toast(msg, kind = "", ms = 4200) {
  const t = document.createElement("div");
  t.className = `toast ${kind}`;
  t.innerHTML = `<span>${kind === "err" ? "⚠️" : kind === "ok" ? "✅" : "💡"}</span><div>${esc(msg)}</div>`;
  $("#toasts").appendChild(t);
  setTimeout(() => t.remove(), ms);
}

/* ----------------------------------------------------- markdown (mini) */
function renderMarkdown(src) {
  const codeBlocks = [];
  // 1. pull out fenced code blocks
  let text = String(src ?? "").replace(/```([\w+-]*)[ \t]*\n?([\s\S]*?)(?:```|$)/g,
    (_, lang, code) => {
      codeBlocks.push({ lang: lang || "text", code: code.replace(/\n$/, "") });
      return `\u0000CB${codeBlocks.length - 1}\u0000`;
    });

  // 2. escape everything else
  text = esc(text);

  // 3. block-level parse
  const lines = text.split("\n");
  const out = [];
  let para = [], list = null, quote = [], table = null;

  const flushP = () => { if (para.length) { out.push(`<p>${inline(para.join("<br>"))}</p>`); para = []; } };
  const flushL = () => { if (list) { out.push(`<${list.t}>${list.items.map(i => `<li>${inline(i)}</li>`).join("")}</${list.t}>`); list = null; } };
  const flushQ = () => { if (quote.length) { out.push(`<blockquote>${inline(quote.join("<br>"))}</blockquote>`); quote = []; } };
  const flushT = () => { if (table) {
      const [head, , ...rows] = table;
      const cells = r => r.split("|").map(c => c.trim());
      out.push("<table><thead><tr>" + cells(head).map(c => `<th>${inline(c)}</th>`).join("") + "</tr></thead><tbody>" +
        rows.map(r => "<tr>" + cells(r).map(c => `<td>${inline(c)}</td>`).join("") + "</tr>").join("") + "</tbody></table>");
      table = null; } };
  const flushAll = () => { flushP(); flushL(); flushQ(); flushT(); };

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    const h = line.match(/^(#{1,6})\s+(.*)$/);
    const ul = line.match(/^\s*[-*+]\s+(.*)$/);
    const ol = line.match(/^\s*\d+[.)]\s+(.*)$/);
    const tq = line.match(/^&gt;\s?(.*)$/);
    if (/^\u0000CB\d+\u0000$/.test(line.trim())) { flushAll(); out.push(line.trim()); continue; }
    if (h) { flushAll(); out.push(`<h${h[1].length + 1}>${inline(h[2])}</h${h[1].length + 1}>`); continue; }
    if (/^\s*(?:---+|\*\*\*+|___+)\s*$/.test(line)) { flushAll(); out.push("<hr>"); continue; }
    if (ul) { flushP(); flushQ(); flushT(); if (list && list.t !== "ul") flushL(); if (!list) list = { t: "ul", items: [] }; list.items.push(ul[1]); continue; }
    if (ol) { flushP(); flushQ(); flushT(); if (list && list.t !== "ol") flushL(); if (!list) list = { t: "ol", items: [] }; list.items.push(ol[1]); continue; }
    if (tq) { flushP(); flushL(); flushT(); quote.push(tq[1]); continue; }
    if (/^\s*\|.*\|\s*$/.test(line) && i + 1 < lines.length && /^\s*\|[\s:|-]+\|\s*$/.test(lines[i + 1])) {
      flushP(); flushL(); flushQ(); table = [line.trim().replace(/^\||\|$/g, ""), lines[i + 1]]; i++; continue;
    }
    if (/^\s*\|.*\|\s*$/.test(line) && table) { table.push(line.trim().replace(/^\||\|$/g, "")); continue; }
    if (!line.trim()) { flushAll(); continue; }
    flushL(); flushQ(); flushT(); para.push(line);
  }
  flushAll();

  // 4. re-insert code blocks
  let html = out.join("\n");
  html = html.replace(/\u0000CB(\d+)\u0000/g, (_, n) => {
    const b = codeBlocks[+n];
    return `<div class="codeblock"><div class="code-head"><span>${esc(b.lang)}</span>` +
      `<button class="copy-btn">Copy</button></div><pre><code>${esc(b.code)}</code></pre></div>`;
  });
  return html;
}

function inline(s) {
  const codes = [];
  s = s.replace(/`([^`]+)`/g, (_, c) => { codes.push(c); return `\u0000IC${codes.length - 1}\u0000`; });
  s = s.replace(/\*\*\*([^*]+)\*\*\*/g, "<strong><em>$1</em></strong>");
  s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  s = s.replace(/(^|[\s(])\*([^*\n]+)\*/g, "$1<em>$2</em>");
  s = s.replace(/~~([^~]+)~~/g, "<del>$1</del>");
  s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g,
    '<a href="$2" target="_blank" rel="noopener">$1</a>');
  s = s.replace(/\u0000IC(\d+)\u0000/g, (_, n) => `<code>${codes[+n]}</code>`);
  return s;
}

/* ------------------------------------------------------------- state */
const state = {
  cfg: null,
  providers: [],
  sessions: [],
  current: null,          // session object (full)
  streaming: false,
  abort: null,            // AbortController
  runSessionId: null,
  pendingImages: [],      // [{media_type, data, dataUrl}]
  settingsProvider: null,
};

/* --------------------------------------------------------- status & cfg */
async function refreshConfig() {
  const [cfg, provs] = await Promise.all([api("/api/config"), api("/api/providers")]);
  state.cfg = cfg;
  state.providers = provs.providers;
  const p = state.providers.find(x => x.id === cfg.provider) || state.providers[0];
  const model = cfg.model || p.default_model;
  $("#model-label").textContent = `${p.name} · ${model}`;
  const dot = $("#status-dot");
  const ready = !p.requires_key || p.has_key;
  dot.className = "dot " + (ready ? "ok" : "warn");
  $("#ws-path").textContent = cfg.workspace;
  $("#ws-chip").title = "Workspace: " + cfg.workspace;
  return cfg;
}

/* ------------------------------------------------------------- sessions */
async function refreshSessions() {
  const { sessions } = await api("/api/sessions");
  state.sessions = sessions;
  renderSessionList();
}

function renderSessionList() {
  const el = $("#session-list");
  el.innerHTML = "";
  for (const s of state.sessions) {
    const item = document.createElement("div");
    item.className = "session-item" + (state.current && state.current.id === s.id ? " active" : "");
    item.innerHTML = `<span class="icon">💬</span><span class="title">${esc(s.title)}</span>` +
      `<button class="del" title="Delete">🗑</button>`;
    item.addEventListener("click", e => {
      if (e.target.closest(".del")) return;
      openSession(s.id);
    });
    $(".del", item).addEventListener("click", async () => {
      if (!confirm("Delete this chat?")) return;
      await api(`/api/sessions/${s.id}`, { method: "DELETE" });
      if (state.current && state.current.id === s.id) { state.current = null; $("#chat").innerHTML = ""; showWelcome(true); }
      refreshSessions();
      toast("Chat deleted", "ok", 2000);
    });
    el.appendChild(item);
  }
}

async function openSession(id) {
  if (state.streaming) { toast("Stop the current run before switching chats"); return; }
  const s = await api(`/api/sessions/${id}`);
  state.current = s;
  renderConversation(s);
  refreshSessions();
  $("#sidebar").classList.remove("open");
}

function renderConversation(s) {
  const chat = $("#chat");
  chat.innerHTML = "";
  showWelcome(!s.messages.length);
  let openCards = {};   // tool_call_id -> card element
  for (const m of s.messages) {
    if (m.role === "user") { chat.appendChild(userNode(m)); continue; }
    if (m.role === "assistant") {
      const node = assistantNode();
      $(".content .md", node) || null;
      const contentEl = $(".content", node);
      const mdDiv = document.createElement("div");
      mdDiv.className = "md";
      mdDiv.innerHTML = renderMarkdown(m.content || "");
      if (!m.content && (m.tool_calls || []).length) mdDiv.style.display = "none";
      contentEl.appendChild(mdDiv);
      chat.appendChild(node);
      for (const tc of m.tool_calls || []) {
        const card = toolCard(tc.name);
        setToolArgs(card, tc.arguments, true);
        openCards[tc.id] = card;
        chat.appendChild(card);
      }
      continue;
    }
    if (m.role === "tool" && openCards[m.tool_call_id]) {
      let parsed = null; try { parsed = JSON.parse(m.content); } catch {}
      setToolResult(openCards[m.tool_call_id], parsed, parsed ? parsed.ok !== false : true, true);
    }
  }
  scrollBottom(true);
}

function showWelcome(show) { $("#welcome").classList.toggle("hidden", !show); }

/* -------------------------------------------------------- message nodes */
function userNode(m) {
  const div = document.createElement("div");
  div.className = "msg user";
  let imgs = "";
  for (const im of m.images || []) {
    imgs += `<img src="data:${esc(im.media_type)};base64,${im.data}" alt="attachment">`;
  }
  div.innerHTML = `<div><div class="bubble">${esc(m.content)}</div>` +
    (imgs ? `<div class="imgs">${imgs}</div>` : "") + `</div>`;
  return div;
}

function assistantNode() {
  const div = document.createElement("div");
  div.className = "msg assistant";
  div.innerHTML = `<div class="avatar">${OWL_SVG}</div><div class="content"></div>`;
  return div;
}

function metaChip(text) {
  return `<span class="meta-chip">${esc(text)}</span>`;
}

const TOOL_ICONS = {
  read_file: "📄", write_file: "✏️", edit_file: "🩹", list_dir: "📁",
  search_files: "🔎", run_command: "⚡", fetch_url: "🌐",
};

function toolCard(name) {
  const card = document.createElement("div");
  card.className = "tool-card pending";
  card.innerHTML =
    `<div class="tool-head"><span class="t-icon">${TOOL_ICONS[name] || "🔧"}</span>` +
    `<span class="t-name">${esc(name)}</span>` +
    `<span class="t-status"><span class="spinner"></span><span class="t-text">preparing…</span></span>` +
    `<span class="chev">▶</span></div>` +
    `<div class="tool-body"><div class="sect"><div class="sect-label">Arguments</div><pre class="t-args"></pre></div>` +
    `<div class="sect result"><div class="sect-label">Result</div><pre class="t-res"></pre></div></div>`;
  $(".tool-head", card).addEventListener("click", () => card.classList.toggle("open"));
  return card;
}

function setToolArgs(card, argsFragment, replace) {
  const pre = $(".t-args", card);
  if (replace) { pre.textContent = ""; pre.dataset.buf = ""; }
  pre.dataset.buf = (pre.dataset.buf || "") + argsFragment;
  try { pre.textContent = JSON.stringify(JSON.parse(pre.dataset.buf), null, 2); }
  catch { pre.textContent = pre.dataset.buf; }
}

function setToolRunning(card) {
  $(".t-status", card).innerHTML = `<span class="spinner"></span><span class="t-text">running…</span>`;
  card.classList.add("open");
}

function setToolResult(card, parsed, ok, keepClosed) {
  const status = $(".t-status", card);
  status.className = "t-status " + (ok ? "ok" : "err");
  status.innerHTML = `<span>${ok ? "✓" : "✗"}</span><span class="t-text">${ok ? "done" : "failed"}</span>`;
  card.classList.remove("pending");
  const resEl = $(".result", card);
  resEl.classList.add(ok ? "ok" : "err");
  let text = "";
  if (parsed && typeof parsed === "object") {
    text = parsed.error ? String(parsed.error)
      : parsed.stdout !== undefined || parsed.stderr !== undefined
        ? [parsed.stdout, parsed.stderr, parsed.exit_code !== undefined ? `exit: ${parsed.exit_code}${parsed.timed_out ? " (timed out)" : ""}` : ""].filter(Boolean).join("\n")
        : JSON.stringify(parsed, null, 2);
  } else text = String(parsed ?? "");
  $(".t-res", card).textContent = text.slice(0, 8000);
  if (!keepClosed && !card.classList.contains("open")) card.classList.add("open");
}

/* ------------------------------------------------------------- scrolling */
function pinned() {
  const sc = $("#chat-scroll");
  return sc.scrollHeight - sc.scrollTop - sc.clientHeight < 90;
}
function scrollBottom(force) {
  const sc = $("#chat-scroll");
  if (force || state._pin !== false) sc.scrollTop = sc.scrollHeight;
}
$("#chat-scroll").addEventListener("scroll", () => { state._pin = pinned(); });

/* ------------------------------------------------------------ send flow */
function setStreamingUI(on) {
  state.streaming = on;
  const btn = $("#send-btn");
  btn.classList.toggle("stop", on);
  btn.innerHTML = on ? "■" : "➤";
  btn.title = on ? "Stop" : "Send";
  $("#input").placeholder = on ? "Owl is working… (■ to stop)" :
    "Message Owl Agent…  (Enter to send · Shift+Enter for newline)";
}

async function send() {
  if (state.streaming) { stopRun(); return; }
  const input = $("#input");
  const text = input.value.trim();
  const images = state.pendingImages.slice();
  if (!text && !images.length) return;

  input.value = ""; autoresize();
  state.pendingImages = [];
  renderPendingImages();

  showWelcome(false);
  const chat = $("#chat");

  const userMsg = { role: "user", content: text,
    images: images.map(i => ({ media_type: i.media_type, data: i.data })) };
  chat.appendChild(userNode(userMsg));
  scrollBottom(true);

  // assistant node with streaming areas
  const aNode = assistantNode();
  const contentEl = $(".content", aNode);
  const mdDiv = document.createElement("div");
  mdDiv.className = "md";
  mdDiv.innerHTML = `<span class="caret"></span>`;
  contentEl.appendChild(mdDiv);
  chat.appendChild(aNode);
  const cards = {};          // tool id -> card
  let textBuf = "";
  let lastPaint = 0;
  let metaRow = null;

  setStreamingUI(true);
  state.abort = new AbortController();

  const paint = (force) => {
    const now = performance.now();
    if (!force && now - lastPaint < 60) return;
    lastPaint = now;
    mdDiv.innerHTML = renderMarkdown(textBuf) + `<span class="caret"></span>`;
    scrollBottom();
  };

  try {
    const res = await fetch("/api/chat", {
      method: "POST", headers: { "Content-Type": "application/json" },
      signal: state.abort.signal,
      body: JSON.stringify({
        session_id: state.current ? state.current.id : null,
        message: text,
        images: images.map(i => ({ media_type: i.media_type, data: i.data })),
      }),
    });
    if (!res.ok || !res.body) {
      let msg = `HTTP ${res.status}`;
      try { const j = await res.json(); msg = j.detail || msg; } catch {}
      throw new Error(msg);
    }

    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    let finished = false;

    while (!finished) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let idx;
      while ((idx = buf.indexOf("\n\n")) >= 0) {
        const raw = buf.slice(0, idx); buf = buf.slice(idx + 2);
        const line = raw.split("\n").find(l => l.startsWith("data:"));
        if (!line) continue;
        let ev; try { ev = JSON.parse(line.slice(5)); } catch { continue; }

        switch (ev.type) {
          case "meta": {
            if (!state.current) state.current = { id: ev.session.id, messages: [], title: ev.session.title };
            state.current.title = ev.session.title;
            state.runSessionId = ev.session.id;
            renderSessionList();
            break;
          }
          case "delta": {
            if ((textBuf === "" && mdDiv.style.display === "none")) mdDiv.style.display = "";
            textBuf += ev.text; paint();
            break;
          }
          case "tool_call": {
            const card = toolCard(ev.name);
            cards[ev.id] = card;
            chat.appendChild(card);
            $(".t-status .t-text", card).textContent = "calling…";
            scrollBottom();
            break;
          }
          case "tool_args": {
            if (cards[ev.id]) setToolArgs(cards[ev.id], ev.args, false);
            break;
          }
          case "tool_ready": {
            if (cards[ev.id]) { try { setToolArgs(cards[ev.id], "", false); } catch {} setToolRunning(cards[ev.id]); }
            break;
          }
          case "tool_result": {
            if (cards[ev.id]) {
              let parsed = null; try { parsed = JSON.parse(typeof ev.result === "string" ? ev.result : JSON.stringify(ev.result)); } catch {}
              setToolResult(cards[ev.id], parsed ?? ev.result, ev.ok, false);
            }
            scrollBottom();
            break;
          }
          case "step": {
            const sd = document.createElement("div");
            sd.className = "step-divider";
            sd.textContent = ev.step > 1 ? `step ${ev.step}` : "thinking";
            chat.appendChild(sd);
            scrollBottom();
            break;
          }
          case "notice": {
            const n = document.createElement("div");
            n.className = "notice-line";
            n.innerHTML = `💡 <span>${esc(ev.message)}</span>`;
            chat.appendChild(n);
            break;
          }
          case "error": {
            const e = document.createElement("div");
            e.className = "error-card";
            e.innerHTML = `<div class="e-title">✕ ${esc(ev.kind || "error")}</div>` +
              `<div class="e-msg">${esc(ev.message)}</div>` +
              (ev.hint ? `<div class="e-hint">💡 ${esc(ev.hint)}</div>` : "") +
              `<div class="e-act"><button class="btn small" onclick="document.getElementById('model-pill').click()">Open settings</button></div>`;
            chat.appendChild(e);
            toast(ev.message, "err");
            break;
          }
          case "done": {
            finished = true;
            if (ev.usage && (ev.usage.prompt || ev.usage.completion)) {
              metaRow = document.createElement("div");
              metaRow.className = "meta-row";
              metaRow.innerHTML = metaChip(`${ev.usage.prompt} in · ${ev.usage.completion} out`) +
                metaChip(`${(ev.elapsed_ms / 1000).toFixed(1)}s`) + metaChip(`${ev.steps} step${ev.steps === 1 ? "" : "s"}`);
              contentEl.appendChild(metaRow);
            }
            break;
          }
        }
      }
    }
  } catch (err) {
    if (err.name === "AbortError") {
      toast("Stopped", "", 1600);
    } else {
      const e = document.createElement("div");
      e.className = "error-card";
      e.innerHTML = `<div class="e-title">✕ connection</div><div class="e-msg">${esc(err.message)}</div>` +
        `<div class="e-hint">Is the owl-agent server still running?</div>`;
      chat.appendChild(e);
    }
  } finally {
    paint(true);
    const caret = $(".caret", mdDiv); caret && caret.remove();
    if (!textBuf.trim() && !Object.keys(cards).length) {
      // nothing arrived — drop empty assistant shell
      aNode.remove();
    }
    setStreamingUI(false);
    state.abort = null;
    state.runSessionId = null;
    state._pin = true;
    refreshSessions();
    scrollBottom();
  }
}

async function stopRun() {
  try {
    if (state.runSessionId) await api(`/api/stop/${state.runSessionId}`, { method: "POST" });
  } catch {}
  if (state.abort) state.abort.abort();
}

/* -------------------------------------------------------------- composer */
function autoresize() {
  const t = $("#input");
  t.style.height = "auto";
  t.style.height = Math.min(200, t.scrollHeight) + "px";
}

function renderPendingImages() {
  const row = $("#images-row");
  row.innerHTML = "";
  row.classList.toggle("show", state.pendingImages.length > 0);
  for (const [i, im] of state.pendingImages.entries()) {
    const chip = document.createElement("div");
    chip.className = "img-chip";
    chip.innerHTML = `<img src="${im.dataUrl}" alt=""><button title="Remove">✕</button>`;
    $("button", chip).addEventListener("click", () => { state.pendingImages.splice(i, 1); renderPendingImages(); });
    row.appendChild(chip);
  }
}

async function addImages(files) {
  for (const f of files.slice(0, 4 - state.pendingImages.length)) {
    if (!f.type.startsWith("image/")) continue;
    if (f.size > 5 * 1024 * 1024) { toast(`${f.name}: images must be < 5 MB`, "err"); continue; }
    const dataUrl = await new Promise((ok, bad) => {
      const r = new FileReader();
      r.onload = () => ok(r.result); r.onerror = bad; r.readAsDataURL(f);
    });
    const m = dataUrl.match(/^data:([^;]+);base64,(.*)$/);
    if (m) state.pendingImages.push({ media_type: m[1], data: m[2], dataUrl });
  }
  renderPendingImages();
}

/* -------------------------------------------------------------- settings */
function openSettings() {
  state.settingsProvider = state.cfg.provider;
  fillSettingsInputs();
  renderSettings();
  $("#settings-overlay").classList.remove("hidden");
  $("#key-test-result").textContent = "";
  $("#key-test-result").className = "test-result";
}

function closeSettings() { $("#settings-overlay").classList.add("hidden"); }

function renderSettings() {
  const grid = $("#provider-grid");
  grid.innerHTML = "";
  for (const p of state.providers) {
    const card = document.createElement("div");
    card.className = "provider-card" + (state.settingsProvider === p.id ? " sel" : "");
    const badge = p.local ? `<span class="p-badge local">LOCAL</span>`
      : p.has_key ? `<span class="p-badge key-ok">KEY ✓</span>`
      : `<span class="p-badge no-key">NO KEY</span>`;
    card.innerHTML = `<div class="p-name">${esc(p.name)}</div>` +
      `<div class="p-sub">${esc(p.default_model)}</div><div style="margin-top:7px">${badge}</div>`;
    card.addEventListener("click", () => {
      state.settingsProvider = p.id;
      $("#key-test-result").textContent = "";
      $("#key-test-result").className = "test-result";
      renderSettings();
    });
    grid.appendChild(card);
  }
  syncSettingsFields();
}

function syncSettingsFields() {
  const p = state.providers.find(x => x.id === state.settingsProvider);
  if (!p) return;
  const keyField = $("#key-field");
  const masked = (state.cfg.keys[p.id] || {}).masked || "";
  const input = $("#key-input");
  input.value = "";
  if (p.requires_key) {
    keyField.style.display = "";
    input.placeholder = masked ? `saved: ${masked} — paste new to replace` : "Paste your API key…";
    $("#key-link").href = p.key_url || "#";
    $("#key-link").style.display = p.key_url ? "" : "none";
    $("#remove-key-btn").style.display = p.has_key ? "" : "none";
  } else {
    keyField.style.display = "none";
  }
  $("#model-input").value = state.settingsProvider === state.cfg.provider
    ? state.cfg.model : p.default_model;
  const hints = $("#model-hints");
  hints.innerHTML = "";
  for (const m of (p.models_hint || [])) {
    const b = document.createElement("button");
    b.textContent = m;
    b.addEventListener("click", () => { $("#model-input").value = m; });
    hints.appendChild(b);
  }
}

async function saveSettings() {
  const p = state.providers.find(x => x.id === state.settingsProvider);
  const body = {
    provider: state.settingsProvider,
    model: $("#model-input").value.trim() || p.default_model,
    params: {
      temperature: parseFloat($("#temp-range").value),
      max_tokens: parseInt($("#max-tokens").value, 10),
      max_steps: parseInt($("#max-steps").value, 10),
    },
    tools: {
      allow_shell: $("#allow-shell").checked,
      enable_web: $("#allow-web").checked,
      shell_timeout: parseInt($("#shell-timeout").value, 10),
    },
  };
  await api("/api/config", { method: "POST", body });
  closeSettings();
  await refreshConfig();
  toast("Settings saved", "ok", 2000);
}

async function testConnection() {
  const p = state.providers.find(x => x.id === state.settingsProvider);
  const result = $("#key-test-result");
  result.className = "test-result";
  result.innerHTML = `<span class="spinner"></span> testing…`;
  const typed = $("#key-input").value.trim();
  try {
    if (p.requires_key && typed) {
      await api(`/api/keys/${p.id}`, { method: "POST", body: { key: typed } });
    }
    const r = await api(`/api/keys/${p.id}/test`, { method: "POST" });
    if (r.ok) {
      result.className = "test-result ok";
      result.textContent = `✓ Connected — ${r.models} models visible`;
      await refreshConfig(); renderSettings();
    } else {
      result.className = "test-result err";
      result.textContent = `✗ ${r.message}${r.hint ? " — " + r.hint : ""}`;
    }
  } catch (e) {
    result.className = "test-result err";
    result.textContent = `✗ ${e.message}`;
  }
}

async function fetchModels() {
  const pid = state.settingsProvider;
  const btn = $("#fetch-models-btn");
  btn.disabled = true; btn.textContent = "…";
  try {
    const typed = $("#key-input").value.trim();
    if (state.providers.find(x => x.id === pid).requires_key && typed) {
      await api(`/api/keys/${pid}`, { method: "POST", body: { key: typed } });
    }
    const r = await api(`/api/models/${pid}`);
    const dl = $("#model-datalist");
    dl.innerHTML = "";
    if (r.ok) {
      for (const m of r.models.slice(0, 300)) {
        const o = document.createElement("option"); o.value = m; dl.appendChild(o);
      }
      const hints = $("#model-hints");
      hints.innerHTML = "";
      for (const m of r.models.slice(0, 10)) {
        const b = document.createElement("button"); b.textContent = m;
        b.addEventListener("click", () => { $("#model-input").value = m; });
        hints.appendChild(b);
      }
      toast(`${r.models.length} models loaded`, "ok", 2000);
    } else {
      toast(r.message, "err");
    }
  } finally {
    btn.disabled = false; btn.textContent = "↻ Fetch";
  }
}

/* ------------------------------------------------------------------ init */
function bindEvents() {
  $("#send-btn").addEventListener("click", send);
  $("#input").addEventListener("keydown", e => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); }
  });
  $("#input").addEventListener("input", autoresize);
  $("#attach-btn").addEventListener("click", () => $("#file-input").click());
  $("#file-input").addEventListener("change", e => { addImages([...e.target.files]); e.target.value = ""; });
  document.addEventListener("paste", e => {
    const files = [...(e.clipboardData?.files || [])].filter(f => f.type.startsWith("image/"));
    if (files.length) addImages(files);
  });

  $("#new-chat").addEventListener("click", async () => {
    if (state.streaming) { toast("Stop the current run first"); return; }
    state.current = null;
    $("#chat").innerHTML = "";
    showWelcome(true);
    $("#sidebar").classList.remove("open");
    $("#input").focus();
  });

  $("#open-settings").addEventListener("click", openSettings);
  $("#model-pill").addEventListener("click", openSettings);
  $("#hint-settings").addEventListener("click", openSettings);
  $("#welcome-cta").addEventListener("click", openSettings);
  $("#settings-close").addEventListener("click", closeSettings);
  $("#settings-cancel").addEventListener("click", closeSettings);
  $("#settings-save").addEventListener("click", saveSettings);
  $("#settings-overlay").addEventListener("mousedown", e => { if (e.target === e.currentTarget) closeSettings(); });
  $("#test-key-btn").addEventListener("click", testConnection);
  $("#fetch-models-btn").addEventListener("click", fetchModels);
  $("#key-eye").addEventListener("click", () => {
    const i = $("#key-input");
    i.type = i.type === "password" ? "text" : "password";
  });
  $("#save-key-btn").addEventListener("click", async () => {
    const key = $("#key-input").value.trim();
    if (!key) { toast("Paste a key first"); return; }
    await api(`/api/keys/${state.settingsProvider}`, { method: "POST", body: { key } });
    $("#key-input").value = "";
    await refreshConfig(); renderSettings();
    toast("Key saved locally", "ok");
  });
  $("#remove-key-btn").addEventListener("click", async () => {
    await api(`/api/keys/${state.settingsProvider}`, { method: "DELETE" });
    await refreshConfig(); renderSettings();
    toast("Key removed", "ok", 1800);
  });

  $("#temp-range").addEventListener("input", () => {
    $("#temp-val").textContent = parseFloat($("#temp-range").value).toFixed(1);
  });

  $("#menu-btn").addEventListener("click", () => $("#sidebar").classList.toggle("open"));

  document.addEventListener("keydown", e => {
    if (e.key === "Escape") closeSettings();
    if ((e.metaKey || e.ctrlKey) && e.key === ",") { e.preventDefault(); openSettings(); }
  });

  // example cards
  $$(".example-card").forEach(c => c.addEventListener("click", () => {
    $("#input").value = c.dataset.prompt;
    autoresize();
    $("#input").focus();
  }));

  // code copy buttons (event delegation)
  document.addEventListener("click", e => {
    const btn = e.target.closest(".copy-btn");
    if (!btn) return;
    const pre = btn.closest(".codeblock").querySelector("pre");
    navigator.clipboard.writeText(pre.textContent).then(() => {
      btn.textContent = "Copied ✓";
      setTimeout(() => (btn.textContent = "Copy"), 1400);
    });
  });
}

function fillSettingsInputs() {
  if (!state.cfg) return;
  $("#temp-range").value = state.cfg.params.temperature;
  $("#temp-val").textContent = parseFloat(state.cfg.params.temperature).toFixed(1);
  $("#max-tokens").value = state.cfg.params.max_tokens;
  $("#max-steps").value = state.cfg.params.max_steps;
  $("#allow-shell").checked = state.cfg.tools.allow_shell;
  $("#allow-web").checked = state.cfg.tools.enable_web;
  $("#shell-timeout").value = state.cfg.tools.shell_timeout;
  $("#ws-display").textContent = state.cfg.workspace;
}

async function init() {
  $("#brand-owl").innerHTML = OWL_SVG;
  $("#welcome-owl").innerHTML = OWL_SVG;
  bindEvents();
  try {
    await refreshConfig();
    // preload settings inputs
    $("#temp-range").value = state.cfg.params.temperature;
    $("#temp-val").textContent = state.cfg.params.temperature;
    $("#max-tokens").value = state.cfg.params.max_tokens;
    $("#max-steps").value = state.cfg.params.max_steps;
    $("#allow-shell").checked = state.cfg.tools.allow_shell;
    $("#allow-web").checked = state.cfg.tools.enable_web;
    $("#shell-timeout").value = state.cfg.tools.shell_timeout;
    $("#ws-display").textContent = state.cfg.workspace;
    await refreshSessions();
    const p = state.providers.find(x => x.id === state.cfg.provider);
    if (p && p.requires_key && !p.has_key) toast("No API key yet — open Settings to connect a provider", "", 6000);
  } catch (e) {
    toast(`Failed to reach server: ${e.message}`, "err");
  }
}

init();
})();
