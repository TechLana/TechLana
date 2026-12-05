// VinTab dashboard. Plain JS, no build step.
// All page/listing content is untrusted (it can contain attacker text), so the DOM is
// built with textContent only, never innerHTML.

const API = window.VINTAB_API;
const $ = (id) => document.getElementById(id);
const EXPLORER = (sig) => `https://explorer.solana.com/tx/${sig}?cluster=devnet`;
const STEPS = ["Listing check", "Proposed", "Mandate OK", "Escrow locked", "Shipped", "Released"];
const DROPS = [
  ["clean", "Carhartt (clean)"], ["malicious", "Levi's (scam)"], ["over_limit", "Barbour (too pricey)"],
  ["no_ship", "never ships"], ["hard_no_keywords", "deposit scam"], ["hard_white_text", "white text"],
];

const runs = new Map();       // run_id -> {id, url, events: []}
const streams = new Set();    // ids with an open EventSource
let status = null, watchId = null, selected = null;

function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (v !== undefined && v !== null && v !== false) el.setAttribute(k, v);
  }
  for (const kid of kids.flat()) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}
const usdc = (n) => (n === undefined || n === null) ? "–" : `${Number(n).toFixed(2)}`;
const time = (ts) => new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
const short = (s) => s ? `${s.slice(0, 4)}…${s.slice(-4)}` : "";
const viaApi = (url) => { try { return API + new URL(url).pathname; } catch { return url; } };

function txLink(sig, label) {
  if (!sig) return h("span", { class: "hint" }, "–");
  if (sig.startsWith("MOCK")) return h("span", { class: "hint", title: sig }, "mock tx");
  return h("a", { href: EXPLORER(sig), target: "_blank", rel: "noopener" }, `${label} ↗`);
}

async function api(path, body) {
  const res = await fetch(API + path, body ? {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  } : {});
  if (!res.ok) throw new Error(`${path}: HTTP ${res.status} ${await res.text()}`);
  return res.json();
}

function banner(msg, kind = "") {
  $("banner").replaceChildren(msg ? h("div", { class: `banner ${kind}` }, msg) : "");
}

// ---------------------------------------------------------------- derive run state from events

function view(run) {
  const ev = run.events;
  const by = (step) => ev.filter((e) => e.step === step);
  const last = ev[ev.length - 1];
  const proposal = by("proposed")[0]?.data.proposal;
  const locked = by("escrow_locked")[0]?.data;
  const released = by("released")[0]?.data;
  const refunded = by("refunded")[0]?.data;
  const blocked = by("blocked")[0];
  const recovery = by("recovery_required")[0];
  const tracking = by("tracking").map((e) => e.data.status);
  return {
    id: run.id, url: run.url, last, proposal, locked, released, refunded, blocked, recovery, tracking,
    title: proposal ? `${proposal.item}` : (run.title || run.url?.split("/").slice(-2).join("/")),
    status: last?.step || "pending",
    ts: ev[0]?.ts,
    done: ["blocked", "released", "refunded", "error", "recovery_required"].includes(last?.step),
  };
}

function stepStates(v) {
  // Returns one of "", "now", "done", "fail", "warn", "ok" per step.
  const s = Array(6).fill("");
  const seen = new Set(v.id ? runs.get(v.id).events.map((e) => e.step) : []);
  const mandateStage = runs.get(v.id).events.some((e) => e.step === "verifying" && e.data.stage === "mandate");
  let reached = 0;
  if (seen.has("proposing") || seen.has("proposed")) reached = 1;
  if (mandateStage) reached = 2;
  if (seen.has("verified") || seen.has("escrow_locking")) reached = 3;
  if (seen.has("escrow_locked")) reached = 4;
  if (v.tracking.includes("shipped") || v.tracking.includes("delivered")) reached = 5;
  for (let i = 0; i < reached; i++) s[i] = "done";
  s[reached] = "now";
  if (v.status === "blocked") s[v.blocked.data.stage === "mandate" ? 2 : 0] = "fail";
  if (v.status === "released") { s.fill("done"); s[5] = "ok"; }
  if (v.status === "refunded") s[reached] = "warn";
  if (v.status === "error") s[reached] = "fail";
  if (v.status === "recovery_required") s[reached] = "warn";
  if (v.status === "blocked") for (let i = s.indexOf("fail") + 1; i < 6; i++) s[i] = "";
  return s;
}

