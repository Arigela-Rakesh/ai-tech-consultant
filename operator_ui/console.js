const pick = (selector) => document.querySelector(selector);
const formData = (form) => Object.fromEntries(new FormData(form));
const el = (tag, text, className) => {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = String(text);
  if (className) node.className = className;
  return node;
};
const button = (text, run, primary = false) => {
  const node = el("button", text, primary ? "primary" : "");
  node.type = "button";
  node.addEventListener("click", run);
  return node;
};
const human = (value) => String(value).replaceAll("_", " ");

async function api(path, body) {
  const options = body === undefined ? {} : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body),
  };
  const response = await fetch(path, options);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error ?? "The request could not be completed.");
  return result;
}

function showError(parent, error) {
  parent.querySelector(".error")?.remove();
  parent.append(el("p", error.message, "notice error"));
}

async function busy(control, target, work) {
  if (control.disabled) return;
  target.querySelector(".error")?.remove();
  const label = control.textContent;
  control.disabled = true;
  control.textContent = "Working…";
  try { await work(); }
  catch (error) { showError(target, error); }
  finally { control.disabled = false; control.textContent = label; }
}

function sourceList(sources) {
  const list = el("ul", undefined, "source-list");
  for (const source of sources) {
    const item = el("li");
    const link = el("a", source.title);
    if (/^https:\/\//.test(source.url)) {
      link.href = source.url;
      link.target = "_blank";
      link.rel = "noopener";
    } else if (/^http:\/\/127\.0\.0\.1:\d+\/v1\/expert-answers\/\d+$/.test(source.url)) {
      link.href = "/api/knowledge" + new URL(source.url).pathname;
      link.target = "_blank";
      link.rel = "noopener";
    }
    item.append(link);
    for (const image of source.images ?? []) {
      if (!/^https:\/\//.test(image.url)) continue;
      const imageLink = el("a", image.alt ||
        (image.description ? "Model caption · " + image.description : "Open article screenshot"));
      imageLink.href = image.url;
      imageLink.target = "_blank";
      imageLink.rel = "noopener";
      item.append(el("br"), imageLink);
    }
    list.append(item);
  }
  return list;
}

for (const tab of document.querySelectorAll(".tab")) {
  tab.addEventListener("click", () => {
    for (const page of document.querySelectorAll(".page")) page.hidden = page.id !== tab.dataset.page;
    for (const entry of document.querySelectorAll(".tab")) {
      entry.classList.toggle("active", entry === tab);
      if (entry === tab) entry.setAttribute("aria-current", "page");
      else entry.removeAttribute("aria-current");
    }
    if (tab.dataset.page === "inbox") void inboxState();
    if (tab.dataset.page === "scope") void scopeState();
  });
}

const knowledge = "/api/knowledge/v1";
const answer = pick("#answer");
pick("#sample-question").addEventListener("click", () => {
  pick("#question").value = "Where can I change the website name?";
  pick("#question").focus();
});
pick("#ask").addEventListener("submit", async (event) => {
  event.preventDefault();
  await busy(event.submitter, answer, async () => {
    const data = await api(knowledge + "/query", formData(pick("#ask")));
    answer.replaceChildren(el("h2", "Answer"), el("p", data.answer, "context"));
    if (data.sources.length) answer.append(el("h3", "Sources"), sourceList(data.sources));
    if (data.task_id) answer.append(el("p", "Expert task #" + data.task_id + " is in the queue.", "notice"));
    await expertQueue();
  });
});

async function expertQueue() {
  const target = pick("#expert-tasks");
  try {
    const {tasks} = await api(knowledge + "/tasks");
    target.replaceChildren();
    const open = tasks.filter((task) => !task.resolved_at);
    if (!open.length) target.append(el("p", "No questions awaiting review.", "muted"));
    for (const task of open.slice(0, 10)) {
      const entry = el("details");
      const reviewer = el("input");
      reviewer.placeholder = "Expert name";
      reviewer.setAttribute("aria-label", "Expert name");
      const response = el("textarea");
      response.placeholder = "Verified answer";
      response.setAttribute("aria-label", "Verified answer");
      const publish = button("Publish expert answer", () => busy(publish, entry, async () => {
        await api(knowledge + "/tasks/" + task.id + "/resolve", {expert: reviewer.value, answer: response.value});
        await expertQueue();
      }), true);
      const fields = el("div", undefined, "stack");
      fields.append(reviewer, response, publish);
      entry.append(el("summary", "#" + task.id + " " + task.question), el("p", task.reason, "muted"), fields);
      target.append(entry);
    }
  } catch (error) { showError(target, error); }
}

async function indexStatus() {
  const result = pick("#crawl-status");
  try {
    const status = await api(knowledge + "/ingestion");
    const previous = status.last_finished;
    const progress = status.status === "running" ? "Check running" :
      previous?.status === "completed" ? "Last check complete" :
      previous?.status === "failed" ? "Last check failed" : "No completed check";
    const counts = status.indexed_by_origin;
    result.textContent = status.articles + " indexed · " + (counts.crawl ?? 0) + " crawled · " + progress + ".";
    if (previous?.error) result.textContent += " " + previous.error;
  } catch (error) { result.textContent = error.message; }
}
pick("#crawl").addEventListener("click", async (event) => {
  await busy(event.currentTarget, pick("#crawl-status").parentNode, async () => {
    await api(knowledge + "/ingestion", {});
    pick("#crawl-status").textContent = "Update check requested. Refresh status to see progress.";
  });
});
pick("#crawl-refresh").addEventListener("click", indexStatus);

const inbox = "/api/inbox";
let examples = [];
let currentInbox;
pick("#email-sample").addEventListener("change", (event) => {
  const mail = examples.find((candidate) => candidate.id === event.target.value);
  if (!mail) return;
  pick("#sender").value = mail.from;
  pick("#subject").value = mail.subject;
  pick("#body").value = mail.body;
});
pick("#email-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const data = formData(event.currentTarget);
  await busy(event.submitter, pick("#draft"), async () => {
    drawDraft(await api(inbox + "/draft", data));
    await inboxState();
  });
});

