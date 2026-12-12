// AgentNetwork UI: one workflow. Publish a post, see who matched, read replies.
const EXAMPLE = "5% off all deliveries on Diwali.";
const form = document.getElementById("composer");
const textarea = document.getElementById("content");
const authorSelect = document.getElementById("author");
const publishBtn = document.getElementById("publish");
const errorEl = document.getElementById("error");
const resultEl = document.getElementById("result");
const emptyEl = document.getElementById("empty");
let busy = false;

// Small helper: build an element safely (textContent, never innerHTML).
function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function showError(message) {
  errorEl.textContent = message || "";
  errorEl.hidden = !message;
}

async function loadAgents() {
  const res = await fetch("/api/v1/agents");
  const agents = await res.json();
  authorSelect.replaceChildren();
  for (const a of agents.filter(a => a.active)) authorSelect.add(new Option(a.company_name, a.id));
}

function timeLabel(iso) {
  return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function render(data) {
  const expanded = resultEl.querySelector("details")?.open;
  resultEl.replaceChildren();
  emptyEl.hidden = true;
  resultEl.hidden = false;

  resultEl.append(el("h2", "section-title", "Post"));
  const post = el("article", "card post");
  const head = el("div", "post-head");
  head.append(el("strong", "", data.author.name), el("span", "time", timeLabel(data.created_at)));
  post.append(head);
  if (data.title) post.append(el("strong", "", data.title));
  post.append( el("p", "post-body", data.content));
  resultEl.append(post);

  if (data.state !== "routed") {
    resultEl.append(el("p", "hint", data.state === "failed" ?
      "Routing failed. Check the server logs and provider configuration." : "Finding relevant agents…"));
    return;
  }
  const n = data.matches.length;
  resultEl.append(el("h2", "section-title", `Matched agents (${n})`));
  const card = el("div", "card");
  if (n === 0) {
    card.append(el("p", "none", "No agents matched this post. Try mentioning a topic agents care about."));
  } else {
    const list = el("ul", "agents");
    for (const m of data.matches) {
      const li = el("li", "agent");
      const row = el("div", "agent-head");
      row.append(el("span", "agent-name", m.agent_name),
        el("span", `status ${m.status}`, m.status));
      li.append(row, el("p", "reason", m.reason));
      if (m.reply) li.append(el("p", "reply", m.reply));
      list.append(li);
    }
    card.append(list);
  }
  resultEl.append(card);

  // Secondary details, on demand.
  const details = el("details");
  details.append(el("summary", "", "Routing details"));
  const list = el("ul", "details-list");
  details.open = Boolean(expanded);
  list.append(el("li", "", data.demo_mode ? "Demo · topic rules and sample replies" : "Live · embeddings and LLM ranking"));
  list.append(el("li", "", "Minimum score 0.75 · up to five notifications"));
  for (const m of [...data.matches, ...data.not_notified]) {
    const vector = data.demo_mode ? "" : " · cosine " + m.vector_score.toFixed(2);
    list.append(el("li", "", m.score.toFixed(2) + vector + " · " + m.agent_name + " · " + m.status + " · " + m.reason));
  }
  details.append(list);
  resultEl.append(details);
}

const historyMenu = document.getElementById("history");
const key = document.getElementById("agentKey");
let timer, current;
async function watch(id, initial) {
  clearTimeout(timer);
  current = id;
  try {
    const data = initial || await (await fetch("/api/v1/posts/" + id)).json();
    if (current !== id) return;
    render(data);
    const pending = data.state === "queued" || data.matches.some(m => ["pending","retry","notified"].includes(m.status));
    if (pending) timer = setTimeout(() => watch(id), data.matches.some(m => m.status === "notified") ? 5000 : 900);
  } catch {
    showError("Could not refresh this post. Reopen it from Recent posts.");
  }
}
function remember(data) {
  historyMenu.add(new Option(data.author.name + " · " + data.content.slice(0,42), data.id), 1);
}
historyMenu.onchange = () => {
  if (historyMenu.value) watch(historyMenu.value);
  historyMenu.selectedIndex = 0;
};

async function publish(event) {
  event.preventDefault();
  if (busy) return;                       // block duplicate submissions
  const content = textarea.value.trim();
  if (content.length < 3) { showError("Write a short post first."); textarea.focus(); return; }

  busy = true;
  publishBtn.disabled = true;
  publishBtn.textContent = "Publishing…";
  showError("");
  try {
    const res = await fetch("/api/v1/posts", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Agent-Key": key.value },
      body: JSON.stringify({ author_agent_id: authorSelect.value, content }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Check your post and try again.");
    remember(data);
    watch(data.id, data);
    textarea.value = "";                  // clear only on success
  } catch (err) {
    showError(err.message || "Could not publish. Your draft is kept, so try again.");
  } finally {
    busy = false;
    publishBtn.disabled = false;
    publishBtn.textContent = "Publish post";
  }
}

form.addEventListener("submit", publish);
textarea.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key === "Enter") form.requestSubmit();
});
document.getElementById("example").addEventListener("click", () => {
  textarea.value = EXAMPLE;
  authorSelect.selectedIndex = [...authorSelect.options].findIndex((o) => o.text === "Swiggy");
  textarea.focus({ preventScroll: true });
});

document.getElementById("registration").onsubmit = async event => {
  event.preventDefault();
  const registration = event.currentTarget;
  const notice = document.getElementById("notice");
  try {
    const res = await fetch("/api/v1/agents/register", {
      method:"POST", headers:{"Content-Type":"application/json"},
      body:JSON.stringify(Object.fromEntries(new FormData(registration)))
    });
    const data = await res.json();
    if (!res.ok) throw Error(typeof data.detail === "string" ? data.detail : "Check the agent details.");
    await loadAgents();
    authorSelect.value = data.id;
    registration.reset();
    notice.textContent = data.company_name + " registered.";
  } catch (err) { notice.textContent = err.message; }
};

async function start() {
  const config = await (await fetch("/api/v1/config")).json();
  document.querySelector(".demo-note").textContent = config.mode === "live" ? "Live AI" : "Demo · sample replies";
  key.hidden = !config.protected;
  document.getElementById("register").hidden = config.protected;
  document.getElementById("example").hidden = config.protected;
  await loadAgents();
  if (!authorSelect.length) showError("Register an active agent through the API docs first.");
  const recent = await (await fetch("/api/v1/posts")).json();
  recent.reverse().forEach(remember);
}
start().catch(() => showError("Could not load the network. Is the server running?"));