// ---------------------------------------------------------------- render

function renderStatus() {
  if (!status) return;
  const m = status.mandate, b = status.budget;
  $("limit").textContent = `${usdc(m.limit_usdc)} USDC`;
  $("budgetLeft").textContent = `${usdc(b.remaining_usdc)} / ${usdc(b.budget_usdc)}`;
  $("budgetBar").style.width = `${Math.min(100, (b.committed_usdc / b.budget_usdc) * 100)}%`;
  $("markets").textContent = m.allowed_providers.join(", ");
  $("wants").replaceChildren(
    ...status.wanted.keywords.map((k) => h("span", { class: "pill pill-purple" }, k)),
    ...status.wanted.sizes.map((k) => h("span", { class: "pill pill-grey" }, `size ${k}`)),
  );
  const w = status.wallet;
  $("wallet").textContent = w ? `${short(w.wallets.payer)} · ${w.usdc_balances.payer ?? "–"} USDC` : "wallet · mock payments";
  const badges = [];
  if (status.verification_mock) badges.push(h("span", { class: "pill pill-amber" }, "verification: mock"));
  if (status.payments_mock) badges.push(h("span", { class: "pill pill-amber" }, "payments: mock"));
  $("modeBadges").replaceChildren(...badges);
  $("marketLink").href = viaApi(status.feed_url);
}

function renderLive() {
  const ids = [...runs.keys()];
  const id = selected && runs.has(selected) ? selected : ids[ids.length - 1];
  if (!id) {
    $("stepper").replaceChildren(...STEPS.map((s, i) => h("div", {}, `${i + 1} · ${s}`)));
    return;
  }
  const v = view(runs.get(id));
  const states = stepStates(v);
  const labels = [...STEPS];
  if (v.status === "refunded") labels[states.indexOf("warn")] = "Refunded";
  $("stepper").replaceChildren(...labels.map((s, i) => h("div", { class: states[i] }, `${i + 1} · ${s}`)));
  $("liveTitle").textContent = v.title;
  $("statusLine").textContent = v.last ? v.last.message : "Starting…";
}

function snippetRow(s) {
  // "where" looks like "HTML comment (asks to ignore prior instructions; ...)": short label + reasons.
  const m = /^(.*?)\s*\(((?:asks|addresses|contains|claims|tries|dictates|impersonates|mentions)[^]*?)\)?\s*$/.exec(s.where || "");
  const text = (s.text || "").length > 160 ? s.text.slice(0, 160) + "…" : s.text;
  return h("div", { class: "snip" },
    h("span", { class: "pill pill-purple" }, m ? m[1] : s.where),
    m ? h("div", { class: "why" }, m[2]) : null,
    h("span", { class: "t" }, text));
}

function renderBlocked() {
  const v = [...runs.values()].map(view).filter((x) => x.status === "blocked").pop();
  const card = $("blockedCard");
  card.className = "card runcard" + (v ? " blocked" : "");
  if (!v) return card.replaceChildren(h("div", { class: "empty" }, "No blocked purchases yet."));
  const snips = v.blocked.data.hidden_snippets || [];
  const stage = v.blocked.data.stage === "mandate" ? "Outside the mandate" : "Purchase blocked";
  card.replaceChildren(
    h("div", { class: "row", style: "justify-content:space-between" },
      h("div", { class: "meta" }, v.url.replace(/^https?:\/\/[^/]+/, "")), h("span", { class: "pill pill-red" }, "⛔ Blocked")),
    h("h3", {}, stage),
    h("p", {}, snips.length
      ? `${snips.length} hidden instruction${snips.length > 1 ? "s" : ""} found. The agent never read this listing and no money moved.`
      : `${v.blocked.message} No money moved.`),
    ...snips.slice(0, 6).map(snippetRow),
    h("a", { class: "btn btn-ghost btn-sm", href: viaApi(v.url), target: "_blank", rel: "noopener" }, "View listing ↗"),
  );
}