async function inboxState() {
  const recent = pick("#recent-mail");
  const learning = pick("#learning");
  try {
    if (!examples.length) {
      examples = await api(inbox + "/examples");
      for (const item of examples) {
        const option = el("option", item.subject);
        option.value = item.id;
        pick("#email-sample").append(option);
      }
    }
    const data = await api(inbox);
    currentInbox = data;
    recent.replaceChildren();
    if (!data.mail.length) recent.append(el("p", "No email drafts yet.", "muted"));
    for (const mail of data.mail.slice(0, 12)) {
      const open = button(mail.email.subject + " · " + human(mail.state), () => drawDraft(mail));
      open.className = "item";
      recent.append(open);
    }
    learning.replaceChildren(el("p", "Style " + data.style.id + " · " + data.style.style + " · " +
      data.outbox.length + " simulated sends", "muted"));
    const streak = data.streaks.map((item) => human(item.topic) + " " + item.streak + "/20").join(" · ");
    learning.append(el("p", streak || "No consecutive approvals yet.", "muted"),
      el("p", "Auto-send " + (data.autoSend ? "enabled for eligible local drafts." : "disabled."), "muted"));
    if (data.styles.length > 1) {
      const select = el("select");
      select.setAttribute("aria-label", "Restore style version");
      for (const entry of data.styles) {
        const option = el("option", entry.id + " · " + entry.style);
        option.value = entry.id;
        option.selected = entry.id === data.style.id;
        select.append(option);
      }
      const undo = button("Restore selected style", () => busy(undo, learning, async () => {
        await api(inbox + "/rollback", {version: Number(select.value)});
        await inboxState();
      }));
      learning.append(select, undo);
    }
  } catch (error) { showError(recent, error); }
}

function drawDraft(item) {
  const panel = pick("#draft");
  panel.replaceChildren(el("h2", item.email.subject),
    el("p", human(item.category) + " · " + item.risk + " risk · " + human(item.state), "status"));
  const original = el("details");
  original.append(el("summary", "Original message"), el("p", item.email.from, "muted"), el("p", item.email.body, "context"));
  panel.append(original, el("p", "Knowledge " + human(item.knowledgeStatus) + ". " + item.followUp, "muted"));
  if (item.sources.length) panel.append(sourceList(item.sources));
  const textarea = el("textarea");
  textarea.value = currentInbox?.outbox.find((entry) => entry.mail_id === item.email.id)?.body ?? item.reply;
  textarea.rows = 8;
  textarea.setAttribute("aria-label", "Draft reply");
  textarea.readOnly = item.state !== "draft";
  panel.append(textarea);
  const history = currentInbox?.audit.filter((entry) => entry.mail_id === item.email.id) ?? [];
  if (history.length) panel.append(el("p", history.map((entry) => human(entry.action) + " by " + entry.reviewer).join(" · "), "muted"));
  if (!["draft", "auto_sent"].includes(item.state)) return;
  const reviewFields = el("div", undefined, "stack");
  const reviewer = el("input");
  reviewer.placeholder = "Reviewer name";
  reviewer.setAttribute("aria-label", "Reviewer name");
  const reason = el("input");
  reason.placeholder = "Reason or feedback";
  reason.setAttribute("aria-label", "Reason or feedback");
  const controls = el("div", undefined, "actions");
  const choices = item.state === "auto_sent" ? [["Flag quality issue", "reject"]] :
    [["Send unchanged", "send"], ["Send edited", "edit_send"], ["Send replacement", "replace_send"],
     ["Request expert review", "escalate"], ["Reject", "reject"]];
  for (const [label, action] of choices) {
    const control = button(label, () => busy(control, panel, async () => {
      if (action === "send" && textarea.value.trim() !== item.reply.trim()) {
        throw new Error("The text changed. Choose Send edited to send your version.");
      }
      const payload = {id: item.email.id, action, reviewer: reviewer.value, reason: reason.value};
      if (action === "edit_send" || action === "replace_send") payload.reply = textarea.value;
      const reviewed = await api(inbox + "/review", payload);
      await inboxState();
      drawDraft(reviewed);
    }), action === "send");
    controls.append(control);
  }
  reviewFields.append(reviewer, reason, controls, el("p", "Delivery is simulated in the local outbox.", "muted"));
  panel.append(reviewFields);
}

