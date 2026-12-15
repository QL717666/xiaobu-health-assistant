const $ = (sel) => document.querySelector(sel);
const messagesEl = $("#messages");
const inputEl = $("#input");
const formEl = $("#chatForm");
const sendBtn = $("#sendBtn");

let sessionId = localStorage.getItem("xiaobu_session") || crypto.randomUUID();
localStorage.setItem("xiaobu_session", sessionId);

const comp = window.createCompanion
  ? window.createCompanion($("#companion"), $("#compBubble"))
  : null;

function bubble(html, role, extra = "") {
  const wrap = document.createElement("div");
  wrap.className = `msg ${role}`;
  wrap.innerHTML = `<div class="bubble">${html}${extra}</div>`;
  messagesEl.appendChild(wrap);
  messagesEl.scrollTop = messagesEl.scrollHeight;
  return wrap;
}

function escapeHtml(s) {
  return s.replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

function traceHtml(trace) {
  if (!trace || !trace.length) return "";
  const rows = trace.map((t) => {
    const args = t.args.length > 160 ? t.args.slice(0, 160) + "…" : t.args;
    return `调用 ${t.name}(${args})\n→ ${JSON.stringify(t.result).slice(0, 300)}`;
  }).join("\n\n");
  return `<details class="trace"><summary>工具调用 ${trace.length} 次</summary><code>${escapeHtml(rows)}</code></details>`;
}

async function send(text) {
  bubble(escapeHtml(text), "user");
  const loading = bubble("小步正在想…", "bot");
  loading.querySelector(".bubble").classList.add("loading");
  sendBtn.disabled = true;
  if (comp) comp.set("thinking");
  try {
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: text, session_id: sessionId }),
    });
    const data = await res.json();
    loading.remove();
    if (!res.ok) {
      bubble(escapeHtml(data.error || "请求失败"), "bot");
      if (comp) { comp.set("idle"); }
    } else {
      bubble(escapeHtml(data.reply), "bot", traceHtml(data.trace));
      if (comp) {
        comp.set("happy");
        if (data.alerts && data.alerts.length) {
          comp.say(data.alerts[0].advice, 4200);
        }
        comp.idleLater(1500);
      }
      loadBrief();
    }
  } catch (err) {
    loading.remove();
    bubble("网络好像断了，检查一下服务是否还在运行。", "bot");
  } finally {
    sendBtn.disabled = false;
    if (comp && comp.mood === "thinking") comp.set("idle");
  }
}

formEl.addEventListener("submit", (e) => {
  e.preventDefault();
  const text = inputEl.value.trim();
  if (!text) return;
  inputEl.value = "";
  inputEl.style.height = "auto";
  const chips = $("#chips");
  if (chips) chips.remove();
  send(text);
});

const chipsEl = $("#chips");
if (chipsEl) {
  chipsEl.addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-q]");
    if (!btn) return;
    chipsEl.remove();
    send(btn.dataset.q);
  });
}

inputEl.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    formEl.requestSubmit();
  }
});

inputEl.addEventListener("input", () => {
  inputEl.style.height = "auto";
  inputEl.style.height = Math.min(inputEl.scrollHeight, 120) + "px";
});

$("#clearBtn").addEventListener("click", () => {
  sessionId = crypto.randomUUID();
  localStorage.setItem("xiaobu_session", sessionId);
  messagesEl.innerHTML = "";
  bubble("新对话开始。今天想问点什么？", "bot");
});

async function loadBrief() {
  try {
    const res = await fetch("/api/brief");
    const data = await res.json();
    $("#nowText").textContent = data.now || "";
    renderWeather(data);
    renderSchedules(data.schedules || []);
  } catch (e) {
    $("#weatherBody").textContent = "加载失败";
  }
}

function renderWeather(data) {
  const body = $("#weatherBody");
  if (!data.days || !data.days.length) {
    body.textContent = data.error || "暂无数据";
    return;
  }
  $("#weatherSrc").textContent =
    (data.source || "") + (data.stale ? "（缓存）" : "");

  body.classList.remove("skeleton");
  body.innerHTML = data.days.slice(0, 3).map((d) => `
    <div class="day-row">
      <span class="t">${d.weekday} ${d.date.slice(5)}</span>
      <span class="v">${d.text}　${fmt(d.tmin)}~${fmt(d.tmax)}℃　${fmt(d.pop)}%</span>
    </div>`).join("");

  const alerts = data.alerts || [];
  $("#alertCard").hidden = alerts.length === 0;
  $("#alertList").innerHTML = alerts
    .map((a) => `<li>${escapeHtml(a.text)} — ${escapeHtml(a.advice)}</li>`)
    .join("");

  if (comp && alerts.length && comp.mood !== "thinking") {
    comp.set("alert");
    comp.say(alerts[0].text, 7000);
  }
}

function renderSchedules(items) {
  const el = $("#scheduleList");
  if (!items.length) {
    el.innerHTML = '<li class="empty">这两天没有日程</li>';
    return;
  }
  el.innerHTML = items.map((s) => `
    <li>
      <span class="when">${s.start_at.slice(5)}</span>
      <span>${escapeHtml(s.title)}</span>
    </li>`).join("");
}

const fmt = (v) => (v === null || v === undefined ? "—" : Math.round(v));

// ---------------- 站内通知（主动提醒的展示端） ----------------

const toastsEl = $("#toasts");

function toast(text) {
  if (!toastsEl) return;
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = text;
  toastsEl.appendChild(el);
  setTimeout(() => {
    el.classList.add("out");
    setTimeout(() => el.remove(), 400);
  }, 9000);
}

let lastSeen = Number(localStorage.getItem("xiaobu_last_reminder") || 0);

async function pollNotifications() {
  try {
    const res = await fetch("/api/notifications");
    const data = await res.json();
    const items = (data.items || []).slice().sort((a, b) => a.id - b.id);
    const fresh = items.filter((it) => it.id > lastSeen);
    fresh.forEach((it) => {
      toast(it.content);
      if (comp) { comp.set("alert"); comp.say(it.content, 8000); }
    });
    if (items.length) {
      lastSeen = Math.max(lastSeen, ...items.map((it) => it.id));
      localStorage.setItem("xiaobu_last_reminder", String(lastSeen));
    }
  } catch (e) { /* 离线时静默 */ }
}

$("#checkBtn")?.addEventListener("click", async () => {
  const btn = $("#checkBtn");
  btn.disabled = true;
  btn.textContent = "检查中…";
  try {
    const res = await fetch("/api/reminder/tick", { method: "POST" });
    const data = await res.json();
    await pollNotifications();
    if (!data.count) toast("暂时没有需要提醒的事项");
  } catch (e) {
    toast("检查失败，服务可能没在运行");
  } finally {
    btn.disabled = false;
    btn.textContent = "检查提醒";
  }
});

loadBrief();
setInterval(loadBrief, 5 * 60 * 1000);
pollNotifications();
setInterval(pollNotifications, 60 * 1000);