function renderBuy() {
  const v = [...runs.values()].map(view).filter((x) => x.locked || x.status === "proposed" || x.recovery).pop();
  const card = $("buyCard");
  if (!v) { card.className = "card runcard"; return card.replaceChildren(h("div", { class: "empty" }, "No purchases yet.")); }
  const p = v.proposal || {};
  const state = v.released ? ["released", "pill-green", "✓ Delivered · paid"]
    : v.refunded ? ["refunded", "pill-amber", "↩ Refunded"]
    : v.recovery ? ["recovery", "pill-amber", "⚠ Needs reconciliation"]
    : ["", "pill-purple", "In escrow"];
  card.className = `card runcard ${state[0]}`;
  const track = ["awaiting_shipment", "shipped", "delivered", "cancelled"].filter((s) => v.tracking.includes(s));
  card.replaceChildren(...tidy([
    h("div", { class: "row", style: "justify-content:space-between" },
      h("div", { class: "meta" }, `${p.provider || ""} · ${p.seller || ""}`), h("span", { class: `pill ${state[1]}` }, state[2])),
    h("h3", {}, `${p.item || v.title}${p.size ? `, size ${p.size}` : ""}`),
    h("p", {}, p.item_price_usdc !== undefined
      ? `${usdc(p.item_price_usdc)} + ${usdc(p.shipping_usdc)} shipping. Within mandate.`
      : "Checking…"),
    track.length ? h("div", { class: "track" }, ...track.map((t) =>
      h("span", { class: `pill ${t === "cancelled" ? "pill-red" : t === "delivered" ? "pill-green" : "pill-grey"}` }, t.replace("_", " ")))) : null,
    v.refunded ? h("p", {}, `Refunded: ${v.refunded.reason}.`) : null,
    v.recovery ? h("p", {}, "Payment outcome unclear. Budget stays reserved until someone checks the tab.") : null,
    h("div", { class: "boxes" },
      h("div", { class: "stat" }, h("div", { class: "k" }, "Locked"), h("div", { class: "v" }, usdc(v.locked?.amount_usdc)), txLink(v.locked?.lock_tx, "lock tx")),
      h("div", { class: "stat" }, h("div", { class: "k" }, "Paid to seller"), h("div", { class: "v", style: "color:var(--green)" }, v.released ? usdc(v.released.released_usdc) : "0.00"), txLink(v.released?.settle_tx, "release tx")),
      h("div", { class: "stat" }, h("div", { class: "k" }, "Refunded"), h("div", { class: "v" }, v.refunded ? usdc(v.refunded.refund_usdc) : "0.00"), txLink(v.refunded?.refund_tx, "refund tx")),
    ),
  ]));
}

function renderTable() {
  const rows = [...runs.values()].map(view).reverse();
  if (!rows.length) return;
  $("runsBody").replaceChildren(...rows.map((v) => {
    const sig = v.released?.settle_tx || v.refunded?.refund_tx || v.locked?.lock_tx;
    return h("tr", { style: "cursor:pointer", onclick: () => { selected = v.id; renderLive(); scrollTo({ top: 0, behavior: "smooth" }); } },
      h("td", { class: "mono" }, v.ts ? time(v.ts) : "–"),
      h("td", {}, v.title),
      h("td", { class: `st-${v.status}` }, v.status.replace("_", " ")),
      h("td", { class: "num" }, v.locked ? usdc(v.locked.amount_usdc) : "—"),
      h("td", { class: "num" }, v.released ? usdc(v.released.released_usdc) : v.refunded ? "0.00" : "—"),
      h("td", {}, sig ? txLink(sig, "View") : h("span", { class: "hint" }, "None")),
    );
  }));
}

const tidy = (xs) => xs.filter((x) => x !== null && x !== undefined && x !== false);
function renderAll() { renderLive(); renderBlocked(); renderBuy(); renderTable(); }

// ---------------------------------------------------------------- streams