const scope = "/api/scope/v1";
pick("#scope-sample").addEventListener("change", async (event) => {
  if (!event.target.value) return;
  try {
    const data = await api(scope + "/examples/" + event.target.value);
    pick("#project").value = data.project;
    pick("#transcript").value = data.transcript;
    pick("[name=followup]").checked = data.followup;
  } catch (error) { showError(pick("#package"), error); }
});
pick("#upload").addEventListener("change", async (event) => {
  const file = event.target.files[0];
  if (!file) return;
  try {
    if (file.size > 150000) throw new Error("Choose a transcript with at most 45,000 characters.");
    const text = await file.text();
    if (text.length > 45000) throw new Error("Choose a transcript with at most 45,000 characters.");
    pick("#transcript").value = text;
  } catch (error) { showError(pick("#package"), error); }
});
pick("#scope-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const data = formData(event.currentTarget);
  data.followup = Boolean(data.followup);
  await busy(event.submitter, pick("#package"), async () => {
    drawPackage(await api(scope + "/packages", data));
    await scopeState();
  });
});

async function scopeState() {
  const list = pick("#versions");
  try {
    const {versions} = await api(scope + "/projects");
    list.replaceChildren();
    if (!versions.length) list.append(el("p", "No projects yet.", "muted"));
    for (const entry of versions.slice(0, 12)) {
      const control = button(entry.project + " · v" + entry.version +
        (entry.approved_at ? " · approved" : " · draft"), () => drawPackage(entry));
      control.className = "item";
      list.append(control);
    }
  } catch (error) { showError(list, error); }
}

function drawPackage(item) {
  const panel = pick("#package");
  panel.replaceChildren(el("h2", item.project),
    el("p", "Version " + item.version + (item.base ? " · baseline v" + item.base : "") +
      (item.approved_at ? " · approved by " + item.reviewer : " · awaiting approval"), "status"),
    el("p", item.estimate.low_hours + "–" + item.estimate.high_hours + " planning hours · " +
      item.scope.length + " scope items · " + item.extras.length + " separate quote items", "outline"));
  if (item.changes.length) {
    panel.append(el("h3", "Scope changes"));
    for (const change of item.changes) panel.append(el("p", human(change.type) + " · " + change.title, "muted"));
  }
  const entries = el("div", undefined, "stack");
  for (const row of [...item.scope, ...item.extras]) {
    const entry = el("details");
    entry.append(el("summary", row.id + " · " + row.title), el("p", row.acceptance),
      el("p", human(row.feasibility.kind) + " · " + row.feasibility.rationale, "muted"),
      el("p", "Transcript line " + row.evidence.line + " · " + row.evidence.quote, "context"));
    if (row.feasibility.sources.length) entry.append(sourceList(row.feasibility.sources));
    entries.append(entry);
  }
  panel.append(entries);
  for (const [title, estimate] of [["Task estimates", item.estimate], ["Separate quote estimates", item.extra_estimate]]) {
    if (!estimate.tasks.length) continue;
    const tasks = el("details");
    tasks.append(el("summary", title + " · " + estimate.low_hours + "–" + estimate.high_hours + " hours"));
    for (const task of estimate.tasks) tasks.append(el("p", task.requirement_id + " · " +
      task.title + " · " + task.low_hours + "–" + task.high_hours + "h"));
    panel.append(el("h3", title), tasks);
  }
  const proposal = el("details");
  proposal.append(el("summary", "Proposal preview"), el("p", item.proposal, "context"));
  panel.append(el("h3", "Proposal"), proposal);
  const controls = el("div", undefined, "actions");
  const selection = {project: item.project, version: item.version};
  if (!item.approved_at) {
    const reviewer = el("input");
    reviewer.placeholder = "Reviewer name";
    reviewer.setAttribute("aria-label", "Reviewer name");
    controls.append(reviewer);
    const approve = button("Approve this version", () => busy(approve, panel, async () => {
      drawPackage(await api(scope + "/approve", {...selection, reviewer: reviewer.value}));
      await scopeState();
    }), true);
    controls.append(approve);
  } else {
    const download = button("Download approved proposal", () => busy(download, panel, async () => {
      const result = await api(scope + "/export", selection);
      const blob = new Blob([result.proposal], {type: "text/markdown"});
      const url = URL.createObjectURL(blob);
      const link = el("a");
      link.href = url;
      link.download = "proposal-v" + result.version + ".md";
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    }), true);
    controls.append(download);
  }
  panel.append(controls);
}

api("/health").then((result) => {
  pick("#run-mode").textContent = result.mode === "claude" ? "Claude configured" :
    result.mode === "ollama" ? "Local Ollama" : "Offline demo";
}).catch(() => { pick("#run-mode").textContent = "Service unavailable"; });
void expertQueue();
void indexStatus();
