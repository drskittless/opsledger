"use strict";

// The page only shows and asks. Every amount and decision comes from the API.
let state = null;      // the last /api/state reply
let decision = null;   // the last engine decision on this ticket, for the result panel
let approvalId = null; // the approval that decision opened, if any
let turnId = null;     // the latest reply, for "How this reply was made"
let busy = false;      // one action at a time
let timer = null;      // counts the seconds while busy

const byId = (id) => document.getElementById(id);
const money = new Intl.NumberFormat("en-US", { minimumFractionDigits: 2, trailingZeroDisplay: "stripIfInteger" });
const rupees = (paise) => `Rs ${money.format(paise / 100)}`; // the same format as the engine's own text
const words = (value) => value.replaceAll("_", " ");
const day = (iso) => new Date(`${iso.slice(0, 10)}T00:00`).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
const clock = (iso) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

const OUTCOMES = {
  refund: ["Refund allowed", "good"],
  deny: ["Refund denied", "bad"],
  escalate: ["Needs a person", "warn"],
};
const STATUSES = {
  pending: ["In progress", ""],
  succeeded: ["Succeeded", "good"],
  failed: ["Failed", "bad"],
  unknown: ["Unknown, not failed", "unknown"],
};
const ACTIONS = { refund: "Refund", cancel_and_refund: "Cancel shipment and refund" };

// --- Building blocks. Text always goes in as a text node, never as HTML ---

function el(tag, className, ...children) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  node.append(...children);
  return node;
}

const badge = ([text, kind]) => el("span", `badge ${kind}`, text);
const cite = (label) => el("span", label.startsWith("ORD-") ? "cite order" : "cite", label);
const pair = (main, sub) => el("div", "pair", el("strong", "", main), el("span", "muted", sub));
const ruleCite = (rule) => cite(`${rule.doc} ${rule.section}`);

/** Turns [ORD-1002] and [Refund Policy 2.1] into chips. The rest stays plain text. */
function withCitations(text) {
  return text.split(/(\[(?:ORD-\d{4}|[^[\]\n]+ \d+\.\d+)\])/).map((part, index) =>
    index % 2 ? cite(part.slice(1, -1)) : part);
}

function figures(d) {
  const row = (label, ...value) => el("div", "", el("dt", "", label), el("dd", "", ...value));
  const rows = [row("Order total", rupees(d.total_paise), " ", cite(d.order_id))];
  if (d.outcome === "refund") {
    // The engine lists the rule that set the fee last.
    rows.push(row("Restocking fee", `${d.fee_percent}%, ${rupees(d.fee_paise)} `, ruleCite(d.winning.at(-1))));
    rows.push(row("Amount to refund", el("strong", "", rupees(d.amount_paise))));
  }
  return el("dl", "figures", ...rows);
}

function rules(d) {
  const list = (title, items) => items.length ? [
    el("h3", "", title),
    el("ul", "rules", ...items.map((rule) => el("li", "", `${rule.summary} `, ruleCite(rule)))),
  ] : [];
  return [...list("Rules applied", d.winning), ...list("Rules overridden", d.overridden)];
}

// --- Drawing the page from the state ---

function draw() {
  const scripted = state.provider === "scripted";
  byId("today").textContent = state.today;
  byId("provider").textContent = scripted ? "Scripted replies" : `Replies from ${state.provider === "groq" ? "Groq" : "Gemini"}`;
  byId("provider").className = scripted ? "badge warn" : "";
  byId("chaos").checked = state.chaos;
  drawWaiting();
  drawTicket();
  drawResult();
  drawEscalations();
  drawTables();
}

function drawTicket() {
  const { ticket } = state;
  const box = byId("messages");
  byId("ticket-title").textContent = ticket ? `Ticket ${ticket.id}` : "Pick a case, or write your own";
  byId("ticket-by").textContent = ticket ? `Raised by ${ticket.raised_by_name} (${ticket.raised_by})`
                                         : "This is your private copy. Shipping and payments are simulated.";
  if (box.dataset.ticket !== String(ticket?.id)) {
    box.replaceChildren();
    box.dataset.ticket = ticket?.id;
  }
  box.querySelector(".unsent")?.remove();
  // Add only what is new, so a screen reader doesn't hear the whole conversation again.
  const fresh = (ticket?.messages ?? []).slice(box.children.length);
  fresh.forEach((message) => addMessage(message.role, message.text));
  showStart(!ticket?.messages.length);
}

/** The example cards fill an empty chat. After that, the short row of examples takes over. */
function showStart(empty) {
  byId("start").hidden = !empty;
  byId("presets").hidden = empty;
}

