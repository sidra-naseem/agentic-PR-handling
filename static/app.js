const $ = id => document.getElementById(id);
const failText = (status, data) => ({
  400: data.error || "Check the values and try again.",
  403: "You are not allowed to do that.",
  404: "That customer or route was not found.",
  429: "Too many changes in a short time. Wait a minute and try again.",
})[status] || (status >= 500 ? "The server could not complete this. Try again." : `Request failed (${status}).`);

const api = (url, method = "GET", body) =>
  fetch("/api/" + url, { method, headers: { "Content-Type": "application/json" }, body: body && JSON.stringify(body) }).then(async r => {
    if (r.status === 401 && url !== "login") { showLogin(); throw new Error("login required"); }
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(failText(r.status, data));
    return data;
  });
const say = (text, isError = false) => { $("status").textContent = text; $("status").className = isError ? "error" : ""; };
let cols = [], rows = [], filters = {};
const cid = () => $("customer").value;
const ver = () => $("version").value;
const esc = s => String(s).replace(/[&<>"']/g, ch => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch]);
const opts = (el, items, val, txt) => el.innerHTML = items.map(i => `<option value="${esc(val(i))}">${esc(txt(i))}</option>`).join("");

function show(id) {
  $("view").hidden = id !== "view";
  $("mgmt").hidden = id !== "mgmt";
  loadCustomers();
}

async function loadCustomers() {
  const list = await api("customers");
  if (!list.length) $("table").textContent = "No customers available for this account.";
  const keep = cid();
  opts($("customer"), list, c => c.CustomerID, c => c.CustomerCache);
  if (keep) $("customer").value = keep;
  $("customerList").innerHTML = list.map(c => `<li>${esc(c.CustomerCache)}
    <button data-act="rename" data-id="${esc(c.CustomerID)}">Rename</button>
    <button data-act="delete" data-id="${esc(c.CustomerID)}">Delete</button></li>`).join("");
  loadRoutes();
}

async function loadRoutes() {
  if (!cid()) return;
  rows = await api(`routes?customer_id=${encodeURIComponent(cid())}&version=${encodeURIComponent(ver())}`);
  $("export").href = `/api/export?customer_id=${encodeURIComponent(cid())}&version=${encodeURIComponent(ver())}`;
  drawTable();
}

function drawTable() {
  const head = cols.map(c => `<th>${esc(c)}<br><input data-col="${esc(c)}" value="${esc(filters[c] || "")}" placeholder="Search..."></th>`).join("");
  const match = r => cols.every(c => String(r[c]).toLowerCase().includes((filters[c] || "").toLowerCase()));
  const body = rows.filter(match).map(r => `<tr>
    <td><input type="checkbox" class="pick" value="${r.RouteID}"></td>
    <td><button data-act="edit" data-id="${esc(r.RouteID)}">✎</button> <button data-act="remove" data-id="${esc(r.RouteID)}">🗑</button></td>
    ${cols.map(c => `<td>${esc(r[c])}</td>`).join("")}</tr>`).join("");
  $("table").innerHTML = `<thead><tr><th></th><th>Edit/Delete</th>${head}</tr></thead><tbody>${body}</tbody>`;
}

$("table").addEventListener("change", e => {
  if (!e.target.dataset.col) return;
  filters[e.target.dataset.col] = e.target.value;
  drawTable();
});

function openForm(route) {
  const r = route || {};
  const field = c => `<label>${esc(c)}<input name="${esc(c)}" value="${esc(r[c] ?? "")}"></label>`;
  $("routeForm").innerHTML = cols.map(field).join("") +
    `<div class="actions"><button value="cancel">Cancel</button><button value="save">Save</button></div>`;
  $("formError").textContent = "";
  $("routeForm").onsubmit = async e => {
    if (e.submitter.value !== "save") return;
    e.preventDefault();
    const save = e.submitter;
    const data = Object.fromEntries(new FormData($("routeForm")));
    save.disabled = true;
    $("formError").textContent = "Saving...";
    try {
      if (route) await api("routes/" + route.RouteID, "PUT", data);
      else await api("routes", "POST", { ...data, CustomerID: +cid(), SourceSet: ver() });
      $("dialog").close();
      say(route ? "Route saved." : "Route added.");
      loadRoutes();
    } catch (err) {
      $("formError").textContent = err.message;
    }
    save.disabled = false;
  };
  $("dialog").showModal();
}

const editRoute = id => openForm(rows.find(r => r.RouteID === id));
const deleteRoute = async id => {
  if (!confirm("Delete this route?")) return;
  try { await api("routes/" + id, "DELETE"); say("Route deleted."); loadRoutes(); } catch (err) { say(err.message, true); }
};

$("add").onclick = () => openForm();
$("customer").onchange = $("version").onchange = loadRoutes;
$("bulkDelete").onclick = async () => {
  const ids = [...document.querySelectorAll(".pick:checked")].map(c => +c.value);
  if (!ids.length || !confirm(`Delete ${ids.length} routes?`)) return;
  try { await api("routes/bulk_delete", "POST", { ids }); say(`${ids.length} routes deleted.`); loadRoutes(); } catch (err) { say(err.message, true); }
};

$("newCustomer").onsubmit = async e => {
  e.preventDefault();
  await api("customers", "POST", { name: e.target.name.value });
  e.target.reset();
  loadCustomers();
};
const renameCustomer = async id => {
  const name = prompt("New name:");
  if (name) { await api("customers/" + id, "PUT", { name }); loadCustomers(); }
};
const deleteCustomer = async id => confirm("Delete customer and all its routes?") && (await api("customers/" + id, "DELETE"), loadCustomers());

function showLogin() {
  document.querySelector("nav").hidden = true;
  $("view").hidden = $("mgmt").hidden = true;
  $("login").hidden = false;
}

$("loginForm").onsubmit = async e => {
  e.preventDefault();
  const f = e.target;
  $("loginButton").disabled = true;
  $("loginError").textContent = "Signing in...";
  try {
    const r = await fetch("/api/login", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email: f.email.value, password: f.password.value }) });
    if (r.ok) return location.reload();
    $("loginError").textContent = r.status === 401 ? "Invalid email or password." : "Could not sign in. Try again.";
  } catch (err) {
    $("loginError").textContent = "Could not sign in. Try again.";
  }
  f.password.value = "";
  $("loginButton").disabled = false;
};

// Inline handlers are banned by the CSP: buttons carry data-show or data-act and are handled here.
const ACTIONS = { rename: renameCustomer, delete: deleteCustomer, edit: editRoute, remove: deleteRoute };
document.addEventListener("click", e => {
  const b = e.target.closest("[data-show], [data-act]");
  if (!b) return;
  if (b.dataset.show) show(b.dataset.show);
  else ACTIONS[b.dataset.act]?.(Number(b.dataset.id));
});

$("logout").onclick = async () => { await fetch("/api/logout", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }); location.reload(); };

async function start(me) {
  document.querySelector("nav").hidden = false;
  $("view").hidden = false;
  $("who").textContent = me.email;
  $("mgmtTab").hidden = !me.isAdmin;
  cols = await api("columns");
  const versions = await api("versions");
  opts($("version"), versions, v => v, v => v);
  $("version").value = versions.includes("updated") ? "updated" : versions[0];
  loadCustomers();
}

fetch("/api/me").then(r => r.ok ? r.json().then(start) : showLogin());
