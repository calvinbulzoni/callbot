"use strict";

const $app = document.getElementById("app");
const ASK_LIVE = "ASK_LIVE";
const state = { me: null, drafts: {}, poll: null, saveTimer: null };

// ------------------------------------------------------------ helpers
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const nl = (s) => esc(s).replace(/\n/g, "<br>");

async function api(path, opts = {}) {
  const res = await fetch(path, {
    method: opts.method || "GET",
    headers: opts.body ? { "Content-Type": "application/json" } : {},
    body: opts.body ? JSON.stringify(opts.body) : undefined,
    credentials: "same-origin",
  });
  if (res.status === 401 && !path.endsWith("/login")) { renderLogin(); throw new Error("login"); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `Error ${res.status}`);
  return data;
}

function toast(msg) {
  const t = document.getElementById("toast");
  t.textContent = msg; t.classList.add("show");
  clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove("show"), 2600);
}

function ago(ts) {
  const s = Date.now() / 1000 - ts;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return new Date(ts * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function statusPill(c) {
  const map = {
    draft: ["Draft", ""], dialing: ["Dialing", "live"], in_progress: ["On the call", "live"],
    done: ["Done", "done"], failed: ["Failed", "failed"],
  };
  const [label, cls] = map[c.status] || [c.status, ""];
  const dot = cls === "live" ? '<span class="dot"></span>' : "";
  const reh = c.rehearsal ? '<span class="pill rehearsal">Rehearsal</span> ' : "";
  return `${reh}<span class="pill ${cls}">${dot}${label}</span>`;
}

const LOGO = `<svg viewBox="0 0 32 32" aria-hidden="true"><rect width="32" height="32" rx="9" fill="var(--accent)"/><path d="M11.2 8.5c.6 0 1.1.4 1.3 1l1 3c.2.6 0 1.2-.5 1.6l-1.3 1c.9 1.9 2.4 3.4 4.3 4.3l1-1.3c.4-.5 1-.7 1.6-.5l3 1c.6.2 1 .7 1 1.3v2.6c0 .8-.7 1.5-1.5 1.5C14.4 24 8 17.6 8 10c0-.8.7-1.5 1.5-1.5z" fill="var(--accent-ink)"/><circle cx="22" cy="10" r="3" fill="var(--accent-ink)" opacity=".85"/></svg>`;

function stopPolling() { clearInterval(state.poll); state.poll = null; }

// ------------------------------------------------------------ router
async function route() {
  stopPolling();
  const h = location.hash.replace(/^#/, "");
  try {
    if (!state.me) state.me = await api("/api/me");
    if (h === "/new") return renderNew();
    const m = h.match(/^\/call\/(\w+)/);
    if (m) return renderCall(m[1]);
    return renderHome();
  } catch (e) { if (e.message !== "login") $app.innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
}
window.addEventListener("hashchange", route);
const go = (h) => { if (location.hash === h) route(); else location.hash = h; };

// ------------------------------------------------------------ login
function renderLogin() {
  stopPolling();
  $app.innerHTML = `
    <div style="padding-top:12vh">
      <div class="brand">${LOGO} callbot</div>
      <h1 style="margin-top:28px">Welcome back</h1>
      <p class="sub">Enter your passcode.</p>
      <form id="f">
        <label class="field"><input type="password" id="pc" autocomplete="current-password" placeholder="Passcode" autofocus></label>
        <button class="btn">Unlock</button>
      </form>
    </div>`;
  document.getElementById("f").onsubmit = async (e) => {
    e.preventDefault();
    try { await api("/api/login", { method: "POST", body: { passcode: document.getElementById("pc").value } }); state.me = null; route(); }
    catch (err) { toast(err.message); }
  };
}

// ------------------------------------------------------------ home
async function renderHome() {
  const calls = await api("/api/calls");
  const active = calls.filter((c) => c.status === "dialing" || c.status === "in_progress");
  const item = (c) => `
    <a class="card tight list-item" href="#/call/${c.id}">
      <div class="top"><span class="title">${esc(c.company || "Untitled")}</span>${statusPill(c)}</div>
      <div class="goal">${esc(c.goal || c.task)}</div>
      <div class="small muted" style="margin-top:6px">${ago(c.created_at)}</div>
    </a>`;
  $app.innerHTML = `
    <div class="topbar"><div class="brand">${LOGO} callbot</div></div>
    <h1>${state.me.name ? `Hi ${esc(state.me.name)}.` : "Hi."}</h1>
    <p class="sub">What call can I take off your plate?</p>
    ${active.length ? `<h2>Happening now</h2>${active.map(item).join("")}` : ""}
    <h2>History</h2>
    ${calls.filter((c) => !active.includes(c)).map(item).join("") || '<div class="empty">No calls yet.</div>'}
    <div class="sticky"><div><button class="btn" onclick="go('#/new')">＋ New call</button></div></div>`;
  if (active.length) state.poll = setInterval(() => { if (!location.hash.startsWith("#/call")) renderHome().catch(() => {}); }, 5000);
}

// ------------------------------------------------------------ new call
function renderNew() {
  $app.innerHTML = `
    <div class="topbar"><button class="back" onclick="go('#/')">‹ Calls</button></div>
    <h1>New call</h1>
    <p class="sub">Say who to call and what you need. I'll figure out what they'll ask for.</p>
    <form id="f">
      <label class="field"><span>What do you need done?</span>
        <textarea id="task" placeholder="Cancel my Xfinity internet. I'm moving and don't want any retention offers." autofocus></textarea></label>
      <label class="field"><span>Phone number (optional if it's a big company)</span>
        <input type="tel" id="phone" placeholder="+18009346489" inputmode="tel"></label>
      <div class="sticky"><div><button class="btn" id="go">Prep the call</button></div></div>
    </form>`;
  const prefill = sessionStorage.getItem("prefill");
  if (prefill) { document.getElementById("task").value = prefill; sessionStorage.removeItem("prefill"); }
  document.getElementById("f").onsubmit = async (e) => {
    e.preventDefault();
    const task = document.getElementById("task").value.trim();
    let phone = document.getElementById("phone").value.replace(/[^\d+]/g, "");
    if (phone && !phone.startsWith("+")) phone = (phone.length === 10 ? "+1" : "+") + phone;
    if (!task) return toast("Tell me what the call is for");
    $app.innerHTML = `<div class="loading"><div class="spinner"></div>Prepping the call…<br><span class="small">Working out what they'll ask and how they'll push back.</span></div>`;
    try { const c = await api("/api/calls", { method: "POST", body: { task, phone } }); go(`#/call/${c.id}`); }
    catch (err) { toast(err.message); renderNew(); document.getElementById("task").value = task; }
  };
}

// ------------------------------------------------------------ call (draft or live)
async function renderCall(id) {
  const c = await api(`/api/calls/${id}`);
  if (c.status === "draft") return renderDraft(c);
  renderLive(c);
}

function setPath(obj, path, val) {
  const keys = path.split(".");
  let o = obj;
  keys.slice(0, -1).forEach((k) => (o = o[k]));
  o[keys.at(-1)] = val;
}

function queueSave(id) {
  clearTimeout(state.saveTimer);
  state.saveTimer = setTimeout(() => api(`/api/calls/${id}/brief`, { method: "PUT", body: { brief: state.drafts[id] } }).catch(() => {}), 600);
}

function renderDraft(c) {
  const b = (state.drafts[c.id] ||= c.brief);
  const order = { required: 0, likely: 1, maybe: 2 };
  const details = b.details.map((d, i) => ({ d, i })).sort((x, y) => order[x.d.likelihood] - order[y.d.likelihood]);
  const live = (d) => d.value === ASK_LIVE;

  $app.innerHTML = `
    <div class="topbar"><button class="back" onclick="go('#/')">‹ Calls</button>
      <button class="back" style="color:var(--danger)" id="del">Delete</button></div>
    <h1>${esc(b.company)}</h1>
    <p class="sub">${esc(c.task)}</p>
    ${b.heads_up ? `<div class="callout warn small">${nl(b.heads_up)}</div>` : ""}

    <h2>The call</h2>
    <div class="card">
      <label class="field"><span>Number to call</span><input type="tel" data-path="phone_number" value="${esc(b.phone_number)}" placeholder="+1…"></label>
      <label class="field" style="margin:0"><span>Goal</span><textarea data-path="goal" style="min-height:64px">${esc(b.goal)}</textarea></label>
    </div>

    ${b.decisions.length ? `<h2>Your calls to make</h2><div class="card">${b.decisions.map((d, i) => `
      <label class="field" ${i === b.decisions.length - 1 ? 'style="margin:0"' : ""}><span>${esc(d.question)}</span>
        <select data-path="decisions.${i}.choice">${[...new Set([...(d.options || []), d.default])].map((o) =>
          `<option ${o === (d.choice || d.default) ? "selected" : ""}>${esc(o)}</option>`).join("")}</select></label>`).join("")}</div>` : ""}

    <h2>What they'll ask for</h2>
    <div class="card">${details.map(({ d, i }) => `
      <div class="detail">
        <div class="head"><span class="name">${esc(d.label)}</span><span class="chip ${d.likelihood}">${d.likelihood}</span></div>
        ${d.why ? `<div class="why">${esc(d.why)}</div>` : ""}
        <input type="${d.sensitive ? "password" : "text"}" data-path="details.${i}.value" data-idx="${i}"
          value="${live(d) ? "" : esc(d.value)}" ${live(d) ? "disabled" : ""}
          placeholder="${live(d) ? "Agent will ask you during the call" : "Leave blank if you don't know"}" autocomplete="off">
        <label class="toggle"><input type="checkbox" data-live="${i}" ${live(d) ? "checked" : ""}> Ask me during the call</label>
      </div>`).join("")}
    </div>
    <p class="small muted" style="margin:0 4px">Secret fields aren't saved. They go to the agent only when you dial.</p>

    <h2>It will refuse</h2>
    <div class="card small"><ul class="plain">${b.must_refuse.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>
    <h2>Before hanging up it gets</h2>
    <div class="card small"><ul class="plain">${b.get_before_hanging_up.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>

    <h2>Anything else?</h2>
    <div class="card"><textarea data-path="notes" placeholder="e.g. The account is under my wife's name, she's fine with this.">${esc(b.notes)}</textarea></div>

    <h2>Mode</h2>
    <div class="card switch-row">
      <div><div style="font-weight:600">Rehearsal</div>
        <div class="small muted">Call my phone${state.me.phone_hint ? ` (${esc(state.me.phone_hint)})` : ""} instead. I'll play the rep.</div></div>
      <input type="checkbox" id="reh">
    </div>
    <div class="sticky"><div><button class="btn" id="dial">Place call</button></div></div>`;

  const grow = (el) => { if (el.tagName === "TEXTAREA") { el.style.height = "auto"; el.style.height = el.scrollHeight + 2 + "px"; } };
  $app.querySelectorAll("[data-path]").forEach((el) => {
    grow(el);
    el.addEventListener("input", () => { grow(el); setPath(b, el.dataset.path, el.value); queueSave(c.id); });
  });
  $app.querySelectorAll("[data-live]").forEach((el) => el.addEventListener("change", () => {
    const i = +el.dataset.live, input = $app.querySelector(`input[data-idx="${i}"]`);
    b.details[i].value = el.checked ? ASK_LIVE : input.value;
    input.disabled = el.checked;
    input.placeholder = el.checked ? "Agent will ask you during the call" : "Leave blank if you don't know";
    queueSave(c.id);
  }));
  const reh = document.getElementById("reh"), dialBtn = document.getElementById("dial");
  reh.onchange = () => (dialBtn.textContent = reh.checked ? "Call me to rehearse" : "Place call");
  document.getElementById("del").onclick = async () => {
    if (!confirm("Delete this draft?")) return;
    await api(`/api/calls/${c.id}`, { method: "DELETE" }); delete state.drafts[c.id]; go("#/");
  };
  dialBtn.onclick = async () => {
    const to = reh.checked ? "your phone" : `${b.company} at ${b.phone_number || "(no number)"}`;
    if (!confirm(`Call ${to} now?`)) return;
    dialBtn.disabled = true; dialBtn.textContent = "Dialing…";
    clearTimeout(state.saveTimer);
    try {
      await api(`/api/calls/${c.id}/dial`, { method: "POST", body: { brief: b, rehearsal: reh.checked } });
      delete state.drafts[c.id];
      route();
    } catch (err) { toast(err.message); dialBtn.disabled = false; dialBtn.textContent = reh.checked ? "Call me to rehearse" : "Place call"; }
  };
}

function renderLive(c) {
  $app.innerHTML = `
    <div class="topbar"><button class="back" onclick="go('#/')">‹ Calls</button><span id="pill"></span></div>
    <h1>${esc(c.company || "Call")}</h1>
    <p class="sub">${esc(c.goal || c.task)}</p>
    <div id="qbox"></div>
    <div id="summary"></div>
    <h2 id="th">Conversation</h2>
    <div id="transcript" class="transcript"></div>
    <div id="qlog"></div>
    <div class="sticky"><div id="actions"></div></div>`;
  const keys = {};
  const patch = (id, html) => { if (keys[id] !== html) { keys[id] = html; document.getElementById(id).innerHTML = html; } };

  const update = (c) => {
    const active = c.status === "dialing" || c.status === "in_progress";
    patch("pill", statusPill(c));

    const open = c.questions.filter((q) => q.answer == null).at(-1);
    if (open && active) {
      if (keys.qid !== open.id) {
        keys.qid = open.id;
        document.getElementById("qbox").innerHTML = `
          <div class="card question">
            <div class="chip" style="color:var(--accent)">The agent needs you</div>
            <div class="q">${esc(open.question)}</div>
            <textarea id="ans" style="min-height:60px" placeholder="Your answer"></textarea>
            <button class="btn" id="send" style="margin-top:10px">Send</button>
            <div class="quick"><button class="btn secondary small" data-q="transfer">Transfer me</button>
              <button class="btn secondary small" data-q="I don't know, continue without it">Skip</button>
              <button class="btn secondary small" data-q="hang up">Hang up</button></div>
          </div>`;
        const send = async (text) => {
          if (!text.trim()) return;
          try { await api(`/api/calls/${c.id}/answer`, { method: "POST", body: { question_id: open.id, answer: text } }); toast("Sent to the agent"); tick(); }
          catch (err) { toast(err.message); }
        };
        document.getElementById("send").onclick = () => send(document.getElementById("ans").value);
        document.querySelectorAll("[data-q]").forEach((b) => (b.onclick = () => send(b.dataset.q)));
        navigator.vibrate?.(200);
      }
    } else if (keys.qid !== null) { keys.qid = null; document.getElementById("qbox").innerHTML = ""; }

    patch("summary", c.summary ? `<div class="callout"><div class="chip" style="color:var(--accent);margin-bottom:6px">Summary</div><div class="summary">${esc(c.summary)}</div></div>`
      : c.status === "failed" ? `<div class="callout warn">The call didn't go through. ${esc(c.error || "")}</div>` : "");

    const t = c.transcript.map((m) => `<div class="bubble ${m.role === "agent" ? "agent" : "user"}"><div class="who">${m.role === "agent" ? "Agent" : (c.rehearsal ? "You" : "Them")}</div>${esc(m.message)}</div>`).join("");
    patch("transcript", t || `<div class="empty small">${active ? "Waiting for someone to pick up… Live text shows up here as the call goes." : "No transcript."}</div>`);

    const answered = c.questions.filter((q) => q.answer != null);
    patch("qlog", answered.length ? `<h2>You answered</h2>${answered.map((q) => `<div class="card tight small"><div class="muted">${esc(q.question)}</div><div style="font-weight:600">${esc(q.answer)}</div></div>`).join("")}` : "");

    patch("actions", active ? `<button class="btn danger" id="hang">Hang up now</button>`
      : `<div class="row"><button class="btn secondary" id="again">Call again</button><button class="btn secondary" id="del">Delete</button></div>`);
    const hang = document.getElementById("hang");
    if (hang) hang.onclick = async () => { if (confirm("End the call now?")) { try { await api(`/api/calls/${c.id}/hangup`, { method: "POST" }); toast("Hanging up…"); } catch (e) { toast(e.message); } } };
    const again = document.getElementById("again");
    if (again) again.onclick = () => { sessionStorage.setItem("prefill", c.task); go("#/new"); };
    const del = document.getElementById("del");
    if (del) del.onclick = async () => { if (confirm("Delete this call and its transcript?")) { await api(`/api/calls/${c.id}`, { method: "DELETE" }); go("#/"); } };

    if (!active) stopPolling();
  };

  const tick = async () => { try { update(await api(`/api/calls/${c.id}`)); } catch {} };
  update(c);
  if (c.status === "dialing" || c.status === "in_progress") state.poll = setInterval(tick, 2000);
}

route();