function addMessage(role, text, extraClass = "") {
  showStart(false);
  const who = { user: state.ticket.raised_by_name, assistant: "OpsLedger", notice: "Status update" }[role];
  byId("messages").append(
    el("div", `message ${role} ${extraClass}`, el("span", "who", who), el("p", "", ...withCitations(text))));
  showLatest();
  if (extraClass) document.querySelector(".chat").scrollIntoView({ block: "nearest" }); // the cards above it just closed
}

function showLatest() {
  byId("messages").scrollTop = byId("messages").scrollHeight;
}

const isExpired = (approval) => new Date(approval.expires_at) < new Date();

/** The bar that brings the pop-up back while an approval is open. */
function drawWaiting() {
  const approval = state?.approval;
  byId("waiting").hidden = !approval;
  if (!approval) return;
  const what = `Refund of ${rupees(approval.decision.amount_paise)} for ${approval.order_id}`;
  byId("waiting-text").textContent = isExpired(approval)
    ? `${what} has expired. Ask for it again in the chat.`
    : `${what} is waiting for your approval until ${clock(approval.expires_at)}.`;
}

function drawResult() {
  if (!decision) {
    byId("result").replaceChildren(el("p", "muted", "The amount, the fee and the rules behind them appear here. Code decides them, not the AI."));
    return;
  }
  const parts = [badge(OUTCOMES[decision.outcome])];
  if (decision.outcome === "refund") {
    parts.push(el("p", "amount", rupees(decision.amount_paise)));
    // Past refunds in the seed have no approval either, so never match on "none".
    const refund = approvalId && state.refunds.find((r) => r.approval_id === approvalId);
    if (!approvalId) parts.push(el("p", "", "Checked only. No refund has been requested."));
    else if (refund) parts.push(timeline(refund));
    else if (state.approval?.id === approvalId) parts.push(el("p", "", "Waiting for your approval. Nothing has been paid."));
    else parts.push(el("p", "", "This approval is closed. Nothing was paid."));
  }
  byId("result").replaceChildren(...parts, el("p", "", decision.reason), figures(decision), ...rules(decision));
}

/** What the saved refund record shows, in order. It never guesses a step. */
function timeline(refund) {
  const { action, attempts, status, step } = refund;
  const past = ["Approved by you"];
  if (action === "cancel_and_refund") {
    const cancelled = attempts > 0 || !["created", "cancel_sent", "done"].includes(step);
    past.push(cancelled ? "Shipment cancelled" : "Shipment cancellation not confirmed");
  }
  for (let n = 1; n <= attempts; n += 1) past.push(n === 1 ? "Payment sent" : `Payment sent again with the same key (attempt ${n})`);
  const last = el("li", "", badge(STATUSES[status]), status === "succeeded" ? " Paid once." : ` ${refund.reason ?? ""}`);
  if (status === "unknown") last.append(...checkAgain(refund));
  return el("ol", "timeline", ...past.map((text) => el("li", "", text)), last);
}

/** The way out of an unknown refund, in the decision and in the escalations. */
function checkAgain(refund) {
  const button = el("button", "primary", "Check again");
  button.type = "button";
  button.setAttribute("aria-label", `Check again on the refund for ${refund.order_id}`);
  button.addEventListener("click", () => run("Asking the payment company…", () => api(`/api/refunds/${refund.id}/check`, {})));
  return [el("p", "muted", state.chaos ? "The simulated outage is still on. Switch Chaos Mode off, then check again."
    : "This asks for the payment status before anything is sent again."), button];
}

function drawEscalations() {
  const items = state.escalations.map((escalation) => {
    const refund = state.refunds.find((r) => r.id === escalation.refund_id);
    const item = el("li", "", el("p", "", ...(escalation.order_id ? [cite(escalation.order_id), " "] : []), escalation.reason));
    if (refund?.status === "unknown") item.append(badge(STATUSES.unknown), ...checkAgain(refund));
    return item;
  });
  byId("escalations").replaceChildren(...(items.length ? items : [el("li", "muted", "None open. Cases the agent can't settle come here for a person.")]));
}

function drawTables() {
  const row = (orderId, moneyColumn, cells) => {
    const line = el("tr", orderId === decision?.order_id ? "current" : "", ...cells.map((cell) => el("td", "", cell)));
    line.cells[moneyColumn].className = "money";
    return line;
  };
  byId("refunds").replaceChildren(...state.refunds.map((r) => row(r.order_id, 1, [
    r.order_id, rupees(r.amount_paise), badge(STATUSES[r.status]), ACTIONS[r.action], r.attempts,
    day(r.created_at), r.reason ?? ""])));
  byId("orders").replaceChildren(...state.orders.map((o) => row(o.id, 4, [
    o.id, pair(o.item, o.customer), day(o.placed_on), o.delivered_on ? day(o.delivered_on) : "Not delivered",
    rupees(o.total_paise), words(o.status), words(o.shipment_status)])));
}

