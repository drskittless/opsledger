"use strict";

const byId = (id) => document.getElementById(id);
const rupees = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", minimumFractionDigits: 0 });

async function api(path, body) {
  const options = body && {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  };
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "That request was not valid.");
  return data;
}

function showNotice(text) {
  byId("notice").textContent = text;
  byId("notice").hidden = !text;
}

function draw(state) {
  byId("today").textContent = state.today;
  byId("provider").textContent = state.provider === "scripted" ? "scripted replies" : state.provider;
  byId("chaos").checked = state.chaos;
  byId("orders").replaceChildren(...state.orders.map((order) => {
    const row = document.createElement("tr");
    const cells = [order.id, order.customer, order.item, order.placed_on, order.delivered_on ?? "-",
                   rupees.format(order.total_paise / 100),
                   order.status === "open" ? order.shipment_status.replace("_", " ") : order.status];
    cells.forEach((text, index) => {
      const cell = document.createElement("td");
      cell.textContent = text; // never innerHTML: this text comes from outsiders
      if (index === 5) cell.className = "money";
      row.append(cell);
    });
    return row;
  }));
}

async function refresh() {
  const state = await api("/api/state");
  draw(state);
  if (state.was_reset) showNotice("The free host restarted, so your demo data was reset.");
}

async function run(action) {
  try {
    showNotice("");
    await action();
    await refresh();
  } catch (error) {
    showNotice(error.message);
  }
}

byId("reset").addEventListener("click", () => run(async () => {
  await api("/api/reset", {});
  showNotice("Fresh copy ready.");
}));
byId("chaos").addEventListener("change", (event) => run(() => api("/api/chaos", { on: event.target.checked })));
run(async () => {});
