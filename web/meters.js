// Meters view: every device on one grid of cards, each with a meter per channel.
//
// A card has the device's colour across the top, its inputs and outputs as vertical
// meters (green, yellow from -6 dBFS, red at clip) with the channel numbers under them,
// and a footer counting the channels with signal and any clips. The cards wrap to fill
// the window, so a wide screen shows more of them side by side. Only reads: nothing is
// sent to the devices.
//
// Details open on a click, never on hover: click a meter for that channel (its name,
// level, where it comes from or goes to, and its level history); click a card's header
// for the device, with a way to show it on the diagram.

import { mountHistory, closeHistory } from "./history.js";

const FLOOR_DB = -60;      // the bottom of the meter; quieter shows as empty
const SIGNAL_DB = -60;     // at or above this counts as signal (as on the diagram)
const PEAK_HOLD_MS = 1500;
const SIZES = { s: { w: 5, h: 40, per: 32 }, m: { w: 8, h: 60, per: 24 }, l: { w: 12, h: 90, per: 16 } };

let o = null;              // hooks from app.js
const prefs = { size: load("dv.meters.size", "m"), order: load("dv.meters.order", "name"), peak: load("dv.meters.peak", true) };
let cards = new Map();     // device name -> { el, bars: [{ fill, peak, led, side, ch }], foot, key }
let builtKey = "";
let pop = null;            // the open click card: { kind, device, side?, ch?, at }
const peaks = new Map();   // "dev|side|ch" -> { db, t }

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
function load(k, d) { try { const v = localStorage.getItem(k); return v == null ? d : JSON.parse(v); } catch { return d; } }
function save(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* storage unavailable */ } }
const natural = (a, b) => a.localeCompare(b, undefined, { numeric: true, sensitivity: "base" });

export function initMeters(hooks) {
  o = hooks;
  const bar = $("meters-bar");
  bar.querySelectorAll("[data-size]").forEach((b) => (b.onclick = () => { prefs.size = b.dataset.size; save("dv.meters.size", prefs.size); renderMeters(true); }));
  $("meters-order").onchange = (e) => { prefs.order = e.target.value; save("dv.meters.order", prefs.order); renderMeters(true); };
  $("meters-peak").onclick = () => { prefs.peak = !prefs.peak; save("dv.meters.peak", prefs.peak); peaks.clear(); syncBar(); updateMeters(); };
  $("meters-grid").addEventListener("click", onClick);
  $("meters").addEventListener("scroll", () => closePop());
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && pop) closePop(); });
  syncBar();
}