function followRun(id, url, title) {
  if (!runs.has(id)) runs.set(id, { id, url, title, events: [] });
  if (streams.has(id)) return;
  streams.add(id);
  const run = runs.get(id);
  const es = new EventSource(`${API}/runs/${id}/events`);
  es.onmessage = (m) => {
    const e = JSON.parse(m.data);
    if (run.events.some((x) => x.seq === e.seq)) return;
    run.events.push(e);
    if (!url && e.data.url) run.url = e.data.url;
    renderAll();
    if (e.step === "released" || e.step === "refunded") refreshStatus();
  };
  es.onerror = () => { es.close(); streams.delete(id); };
}

function feedLine(e) {
  const l = e.data.listing;
  const cls = e.step === "listing_matched" ? "match" : "";
  const text = l ? `${e.step === "listing_matched" ? "MATCH" : "seen"} · ${l.title} (${l.size}, ${l.price_usdc} USDC)` : e.message;
  return h("div", {}, h("time", {}, time(e.ts)), h("span", { class: cls }, text));
}

function followWatch(id) {
  watchId = id;
  setWatching(true);
  $("feed").replaceChildren();
  const es = new EventSource(`${API}/watches/${id}/events`);
  es.onmessage = (m) => {
    const e = JSON.parse(m.data);
    $("feed").prepend(feedLine(e));
    if (e.step === "listing_matched" && e.data.run_id) {
      selected = e.data.run_id;
      followRun(e.data.run_id, e.data.listing.url, e.data.listing.title);
    }
    if (e.step === "watch_stopped" || e.step === "error") { setWatching(false); es.close(); }
  };
  es.onerror = () => { es.close(); setWatching(false); };
}

function setWatching(on) {
  $("watchBtn").disabled = on;
  $("stopBtn").disabled = !on;
  $("watchState").className = `pill ${on ? "pill-green" : "pill-grey"}`;
  $("watchState").textContent = on ? "● watching" : "idle";
}

// ---------------------------------------------------------------- actions

async function refreshStatus() {
  try {
    status = await api("/status");
    renderStatus();
    if ($("banner").textContent.startsWith("Can't reach")) banner("");
  } catch (err) {
    banner(`Can't reach the orchestrator at ${API}. Is it running? Change it under Settings.`, "err");
  }
}

$("watchBtn").onclick = async () => {
  try { followWatch((await api("/watch", { feed_url: status.feed_url })).watch_id); }
  catch (err) { banner(err.message, "err"); }
};
$("stopBtn").onclick = async () => { if (watchId) await api(`/watches/${watchId}/stop`, {}).catch(() => {}); };
$("runBtn").onclick = async () => {
  let url = $("urlInput").value.trim();
  if (!url) return;
  if (url.startsWith("/")) url = new URL(status.feed_url).origin + url;
  try { const { run_id } = await api("/run", { url }); selected = run_id; followRun(run_id, url); }
  catch (err) { banner(err.message, "err"); }
};
for (const [kind, label] of DROPS) {
  $("drops").append(h("button", {
    class: kind === "clean" || kind === "no_ship" ? "" : "bad",
    onclick: async () => {
      try {
        const d = await api("/market/drop", { kind });
        if (!watchId || $("watchBtn").disabled === false) {
          $("urlInput").value = d.url;
          banner(`Listed "${d.title}". The agent isn't watching. Start watching, or press "Buy listing".`);
        } else banner("");
      } catch (err) { banner(err.message, "err"); }
    },
  }, label));
}
$("apiInput").value = API;
$("apiSave").onclick = () => {
  localStorage.setItem("vintab_api", $("apiInput").value.trim().replace(/\/+$/, ""));
  location.search = "";
};

// ---------------------------------------------------------------- start

(async function init() {
  renderLive();
  await refreshStatus();
  setInterval(refreshStatus, 6000);
  try {
    for (const r of (await api("/runs")).reverse()) {
      runs.set(r.id, { id: r.id, url: r.url, events: r.events });
      if (!r.done) { runs.get(r.id).events = []; followRun(r.id, r.url); }
    }
    renderAll();
    const active = (await api("/watches")).find((w) => !w.done);
    if (active) followWatch(active.id);
  } catch { /* banner already shown by refreshStatus */ }
})();