// --- How the latest reply was made ---

const count = (value) => value.toLocaleString("en-US");

/** Indented JSON. Tool arguments arrive as the model wrote them, which may not be JSON at all. */
function pretty(value) {
  try {
    return JSON.stringify(typeof value === "string" ? JSON.parse(value) : value, null, 2);
  } catch {
    return value;
  }
}

const block = (title, value) => el("details", "", el("summary", "", title), el("pre", "", pretty(value)));

function scores(results) {
  const head = el("tr", "", el("th", "", "Section"), el("th", "money", "Score"));
  const rows = results.map((r) => el("tr", "", el("td", "", r.citation), el("td", "money", String(r.score))));
  return el("table", "", el("thead", "", head), el("tbody", "", ...rows));
}

function traceStep(step) {
  const time = step.duration_ms === null ? "not timed" : `${count(step.duration_ms)} ms`;
  const item = el("li", "", `${step.label} `, el("span", "muted", time));
  if (step.retry) item.append(" ", badge(["Retry", "warn"]));
  if (step.kind === "search") item.append(scores(step.data.results));
  else if (step.kind === "tool_call") item.append(block("Arguments", step.data.arguments), block("Result", step.data.result));
  else item.append(block("Details", step.data));
  return item;
}

function traceView({ steps, refunds, totals }) {
  const cost = totals.usd === null ? "price unknown" : `$${Number(totals.usd).toFixed(6)} at list price`;
  let times = "Reply time: no live model replies to time yet.";
  if (totals.timed_replies) {
    times = `Reply time over ${totals.timed_replies} timed replies: p50 ${count(totals.p50_ms)} ms, p95 ${count(totals.p95_ms)} ms.`;
    if (totals.timed_replies < 20) times += " With fewer than 20, p95 is just the slowest one.";
  }
  const list = (title, items) => items.length ? [el("h3", "", title), el("ol", "steps", ...items.map(traceStep))] : [];
  return [
    el("h3", "", "This ticket"),
    el("p", "", `Replies: ${totals.replies}. Model calls: ${totals.model_calls}. Tokens: ${count(totals.input_tokens)} in, `
      + `${count(totals.output_tokens)} out. Cost: ${cost}.`),
    el("p", "", times),
    ...list("This reply", steps),
    ...list("Refunds approved on this ticket", refunds),
  ];
}

/** Asked for again after every action, so payment retries appear after an approval. */
async function drawTrace() {
  const trace = turnId && await api(`/api/trace/${turnId}`).catch(() => null);
  byId("trace").hidden = !trace;
  if (trace) byId("trace-body").replaceChildren(...traceView(trace));
}

// --- Talking to the server ---