function syncBar() {
  document.querySelectorAll("#meters-bar [data-size]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.size === prefs.size)));
  $("meters-order").value = prefs.order;
  $("meters-peak").setAttribute("aria-pressed", String(prefs.peak));
}

// The cards are rebuilt only when the devices, their channels, colours or the size change;
// levels are written into the existing meters several times a second (updateMeters).
export function renderMeters(force = false) {
  if (!o || $("meters").hidden) return;
  const model = o.getModel();
  const grid = $("meters-grid");
  syncBar();
  if (!model) { grid.innerHTML = ""; builtKey = ""; return; }
  // By name, or in the order they stand on the diagram (top to bottom, then left to right),
  // so arranging the diagram arranges the grid too.
  let devices = [...model.devices].sort((a, b) => natural(a.name, b.name));
  if (prefs.order === "diagram") {
    const at = o.getDiagramOrder();
    devices.sort((a, b) => (at.get(a.name) ?? 1e9) - (at.get(b.name) ?? 1e9));
  }
  const key = JSON.stringify([prefs.size, prefs.order, devices.map((d) => [d.name, d.online !== false, d.model, d.tx.length, d.rx.length, o.getColor(d.name)])]);
  if (!force && key === builtKey) { updateMeters(); return; }
  builtKey = key;
  cards = new Map();
  grid.innerHTML = "";
  grid.dataset.size = prefs.size;
  const sz = SIZES[prefs.size] || SIZES.m;
  grid.style.setProperty("--bar-w", sz.w + "px");
  grid.style.setProperty("--bar-h", sz.h + "px");

  for (const d of devices) grid.appendChild(buildCard(d, sz));
  $("meters-empty").hidden = devices.length > 0;
  updateMeters();
  if (pop) placePop();
}

function buildCard(d, sz) {
  const color = o.getColor(d.name) || "#888";
  const card = document.createElement("article");
  card.className = "mg-card" + (d.online === false ? " offline" : "");
  card.dataset.device = d.name;
  card.style.setProperty("--dev", color);
  card.innerHTML = `<button class="mg-head" data-act="device" title="Device details">
      <span class="mg-name">${esc(d.name)}</span><span class="mg-model">${esc(d.model || "")}</span>
    </button><div class="mg-body"></div><div class="mg-foot"></div>`;
  const body = card.querySelector(".mg-body");
  const bars = [];
  const side = (label, chans, s) => {
    if (!chans.length) return;
    const g = document.createElement("div");
    g.className = "mg-side";
    g.innerHTML = `<div class="mg-label">${label}</div>`;
    for (let i = 0; i < chans.length; i += sz.per) {
      const row = document.createElement("div");
      row.className = "mg-row";
      for (const c of chans.slice(i, i + sz.per)) {
        const m = document.createElement("button");
        m.className = "mg-m";
        m.dataset.act = "chan";
        m.dataset.side = s;
        m.dataset.ch = c.id;
        m.setAttribute("aria-label", `${label} ${c.id} ${c.name}`);
        // Number every channel when there's room, otherwise the 1st and every 4th.
        const room = sz.w >= 12 ? c.id < 100 : sz.w >= 8 ? c.id < 10 : false;
        const num = room || c.id === 1 || c.id % 4 === 0 ? c.id : "";
        m.innerHTML = `<span class="mg-led"></span><span class="mg-track"><span class="mg-fill"></span><span class="mg-peak"></span></span><span class="mg-num">${num}</span>`;
        row.appendChild(m);
        bars.push({ el: m, fill: m.querySelector(".mg-fill"), peak: m.querySelector(".mg-peak"), led: m.querySelector(".mg-led"), side: s, ch: c.id });
      }
      g.appendChild(row);
    }
    body.appendChild(g);
  };
  side("In", d.rx, "rx");
  side("Out", d.tx, "tx");
  if (!d.rx.length && !d.tx.length) body.innerHTML = `<div class="mg-none muted">No audio channels</div>`;
  cards.set(d.name, { el: card, bars, foot: card.querySelector(".mg-foot"), key: "" });
  return card;
}

const pct = (db) => (db == null || db < FLOOR_DB ? 0 : Math.min(100, ((db - FLOOR_DB) / -FLOOR_DB) * 100));

// Write the latest levels into the meters. Called each time levels arrive.
export function updateMeters() {
  if (!o || $("meters").hidden || !cards.size) return;
  const levels = o.getLevels();
  const now = performance.now();
  for (const [name, c] of cards) {
    const lv = levels?.[name];
    const known = !!lv && !lv.stale;
    let onIn = 0, onOut = 0;
    for (const b of c.bars) {
      const db = known ? lv[b.side]?.[b.ch - 1] : undefined;
      const p = pct(db);
      b.fill.style.height = p + "%";
      const cls = db === undefined ? " unknown" : db == null || db < SIGNAL_DB ? "" : db >= -0.5 ? " clip" : db >= -6 ? " hot" : " on";
      if (b.cls !== cls) { b.cls = cls; b.el.className = "mg-m" + cls; }
      if (cls === " on" || cls === " hot" || cls === " clip") b.side === "rx" ? onIn++ : onOut++;
      // Peak hold: the loudest level of the last moment, as a thin line.
      if (prefs.peak) {
        const k = name + "|" + b.side + "|" + b.ch;
        let pk = peaks.get(k);
        if (db != null && (!pk || db >= pk.db || now - pk.t > PEAK_HOLD_MS)) { pk = { db, t: now }; peaks.set(k, pk); }
        else if (pk && now - pk.t > PEAK_HOLD_MS) { peaks.delete(k); pk = null; }
        const pp = pk ? pct(pk.db) : 0;
        b.peak.style.bottom = pp + "%";
        b.peak.hidden = pp <= 0;
      } else b.peak.hidden = true;
      b.led.classList.toggle("on", !!o.getClip(name, b.side, b.ch));
    }
    const d = o.getModel()?.devices.find((x) => x.name === name);
    const clips = o.clipCount(name, "rx") + o.clipCount(name, "tx");
    const parts = [];
    if (d?.online === false) parts.push(`<span class="mg-off">Offline</span>`);
    else if (!levels) parts.push(`<span class="muted">Levels off</span>`);
    else if (!known) parts.push(`<span class="muted">No reading</span>`);
    else {
      if (d?.rx.length) parts.push(`<span class="${onIn ? "mg-ok" : "muted"}">${onIn}/${d.rx.length} in</span>`);
      if (d?.tx.length) parts.push(`<span class="${onOut ? "mg-ok" : "muted"}">${onOut}/${d.tx.length} out</span>`);
    }
    const foot = parts.join(`<span class="muted"> · </span>`) + (clips ? `<span class="mg-clips">${clips} clipped</span>` : "");
    if (foot !== c.key) { c.key = foot; c.foot.innerHTML = foot; }
  }
  if (pop?.kind === "chan") fillChanLevel();
}

// ---------- click cards ----------
function onClick(e) {
  const t = e.target.closest("[data-act]");
  if (!t) return;
  const card = t.closest(".mg-card");
  const device = card?.dataset.device;
  if (!device) return;
  const at = t.getBoundingClientRect();
  if (t.dataset.act === "device") openPop({ kind: "device", device, at });
  else openPop({ kind: "chan", device, side: t.dataset.side, ch: +t.dataset.ch, at });
}

function openPop(p) {
  if (pop && pop.kind === p.kind && pop.device === p.device && pop.side === p.side && pop.ch === p.ch) return closePop();
  pop = p;
  const box = $("meter-pop");
  const model = o.getModel();
  const d = model?.devices.find((x) => x.name === p.device);
  if (!d) return closePop();
  document.querySelectorAll(".mg-m.sel, .mg-card.sel").forEach((x) => x.classList.remove("sel"));
  const card = cards.get(p.device);
  let html = `<button class="close" aria-label="Close">×</button>`;
  if (p.kind === "device") {
    card?.el.classList.add("sel");
    const routes = o.getRoutes();
    const from = new Set(routes.filter((r) => r.dstDevice === d.name && !r.missing).map((r) => r.srcDevice));
    const to = new Set(routes.filter((r) => r.srcDevice === d.name).map((r) => r.dstDevice));
    const ip = d.info?.ip || d.ip;
    html += `<b>${esc(d.name)}</b>${d.model ? `<br><span class="muted">${esc([d.manufacturer, d.model].filter(Boolean).join(" "))}</span>` : ""}
      <div class="mg-pop-rows">
        ${ip ? `<div><span class="muted">IP</span> ${esc(ip)}</div>` : ""}
        <div><span class="muted">Channels</span> ${d.rx.length} in · ${d.tx.length} out</div>
        ${d.sampleRate ? `<div><span class="muted">Sample rate</span> ${d.sampleRate / 1000} kHz</div>` : ""}
        <div><span class="muted">Receives from</span> ${from.size ? [...from].sort(natural).map(esc).join(", ") : "nothing"}</div>
        <div><span class="muted">Sends to</span> ${to.size ? [...to].sort(natural).map(esc).join(", ") : "nothing"}</div>
      </div>
      <button class="mg-show">Show on diagram</button>`;
  } else {
    const bar = card?.bars.find((b) => b.side === p.side && b.ch === p.ch);
    bar?.el.classList.add("sel");
    const chan = (p.side === "rx" ? d.rx : d.tx).find((c) => c.id === p.ch);
    const routes = o.getRoutes();
    let where;
    if (p.side === "rx") {
      const r = routes.find((x) => x.dstDevice === d.name && x.dstChannel === p.ch);
      where = !r ? `<span class="muted">Not patched</span>`
        : `<span class="muted">From</span> ${esc(r.srcDevice)} · ${esc(r.srcChannelName || r.srcChannel || "?")}${r.missing ? ` <span class="mg-off">(not found)</span>` : ""}${r.failed ? ` <span class="mg-off">(failed)</span>` : ""}`;
    } else {
      const rs = routes.filter((x) => x.srcDevice === d.name && x.srcChannel === p.ch);
      where = !rs.length ? `<span class="muted">Not sent anywhere</span>`
        : `<span class="muted">To</span> ` + rs.map((r) => `${esc(r.dstDevice)} in ${r.dstChannel}`).join(", ");
    }
    html += `<b>${esc(d.name)}</b> · ${p.side === "rx" ? "In" : "Out"} ${p.ch}${chan?.name && chan.name !== String(p.ch) ? ` <span class="muted">“${esc(chan.name)}”</span>` : ""}
      <div class="mg-pop-rows"><div class="mg-pop-level"></div><div>${where}</div><div class="mg-pop-clip"></div></div>
      <div class="hist-slot"></div>`;
  }
  box.innerHTML = html;
  box.hidden = false;
  box.querySelector(".close").onclick = closePop;
  const show = box.querySelector(".mg-show");
  if (show) show.onclick = () => { const n = p.device; closePop(); o.onShowDevice(n); };
  if (p.kind === "chan") {
    fillChanLevel();
    mountHistory(box.querySelector(".hist-slot"), [{ device: p.device, side: p.side, ch: p.ch, label: p.side === "rx" ? "received" : "sent" }], placePop);
  } else closeHistory();
  placePop();
}

function fillChanLevel() {
  const box = $("meter-pop");
  const l = box.querySelector(".mg-pop-level");
  if (!l || !pop) return;
  const lv = o.getLevels()?.[pop.device];
  const db = lv && !lv.stale ? lv[pop.side]?.[pop.ch - 1] : undefined;
  const text = db === undefined ? "No reading" : db == null || db < SIGNAL_DB ? "No signal" : `${db.toFixed(1)} dBFS`;
  const html = `<span class="muted">Level</span> ${text}`;
  if (l.innerHTML !== html) l.innerHTML = html;
  const clip = o.getClip(pop.device, pop.side, pop.ch);
  const c = box.querySelector(".mg-pop-clip");
  const ch = clip ? `<span class="mg-clips">Clipped ${clip.count > 1 ? clip.count + " times, last at" : "at"} ${new Date(clip.last * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}</span>` : "";
  if (c.innerHTML !== ch) c.innerHTML = ch;
}

function placePop() {
  const box = $("meter-pop");
  if (!pop || box.hidden) return;
  const m = $("meters");
  const host = m.getBoundingClientRect();
  const a = pop.at;
  const w = box.offsetWidth, h = box.offsetHeight;
  let x = a.left - host.left, y = a.bottom - host.top + 6;
  x = Math.max(8, Math.min(x, host.width - w - 8));
  if (y + h > host.height - 8) y = Math.max(8, a.top - host.top - h - 6);
  box.style.left = x + m.scrollLeft + "px";
  box.style.top = y + m.scrollTop + "px";
}

export function closePop() {
  if (!pop) return;
  pop = null;
  $("meter-pop").hidden = true;
  closeHistory();
  document.querySelectorAll(".mg-m.sel, .mg-card.sel").forEach((x) => x.classList.remove("sel"));
}
