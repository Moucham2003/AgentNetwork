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
  for (const a of agents) authorSelect.add(new Option(a.company_name, a.id));
}

function timeLabel(iso) {
  return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function render(data) {
  resultEl.replaceChildren();

  resultEl.append(el("h2", "section-title", "Post"));
  const post = el("article", "card post");
  const head = el("div", "post-head");
  head.append(el("strong", "", data.author.name), el("span", "time", timeLabel(data.created_at)));
  post.append(head, el("p", "post-body", data.content));
  resultEl.append(post);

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
        el("span", `status ${m.status}`, m.status === "replied" ? "Replied" : "Notified"));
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
  for (const m of data.matches) list.append(el("li", "", `notified   ${m.agent_name}  (${m.score} shared)`));
  for (const o of data.not_notified) list.append(el("li", "", `skipped    ${o.agent_name}  (${o.score} shared, needs 2)`));
  details.append(list);
  resultEl.append(details);

  emptyEl.hidden = true;
  resultEl.hidden = false;
}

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
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ author_agent_id: authorSelect.value, content }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Check your post and try again.");
    render(data);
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

loadAgents().catch(() => showError("Could not load agents. Is the server running?"));