async function api(path, body) {
  const options = body && { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  const response = await fetch(path, options).catch(() => {
    throw new Error("Could not reach the server. It may be waking up. Try again in a minute.");
  });
  const data = await response.json().catch(() => ({})); // a crash or a proxy error page isn't JSON
  if (response.ok) return data;
  throw new Error(typeof data.detail === "string" ? data.detail : `The server could not do that (error ${response.status}).`);
}

function showNotice(text) {
  byId("notice").textContent = text;
  byId("notice").hidden = !text;
}

async function refresh() {
  const before = state?.approval;
  state = await api("/api/state");
  if (!state.ticket) forgetDecision(); // the demo was reset
  if (!decision && state.approval) { // after a page reload
    decision = state.approval.decision;
    approvalId = state.approval.id;
  }
  draw();
  await drawTrace();
  if (state.was_reset) {
    showNotice("The free host restarted, so your demo data was reset.");
  } else if (before && before.id !== state.approval?.id && !state.refunds.some((r) => r.approval_id === before.id)) {
    showNotice(`The earlier approval for ${before.order_id} is void. Nothing was refunded on it.`);
  }
}

function setBusy(label) {
  busy = Boolean(label);
  byId("working").textContent = label;
  document.querySelectorAll("button, #chaos").forEach((control) => { control.disabled = busy; });
  clearInterval(timer);
  byId("elapsed").textContent = "";
  const started = Date.now();
  if (busy) timer = setInterval(() => { byId("elapsed").textContent = `${Math.round((Date.now() - started) / 1000)} s`; }, 1000);
}

/** Every action goes through here: one at a time, then ask the server what is true now. */
async function run(label, action) {
  if (busy) return;
  const hadFocus = document.activeElement !== document.body;
  const openBefore = state?.approval?.id;
  showNotice("");
  setBusy(label);
  let problem = "";
  try {
    if (action && !state) await refresh(); // the first load failed
    await action?.();
  } catch (error) {
    problem = error.message;
  }
  try {
    await refresh();
  } catch (error) {
    problem ||= error.message;
  }
  setBusy("");
  if (problem && !state?.was_reset) showNotice(problem);
  showLatest(); // the bars under the chat may have changed its height
  // The clicked button may be gone after the redraw, so don't leave the keyboard user nowhere.
  if (hadFocus && document.activeElement === document.body) byId("messages").focus({ preventScroll: true });
  if (state?.approval && state.approval.id !== openBefore) openApproval();
}

// --- Tickets and chat ---

function forgetDecision() {
  decision = null;
  approvalId = null;
  turnId = null;
}

async function openTicket(body) {
  const ticket = await api("/api/tickets", body);
  forgetDecision();
  await refresh();
  return ticket;
}

async function sendMessage(text) {
  try {
    if (!state.ticket) await openTicket({ raised_by: "customer" });
    addMessage("user", text, "unsent"); // replaced by the saved copy on the next draw
    const result = await api("/api/chat", { ticket_id: state.ticket.id, text });
    turnId = result.turn_id;
    if (result.decision) {
      decision = result.decision;
      // A question about the same order opens no new approval, but the earlier one still stands.
      const earlier = state.approval?.order_id === decision.order_id ? state.approval.id : null;
      approvalId = result.approval?.id ?? earlier;
    }
  } catch (error) {
    byId("text").value = text; // so nothing has to be typed twice
    throw error;
  }
}

const THINKING = "Working on it. A reply can take 10 to 30 seconds.";

byId("composer").addEventListener("submit", (event) => {
  event.preventDefault();
  const text = byId("text").value.trim();
  if (!text || busy) return;
  byId("text").value = "";
  run(THINKING, () => sendMessage(text));
});
byId("text").addEventListener("keydown", (event) => {
  if (event.key !== "Enter" || event.shiftKey || event.isComposing) return;
  event.preventDefault();
  if (!busy) byId("composer").requestSubmit();
});
document.querySelectorAll("[data-preset]").forEach((button) => button.addEventListener("click", () =>
  run(THINKING, async () => {
    const ticket = await openTicket({ preset: button.dataset.preset });
    await sendMessage(ticket.subject);
  })));
document.querySelectorAll("[data-raised-by]").forEach((button) => button.addEventListener("click", async () => {
  await run("Opening a ticket…", () => openTicket({ raised_by: button.dataset.raisedBy }));
  byId("text").focus();
}));

// --- Approval pop-up. Closing it, by Escape or "Decide later", decides nothing ---

const dialog = byId("approval");

function openApproval() {
  const { decision: d, expires_at } = state.approval;
  const order = state.orders.find((o) => o.id === d.order_id);
  byId("approval-title").textContent = `Approve this refund for ${d.order_id}?`;
  byId("approval-body").replaceChildren(
    el("p", "amount", rupees(d.amount_paise)),
    el("p", "", ACTIONS[d.action], order ? `: ${order.item} for ${order.customer}` : ""),
    figures(d),
    el("h3", "", "What happens if you approve"),
    el("ol", "steps", ...d.steps.map((step) => el("li", "", step))),
    ...rules(d),
    el("h3", "", "Expiry"),
    el("p", "", isExpired(state.approval)
      ? "This approval has expired. Ask for the refund again in the chat."
      : `Expires at ${clock(expires_at)}. Changing the request in the chat also cancels it.`));
  dialog.showModal();
  byId("approval-title").focus(); // not a button, so a stray Enter decides nothing
}

async function decide(button, verb, label) {
  const { id } = state.approval;
  const idleText = button.textContent;
  button.textContent = label;
  await run(label, async () => {
    try {
      await api(`/api/approvals/${id}/${verb}`, {});
    } finally {
      state.approval = null; // the reply or the error explains it, so refresh() needn't
      button.textContent = idleText;
      dialog.close();
    }
  });
}

byId("approve").addEventListener("click", (event) => decide(event.target, "approve", "Approving…"));
byId("reject").addEventListener("click", (event) => decide(event.target, "reject", "Rejecting…"));
byId("later").addEventListener("click", () => dialog.close());
byId("review").addEventListener("click", openApproval);
dialog.addEventListener("cancel", (event) => { if (busy) event.preventDefault(); });
setInterval(drawWaiting, 15000); // notices when the approval expires

// --- Demo controls ---

byId("chaos").addEventListener("change", (event) => {
  const on = event.target.checked;
  run("Switching Chaos Mode…", () => api("/api/chaos", { on }));
});
byId("reset").addEventListener("click", () => run("Resetting…", async () => {
  await api("/api/reset", {});
  state.approval = null;
}));

run("Loading…");
