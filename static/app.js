/* CausalTwin front end: no framework, no build step. */
"use strict";

const ROLE = { env: "#94a3b8", ctrl: "#4fd1ff", state: "#a78bfa", sensor: "#fbbf24", event: "#f472b6", failure: "#ff5d6c" };
const ROLE_NAME = { env: "Environment", ctrl: "Controllable", state: "Internal state", sensor: "Sensor", event: "Event log", failure: "Failure" };
const N = 180;
const $ = (s) => document.querySelector(s);
const NS = "http://www.w3.org/2000/svg";
const SID = localStorage.ct_sid || (localStorage.ct_sid = (crypto.randomUUID ? crypto.randomUUID() : String(Math.random()).slice(2)));
const S = { engine: "linear", graphOverride: null, vars: [], keys: [], hist: {}, risk: [], graph: null, sel: null, changes: {}, sensors: false, opts: { spur: true, truth: false, flow: true }, prevEdges: null, nodeVal: {}, cvc: [], recs: null };

const api = async (url, opts = {}) => {
  const r = await fetch(url, { ...opts, headers: { "Content-Type": "application/json", "X-Session": SID, ...(opts.headers || {}) } });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.json();
};
const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
const pct = (p, d = 1) => (p * 100).toFixed(d) + "%";
const fmt = (v, dp = 1) => (v == null || isNaN(v) ? "–" : Number(v).toLocaleString(undefined, { minimumFractionDigits: dp, maximumFractionDigits: dp }));
const meta = (k) => S.vars[S.keys.indexOf(k)];
const label = (k) => meta(k)?.label ?? k;
const riskColor = (p) => (p < 0.25 ? "#34d399" : p < 0.5 ? "#fbbf24" : p < 0.75 ? "#ff8a5b" : "#ff5d6c");
const svg = (tag, attrs = {}, parent) => { const e = document.createElementNS(NS, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); parent && parent.appendChild(e); return e; };
function toast(msg) { const t = $("#toast"); t.textContent = msg; t.classList.add("show"); clearTimeout(toast.t); toast.t = setTimeout(() => t.classList.remove("show"), 2600); }

/* ------------------------------------------------------------------ boot */
async function boot() {
  const sc = await api("/api/scenarios");
  $("#scenarios").innerHTML = sc.map((s) => `<button data-id="${s.id}" title="${s.domain}">${s.name}</button>`).join("");
  $("#scenarios").onclick = async (e) => {
    const id = e.target.dataset.id; if (!id) return;
    toast("Spinning up a new twin…"); await api(`/api/scenario/${id}`, { method: "POST" }); await load();
  };
  wireControls();
  await load();
}

async function load() {
  const st = await api("/api/state");
  S.state = st; S.vars = st.vars; S.keys = st.vars.map((v) => v.key); S.hist = st.history;
  S.risk = st.risk_hist.map((r) => r.risk); S.graph = st.graph; S.prevEdges = null; S.sel = null; S.changes = {};
  document.querySelectorAll("#scenarios button").forEach((b) => b.classList.toggle("on", b.dataset.id === st.scenario.id));
  $("#stepTag").textContent = `1 step = ${st.scenario.step_label}`;
  $("#riskSub").textContent = `P(${st.scenario.failure_label.toLowerCase()} within the next ${st.horizon} steps)`;
  $("#thTruth").style.display = st.graph.metrics ? "" : "none";
  $("#tgTruth").style.display = st.graph.metrics ? "" : "none";
  $("#faultList").innerHTML = st.faults.map((f) => `<button data-f="${f.id}" class="${st.active_faults.includes(f.id) ? "active" : ""}">${f.label}</button>`).join("") +
    `<button data-f="clear" style="color:var(--green)">✓ Clear all faults</button>`;
  $("#faultBtn").disabled = !st.faults.length;
  $("#speed").querySelectorAll("button").forEach((b) => b.classList.toggle("on", st.paused ? b.dataset.s === "0" : +b.dataset.s === st.speed));
  $("#log").innerHTML = ""; st.log.slice().reverse().forEach(addLog);
  buildTelemetry(); buildSliders(); renderGraph(); renderAudit(); updateRisk(); updateMeta(st.t, st.version);
  $("#failRate").textContent = pct(st.fail_rate);
  $("#anomV").textContent = pct(st.anomaly || 0, 0);
  $("#sourcePill").textContent = `source: ${st.source}${st.shared ? " · shared" : ""}`;
  $("#ffBtn").disabled = !st.controllable; $("#wiApply").disabled = !st.controllable;
  if (S.twinId !== st.twin) { S.twinId = st.twin; connect(); }
  window.onLoadV2 && window.onLoadV2(st);
  refreshAnalysis();
}

/* ------------------------------------------------------------------ live stream */
function connect() {
  if (S.ws) { S.ws.onclose = null; S.ws.close(); }
  const ws = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws?sid=" + encodeURIComponent(SID));
  S.ws = ws;
  ws.onopen = () => { $("#liveDot").classList.remove("off"); };
  ws.onclose = () => { $("#liveDot").classList.add("off"); $("#livetxt").textContent = "reconnecting…"; setTimeout(() => S.ws === ws && connect(), 1500); };
  ws.onmessage = (ev) => {
    const m = JSON.parse(ev.data);
    if (m.type === "reset") return load();
    if (m.type !== "tick") return;
    m.row.forEach((v, i) => { const a = S.hist[S.keys[i]]; if (!a) return; a.push(v); if (a.length > N) a.shift(); });
    S.risk.push(m.risk); if (S.risk.length > 240) S.risk.shift();
    m.log.forEach(addLog);
    updateTelemetry(); updateRisk(); updateNodeValues(); updateMeta(m.t, m.version);
    $("#anomV").textContent = pct(m.anomaly || 0, 0); $("#anomV").style.color = m.anomaly > 0.8 ? "var(--red)" : "";
    window.onTickV2 && window.onTickV2(m);
    if (m.graph) { S.graph = m.graph; if (!S.graphOverride) { renderGraph(); renderAudit(); } refreshAnalysis(); window.onGraphV2 && window.onGraphV2(m); }
  };
}

function updateMeta(t, v) {
  $("#livetxt").textContent = `live · t=${t.toLocaleString()}`;
  if (v) { S.version = v; $("#modelVer").textContent = "v" + v; }
}

/* ------------------------------------------------------------------ risk */
function updateRisk() {
  const p = S.risk.at(-1) ?? 0;
  $("#riskN").textContent = pct(p, 0);
  $("#riskN").style.color = riskColor(p);
  const g = $("#gauge"); g.innerHTML = "";
  const arc = (a0, a1, r) => { const p0 = [100 + r * Math.cos(a0), 110 - r * Math.sin(a0)], p1 = [100 + r * Math.cos(a1), 110 - r * Math.sin(a1)]; return `M${p0} A${r} ${r} 0 ${a0 - a1 > Math.PI ? 1 : 0} 1 ${p1}`; };
  const defs = svg("defs", {}, g); const lg = svg("linearGradient", { id: "gg", x1: 0, x2: 1 }, defs);
  [["0", "#34d399"], [".5", "#fbbf24"], ["1", "#ff5d6c"]].forEach(([o, c]) => svg("stop", { offset: o, "stop-color": c }, lg));
  svg("path", { d: arc(Math.PI, 0, 84), stroke: "rgba(148,163,184,.12)", "stroke-width": 14, fill: "none", "stroke-linecap": "round" }, g);
  svg("path", { d: arc(Math.PI, Math.PI - Math.PI * Math.max(p, 0.005), 84), stroke: "url(#gg)", "stroke-width": 14, fill: "none", "stroke-linecap": "round" }, g);
  for (let i = 0; i <= 10; i++) { const a = Math.PI - (Math.PI * i) / 10; svg("line", { x1: 100 + 68 * Math.cos(a), y1: 110 - 68 * Math.sin(a), x2: 100 + 72 * Math.cos(a), y2: 110 - 72 * Math.sin(a), stroke: "rgba(148,163,184,.35)" }, g); }
  const l = $("#riskLine"); l.innerHTML = "";
  if (S.risk.length > 1) {
    const xs = (i) => (i / (S.risk.length - 1)) * 300, ys = (v) => 52 - v * 50;
    const pts = S.risk.map((v, i) => `${xs(i)},${ys(v)}`).join(" ");
    const d2 = svg("defs", {}, l), lg2 = svg("linearGradient", { id: "rl", x1: 0, x2: 0, y1: 0, y2: 1 }, d2);
    svg("stop", { offset: 0, "stop-color": riskColor(p), "stop-opacity": 0.35 }, lg2); svg("stop", { offset: 1, "stop-color": riskColor(p), "stop-opacity": 0 }, lg2);
    svg("polygon", { points: `0,54 ${pts} 300,54`, fill: "url(#rl)" }, l);
    svg("polyline", { points: pts, fill: "none", stroke: riskColor(p), "stroke-width": 1.6, "vector-effect": "non-scaling-stroke" }, l);
  }
}

/* ------------------------------------------------------------------ telemetry */
function buildTelemetry() {
  $("#tele").innerHTML = S.vars.map((v) => `<div class="trow" data-k="${v.key}"><span class="sw" style="background:${ROLE[v.role]}"></span>
    <span class="nm" title="${ROLE_NAME[v.role]}">${v.label}<small>${v.unit}</small></span><svg viewBox="0 0 86 24" preserveAspectRatio="none"></svg><span class="val"></span></div>`).join("");
  $("#tele").onclick = (e) => { const r = e.target.closest(".trow"); if (r) selectNode(r.dataset.k); };
  updateTelemetry();
}
function updateTelemetry() {
  document.querySelectorAll("#tele .trow").forEach((row) => {
    const k = row.dataset.k, v = meta(k), a = S.hist[k] || [], s = row.querySelector("svg");
    row.classList.toggle("sel", S.sel === k);
    if (!a.length) return;
    if (v.role === "event" || v.role === "failure") {
      s.innerHTML = a.map((x, i) => (x > 0.5 ? `<line x1="${(i / (N - 1)) * 86}" x2="${(i / (N - 1)) * 86}" y1="3" y2="21" stroke="${ROLE[v.role]}" stroke-width="1.4"/>` : "")).join("") + `<line x1="0" x2="86" y1="21" y2="21" stroke="rgba(148,163,184,.15)"/>`;
      const c = a.reduce((x, y) => x + (y > 0.5), 0);
      row.querySelector(".val").textContent = `${c} / ${a.length}`;
    } else {
      let lo = Math.min(...a), hi = Math.max(...a); if (hi - lo < 1e-9) { hi += 1; lo -= 1; }
      const pts = a.map((x, i) => `${((i / (a.length - 1)) * 86).toFixed(1)},${(22 - ((x - lo) / (hi - lo)) * 20).toFixed(1)}`).join(" ");
      s.innerHTML = `<polyline points="${pts}" fill="none" stroke="${ROLE[v.role]}" stroke-width="1.3" vector-effect="non-scaling-stroke"/>`;
      row.querySelector(".val").textContent = fmt(a.at(-1), v.dp);
    }
  });
}

/* ------------------------------------------------------------------ causal graph */
function reach(edges) {
  const fwd = {}, back = {};
  edges.forEach((e) => { (fwd[e.src] ||= []).push(e.dst); (back[e.dst] ||= []).push(e.src); });
  const walk = (start, adj) => { const seen = new Set([start]), st = [start]; while (st.length) { const n = st.pop(); (adj[n] || []).forEach((m) => { if (!seen.has(m)) { seen.add(m); st.push(m); } }); } return seen; };
  return { fwd, back, walk };
}

function layout(g) {
  const depth = {};
  g.nodes.forEach((n) => (depth[n.key] = ["env", "ctrl", "event"].includes(n.role) ? 0 : 1));
  for (let it = 0; it < g.nodes.length; it++)
    g.edges.forEach((e) => { if (e.dst === "failure") return; const d = depth[e.src] + 1; if (d > depth[e.dst] && d <= 5) depth[e.dst] = d; });
  const maxD = Math.max(...g.nodes.filter((n) => n.role !== "failure").map((n) => depth[n.key]));
  depth.failure = maxD + 1;
  const cols = {}; g.nodes.forEach((n) => (cols[depth[n.key]] ||= []).push(n.key));
  const pos = {}, W = 900, H = 520, nc = maxD + 2;
  const place = () => Object.entries(cols).forEach(([d, ks]) => ks.forEach((k, i) => (pos[k] = { x: 82 + (d * (W - 164)) / (nc - 1), y: (H / (ks.length + 1)) * (i + 1) })));
  place();
  for (let pass = 0; pass < 3; pass++) {
    Object.values(cols).forEach((ks) => ks.sort((a, b) => bary(a) - bary(b)));
    place();
  }
  function bary(k) { const ps = g.edges.filter((e) => e.dst === k || e.src === k).map((e) => pos[e.dst === k ? e.src : e.dst].y); return ps.length ? ps.reduce((x, y) => x + y) / ps.length : pos[k].y; }
  return pos;
}

function renderGraph() {
  const g = S.graphOverride || S.graph, el = $("#graph"); if (!g) return;
  el.innerHTML = "";
  const pos = layout(g);
  const { fwd, back, walk } = reach(g.edges);
  const toFail = walk("failure", back);
  const prev = S.prevEdges; S.prevEdges = new Set(g.edges.map((e) => e.src + ">" + e.dst));
  const defs = svg("defs", {}, el);
  [["pos", "#ff8a5b"], ["neg", "#38bdf8"], ["bad", "#ff5d6c"], ["sp", "#fbbf24"], ["mi", "#64748b"]].forEach(([id, c]) => {
    const m = svg("marker", { id: "m-" + id, viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 6, markerHeight: 6, orient: "auto-start-reverse" }, defs);
    svg("path", { d: "M0,0 L10,5 L0,10 z", fill: c }, m);
  });
  const glow = svg("filter", { id: "glow", x: "-50%", y: "-50%", width: "200%", height: "200%" }, defs);
  svg("feGaussianBlur", { stdDeviation: 6, result: "b" }, glow); const mg = svg("feMerge", {}, glow); svg("feMergeNode", { in: "b" }, mg); svg("feMergeNode", { in: "SourceGraphic" }, mg);

  const NW = 148, NH = 40;
  const curve = (a, b) => {
    const x1 = pos[a].x + NW / 2, y1 = pos[a].y, x2 = pos[b].x - NW / 2 - 4, y2 = pos[b].y;
    const dx = Math.max(50, Math.abs(x2 - x1) / 2), back = x2 < x1;
    return back ? `M${x1},${y1} C${x1 + 80},${y1 + 70} ${x2 - 80},${y2 + 70} ${x2},${y2}` : `M${x1},${y1} C${x1 + dx},${y1} ${x2 - dx},${y2} ${x2},${y2}`;
  };
  const layer = svg("g", {}, el);
  // highlighted path set when a node is selected
  let hiN = null;
  if (S.sel) { const down = walk(S.sel, fwd); hiN = new Set([...down].filter((n) => toFail.has(n) || n === S.sel)); }

  g.edges.forEach((e) => {
    const toF = e.dst === "failure";
    const w = 1.2 + 4 * Math.min(Math.abs(e.beta) / (toF ? 2.5 : 0.8), 1);
    const wrong = S.opts.truth && e.truth === false;
    const kind = wrong ? "bad" : e.beta >= 0 ? "pos" : "neg";
    const color = { pos: "#ff8a5b", neg: "#38bdf8", bad: "#ff5d6c" }[kind];
    const p = svg("path", { d: curve(e.src, e.dst), class: "edge" + (S.opts.flow ? " flow" : "") + (prev && !prev.has(e.src + ">" + e.dst) ? " edge-new" : ""),
      stroke: color, "stroke-width": w, opacity: 0.3 + 0.7 * e.stability, "marker-end": `url(#m-${kind})` }, layer);
    if (S.opts.flow) p.style.animationDuration = (1.6 - Math.min(Math.abs(e.beta), 1)) + "s";
    if (hiN && !(hiN.has(e.src) && hiN.has(e.dst))) p.classList.add("dim");
    p.onmousemove = (ev) => tip(ev, `<b>${label(e.src)} → ${label(e.dst)}</b>
      <div class="row"><span>effect β (std.)</span><span>${e.beta > 0 ? "+" : ""}${e.beta}</span></div>
      <div class="row"><span>lag</span><span>${e.lag} step</span></div><div class="row"><span>p-value</span><span>${e.p.toExponential(1)}</span></div>
      <div class="row"><span>bootstrap stability</span><span>${pct(e.stability, 0)}</span></div>${e.truth == null ? "" : `<div class="row"><span>ground truth</span><span class="${e.truth ? "ok" : "bad"}">${e.truth ? "✓ real" : "✗ false positive"}</span></div>`}`);
    p.onmouseleave = hideTip;
  });
  // missed edges (ground-truth mode)
  if (S.opts.truth && g.metrics) g.metrics.missed.forEach(([a, b]) => {
    if (!pos[a] || !pos[b]) return;
    svg("path", { d: curve(a, b), class: "edge", stroke: "#64748b", "stroke-width": 1.4, "stroke-dasharray": "4 5", "marker-end": "url(#m-mi)" }, layer);
  });
  // spurious correlations: strongly correlated with failure, no causal path
  if (S.opts.spur) g.nodes.forEach((n) => {
    if (n.role === "failure" || toFail.has(n.key) || Math.abs(n.corr) < 0.15) return;
    const a = pos[n.key], b = pos.failure;
    const d = `M${a.x + NW / 2},${a.y} Q${(a.x + b.x) / 2 + 40},${a.y + (a.y < b.y ? 90 : -90)} ${b.x - NW / 2 - 4},${b.y + 8}`;
    const p = svg("path", { d, class: "edge", stroke: "#fbbf24", "stroke-width": 1.3, "stroke-dasharray": "3 6", opacity: 0.75, "marker-end": "url(#m-sp)" }, layer);
    if (hiN) p.classList.add("dim");
    const t = svg("text", { "font-size": 10.5, fill: "#fbbf24", "font-family": "JetBrains Mono, monospace" }, layer);
    const tp = svg("textPath", { href: "#sp-" + n.key, startOffset: "40%" }, t); p.id = "sp-" + n.key; tp.textContent = `r=${n.corr.toFixed(2)} · not causal`;
    p.onmousemove = (ev) => tip(ev, `<b>${n.label} ⇢ ${label("failure")}</b><div style="margin-top:4px;color:var(--muted)">Correlated with failure (r=${n.corr.toFixed(2)}) but no directed causal path exists once other variables are conditioned on. Changing it will not prevent failure.</div>`);
    p.onmouseleave = hideTip;
  });
  // nodes
  S.nodeVal = {};
  g.nodes.forEach((n) => {
    const { x, y } = pos[n.key], c = ROLE[n.role], isF = n.role === "failure";
    const gr = svg("g", { class: "node", transform: `translate(${x - NW / 2},${y - NH / 2})` }, el);
    if (hiN && !hiN.has(n.key)) gr.classList.add("dim");
    svg("rect", { width: NW, height: NH, rx: 11, fill: isF ? "rgba(255,93,108,.14)" : "#0c1322", stroke: c, "stroke-opacity": S.sel === n.key ? 1 : 0.55, "stroke-width": S.sel === n.key ? 2 : 1.2, filter: isF ? "url(#glow)" : "" }, gr);
    svg("rect", { width: 4, height: NH - 16, x: 7, y: 8, rx: 2, fill: c }, gr);
    const t = svg("text", { x: 18, y: 17, "font-size": 12, fill: "#e6ebf5", "font-weight": 600 }, gr); t.textContent = n.label.length > 17 ? n.label.slice(0, 16) + "…" : n.label;
    const v = svg("text", { x: 18, y: 31, "font-size": 10.5, fill: "#8b97ad", "font-family": "JetBrains Mono, monospace" }, gr);
    S.nodeVal[n.key] = v;
    gr.onclick = (ev) => { ev.stopPropagation(); selectNode(n.key); };
    gr.onmousemove = (ev) => tip(ev, `<b>${n.label}</b> <span class="muted">· ${ROLE_NAME[n.role]}</span>
      <div class="row"><span>corr. with failure</span><span>${n.corr.toFixed(2)}</span></div>
      <div class="row"><span>causal parents</span><span>${(back[n.key] || []).length}</span></div><div class="row"><span>causal children</span><span>${(fwd[n.key] || []).length}</span></div>
      <div class="row"><span>path to failure</span><span class="${toFail.has(n.key) ? "ok" : ""}">${isF ? "–" : toFail.has(n.key) ? "yes" : "none"}</span></div>`);
    gr.onmouseleave = hideTip;
  });
  el.onclick = () => { if (S.sel) selectNode(null); };
  updateNodeValues();
  const m = g.metrics;
  $("#gmetrics").innerHTML = m ? `<span class="chip">precision ${m.precision.toFixed(2)}</span><span class="chip c">recall ${m.recall.toFixed(2)}</span>` : `<span class="chip c">${g.edges.length} links</span>`;
  $("#pDiscover").textContent = `${g.edges.length} links`;
  $("#pExplain").textContent = m ? `P ${m.precision.toFixed(2)} · R ${m.recall.toFixed(2)}` : "no truth";
  $("#pIngest").textContent = `${(S.state.window || 0).toLocaleString()} rows`;
}

function updateNodeValues() {
  for (const k in S.nodeVal) {
    const v = meta(k), a = S.hist[k]; if (!a) continue;
    if (v.role === "failure") S.nodeVal[k].textContent = `risk ${pct(S.risk.at(-1) ?? 0, 0)}`;
    else if (v.role === "event") S.nodeVal[k].textContent = `${a.reduce((x, y) => x + (y > 0.5), 0)} in last ${a.length}`;
    else S.nodeVal[k].textContent = `${fmt(a.at(-1), v.dp)} ${v.unit}`;
  }
}

function selectNode(k) { S.sel = S.sel === k ? null : k; renderGraph(); updateTelemetry(); }
function tip(ev, html) { const t = $("#tip"); t.innerHTML = html; t.style.display = "block"; t.style.left = Math.min(ev.clientX + 14, innerWidth - 320) + "px"; t.style.top = ev.clientY + 14 + "px"; }
function hideTip() { $("#tip").style.display = "none"; }

function renderAudit() {
  const g = S.graph;
  const rows = g.edges.slice().sort((a, b) => (a.dst === "failure") - (b.dst === "failure") || b.stability - a.stability || Math.abs(b.beta) - Math.abs(a.beta));
  $("#audit").innerHTML = rows.map((e) => `<tr><td class="n">${label(e.src)} <span class="muted">→</span> ${label(e.dst)}</td><td>t−${e.lag}</td>
    <td style="color:${e.beta >= 0 ? "var(--pos)" : "var(--neg)"}">${e.beta > 0 ? "+" : ""}${e.beta.toFixed(2)}</td><td>${e.p.toExponential(1)}</td>
    <td><span class="stab"><i style="width:${e.stability * 100}%"></i></span>${pct(e.stability, 0)}</td>${g.metrics ? `<td class="${e.truth ? "ok" : "bad"}">${e.truth ? "✓" : "✗"}</td>` : ""}</tr>`).join("");
}

/* ------------------------------------------------------------------ analysis panels */
async function refreshAnalysis() {
  const target = +$("#target").value / 100;
  const [rec, cvc] = await Promise.all([api(`/api/recommend?target=${target}`), api("/api/causation")]);
  S.recs = rec; S.cvc = cvc;
  renderRecs(); renderCvc(); runWhatIf();
}

function renderRecs() {
  const r = S.recs, failL = S.state.scenario.failure_label.toLowerCase();
  const cards = r.recommendations.map((x, i) => `
    <div class="rec ${i === 0 && x.feasible ? "best" : ""}">
      ${i === 0 && x.feasible ? `<span class="rank">★ best</span>` : ""}
      <h3>${x.direction === "decrease" ? "Reduce" : "Increase"} <em>${x.label}</em> by ${x.pct}%</h3>
      <div class="chg">${fmt(x.from, meta(x.key).dp)} → ${fmt(x.to, meta(x.key).dp)} ${x.unit}</div>
      <div class="bar"><i style="width:${Math.max(0, Math.min(1, x.reduction)) * 100}%"></i></div>
      <div class="chg">risk ${pct(r.p_base, 0)} → <b style="color:var(--green)">${pct(x.p_after, 0)}</b> <span class="muted">(80% CI ${pct(x.ci[0], 0)}–${pct(x.ci[1], 0)})</span></div>
      <div class="why" style="margin-top:6px">${x.feasible ? "" : `Even a ${x.pct}% change only cuts risk by ${pct(x.reduction, 0)}. `}${x.explanation.text}</div>
      <div class="foot"><span>operating cost index ${x.cost}</span><span><button class="btn sm" data-sim="${x.key}" data-pct="${x.direction === "decrease" ? -x.pct : x.pct}">Simulate ▸</button> ${r.controllable && x.feasible ? `<button class="btn sm primary" data-apply="${x.key}" data-pct="${x.signed_pct}">⚡ Apply</button>` : ""}</span></div>
    </div>`).join("");
  const negl = r.negligible.length ? `<div class="negl">Changing ${r.negligible.map((n) => `<b>${n.label}</b>`).join(", ")} produces <b>negligible improvement</b> (&lt;3% at ±10%) on ${failL}: no causal path, so the twin will not recommend it.</div>` : "";
  const p = r.plan, planCard = p ? `<div class="rec plan"><span class="rank">⚙ optimiser</span><h3>Combined plan: ${Object.entries(p.changes).map(([k, v]) => `<em>${label(k)}</em> ${v > 0 ? "+" : ""}${v}%`).join(" + ")}</h3>
      <div class="chg">risk ${pct(r.p_base, 0)} → <b style="color:var(--green)">${pct(p.p_after, 0)}</b> <span class="muted">(80% CI ${pct(p.ci[0], 0)}–${pct(p.ci[1], 0)})</span> · cost ${p.cost}${p.saving != null ? ` · <b style="color:var(--green)">${p.saving} cheaper</b> than best single lever` : ""}</div>
      <div class="foot"><span>two-lever grid search, common random numbers</span><span><button class="btn sm" data-simplan="1">Simulate ▸</button> ${r.controllable ? `<button class="btn sm primary" data-applyplan="1">⚡ Apply</button>` : ""}</span></div></div>` : "";
  $("#recs").innerHTML = planCard + (r.recommendations.length ? cards : `<div class="negl">No controllable lever reaches the target.</div>`) + negl;
  const best = r.recommendations.find((x) => x.feasible);
  $("#pRec").textContent = best ? `${best.direction === "decrease" ? "−" : "+"}${best.pct}% ${best.label.split(" ")[0].toLowerCase()}` : "none feasible";
}

function renderCvc() {
  const rows = S.cvc, mx = Math.max(0.05, ...rows.map((r) => Math.max(Math.abs(r.corr), r.causal)));
  let spur = 0;
  $("#cvc").innerHTML = rows.map((r) => {
    const kind = r.has_path && r.causal >= 0.03 ? "ca" : !r.has_path && Math.abs(r.corr) >= 0.15 ? "sp" : "wk";
    if (kind === "sp") spur++;
    return `<div class="cv"><span class="nm" title="${ROLE_NAME[r.role]}"><span style="color:${ROLE[r.role]}">●</span> ${r.label}</span>
      <div class="bars"><div class="b corr" style="width:${(Math.abs(r.corr) / mx) * 100}%" title="correlation ${r.corr}"></div><div class="b caus" style="width:${Math.max(0.5, (r.causal / mx) * 100)}%" title="causal effect ${pct(r.causal)}"></div></div>
      <span class="badge ${kind}">${{ ca: "causal " + pct(r.causal, 0), sp: "spurious", wk: "weak" }[kind]}</span></div>`;
  }).join("");
  $("#pSeparate").textContent = `${spur} spurious`;
}

/* ------------------------------------------------------------------ what-if */
function buildSliders() {
  const show = S.vars.filter((v) => v.role === "ctrl" || (S.sensors && ["sensor", "state", "env"].includes(v.role)));
  $("#sliders").innerHTML = show.map((v) => `<div class="sl ${v.role === "ctrl" ? "" : "sensor"}" data-k="${v.key}">
    <div class="top"><b><span style="color:${ROLE[v.role]}">●</span> ${v.label}</b><span>${fmtPct(S.changes[v.key] || 0)}</span></div>
    <input type="range" min="-30" max="30" step="1" value="${S.changes[v.key] || 0}"><div class="phys"></div></div>`).join("");
  $("#sliders").querySelectorAll(".sl").forEach((d) => {
    const k = d.dataset.k, inp = d.querySelector("input");
    inp.oninput = () => { S.changes[k] = +inp.value; d.querySelector(".top span").textContent = fmtPct(+inp.value); physLine(d); runWhatIfD(); };
    physLine(d);
  });
}
const fmtPct = (v) => (v > 0 ? "+" : "") + v + "%";
function physLine(d) {
  const k = d.dataset.k, v = meta(k), cur = S.hist[k].at(-1), p = S.changes[k] || 0;
  d.querySelector(".phys").textContent = `${fmt(cur, v.dp)} → ${fmt(cur * (1 + p / 100), v.dp)} ${v.unit}`;
}

async function runWhatIf() {
  const changes = Object.fromEntries(Object.entries(S.changes).filter(([, v]) => v));
  const r = await api("/api/whatif", { method: "POST", body: JSON.stringify({ changes, horizon: S.state.horizon, engine: S.engine }) });
  drawWhatIf(r, changes);
  $("#pSim").textContent = `${(300 + 6 * 150) * 2} runs`;
}
const runWhatIfD = debounce(runWhatIf, 220);

function drawWhatIf(r, changes) {
  const el = $("#wichart"); el.innerHTML = "";
  const W = 560, H = 230, L = 38, B = 24, T = 10, Rm = 8;
  const top = Math.min(1, Math.max(0.1, ...r.baseline_hi, ...r.intervened_hi) * 1.15);
  const x = (i) => L + (i / (r.horizon - 1)) * (W - L - Rm), y = (v) => T + (1 - v / top) * (H - T - B);
  for (let i = 0; i <= 4; i++) {
    const v = (top * i) / 4;
    svg("line", { x1: L, x2: W - Rm, y1: y(v), y2: y(v), stroke: "rgba(148,163,184,.1)" }, el);
    svg("text", { x: L - 6, y: y(v) + 3, "text-anchor": "end", "font-size": 10, fill: "#5b667c", "font-family": "JetBrains Mono" }, el).textContent = pct(v, 0);
  }
  [0, Math.floor((r.horizon - 1) / 2), r.horizon - 1].forEach((i) => svg("text", { x: x(i), y: H - 6, "text-anchor": "middle", "font-size": 10, fill: "#5b667c", "font-family": "JetBrains Mono" }, el).textContent = `+${i + 1} steps`);
  const band = (lo, hi, c) => svg("polygon", { points: lo.map((v, i) => `${x(i)},${y(v)}`).concat(hi.map((v, i) => `${x(i)},${y(v)}`).reverse()).join(" "), fill: c }, el);
  const line = (a, c, dash) => svg("polyline", { points: a.map((v, i) => `${x(i)},${y(v)}`).join(" "), fill: "none", stroke: c, "stroke-width": 2.2, "stroke-dasharray": dash || "" }, el);
  band(r.baseline_lo, r.baseline_hi, "rgba(255,93,108,.12)"); line(r.baseline, "#ff5d6c", "5 4");
  const has = Object.keys(changes).length;
  if (has) { band(r.intervened_lo, r.intervened_hi, "rgba(79,209,255,.16)"); line(r.intervened, "#4fd1ff"); }
  svg("text", { x: W - Rm, y: y(r.baseline.at(-1)) - 6, "text-anchor": "end", "font-size": 11, fill: "#ff5d6c" }, el).textContent = `baseline ${pct(r.p_base, 0)}`;
  if (has) svg("text", { x: W - Rm, y: y(r.intervened.at(-1)) + 14, "text-anchor": "end", "font-size": 11, fill: "#4fd1ff" }, el).textContent = `intervention ${pct(r.p_after, 0)}`;

  const fl = S.state.scenario.failure_label.toLowerCase();
  if (!has) {
    $("#verdict").innerHTML = `Baseline: <b>${pct(r.p_base)}</b> chance of ${fl} in the next ${r.horizon} steps. Move a slider or press <b>Simulate ▸</b> on a recommendation.`;
    ["#wiCausal", "#wiNaive", "#wiCI"].forEach((s) => ($(s).textContent = "–")); $("#wiExpl").innerHTML = ""; return;
  }
  const parts = Object.entries(changes).map(([k, v]) => `${v < 0 ? "reducing" : "raising"} <b>${label(k)}</b> by ${Math.abs(v)}%`).join(" and ");
  const rel = r.rel_change, word = rel < -0.03 ? `cut ${fl} risk by <b style="color:var(--green)">${pct(-rel, 0)}</b>` : rel > 0.03 ? `raise ${fl} risk by <b style="color:var(--red)">${pct(rel, 0)}</b>` : `have <b>negligible effect</b> on ${fl}`;
  $("#verdict").innerHTML = `${parts[0].toUpperCase() + parts.slice(1)} is predicted to ${word} (${pct(r.p_base, 0)} → ${pct(r.p_after, 0)}).`;
  const c = $("#wiCausal"); c.textContent = pct(r.p_after); c.className = "v " + (r.p_after < r.p_base - 0.01 ? "good" : r.p_after > r.p_base + 0.01 ? "bad" : "");
  $("#wiNaive").textContent = pct(r.p_naive);
  $("#wiCI").textContent = `${pct(r.ci[0], 0)}–${pct(r.ci[1], 0)}`;
  const gap = Math.abs(r.p_naive - r.p_after);
  $("#wiExpl").innerHTML = r.explanations.map((e) => `<div class="${e.causal ? "" : "nc"}">${e.text}</div>`).join("") +
    (gap > 0.05 ? `<div class="nc">A correlation-only model would predict ${pct(r.p_naive, 0)}, off by ${pct(gap, 0)} absolute, because it cannot tell a cause from a symptom.</div>` : "");
}

/* ------------------------------------------------------------------ controls */
function wireControls() {
  const toggle = (id, key, after) => { const t = $(id); t.onclick = (e) => { e.preventDefault(); S.opts[key] = !S.opts[key]; t.classList.toggle("on", S.opts[key]); after(); }; };
  toggle("#tgSpur", "spur", renderGraph); toggle("#tgTruth", "truth", renderGraph); toggle("#tgFlow", "flow", renderGraph);
  $("#tgSensors").onclick = (e) => { e.preventDefault(); S.sensors = !S.sensors; $("#tgSensors").classList.toggle("on", S.sensors); buildSliders(); };
  $("#wiReset").onclick = () => { S.changes = {}; buildSliders(); runWhatIf(); };
  $("#target").oninput = () => ($("#targetV").textContent = $("#target").value + "%");
  $("#target").onchange = async () => { S.recs = await api(`/api/recommend?target=${$("#target").value / 100}`); renderRecs(); };
  $("#recs").onclick = async (e) => {
    if (e.target.closest("[data-applyplan]")) return applyChanges(S.recs.plan.changes);
    if (e.target.closest("[data-simplan]")) { S.changes = { ...S.recs.plan.changes }; buildSliders(); runWhatIf(); return $("#sliders").closest(".card").scrollIntoView({ behavior: "smooth", block: "center" }); }
    const ap = e.target.closest("[data-apply]"); if (ap) return applyChanges({ [ap.dataset.apply]: +ap.dataset.pct });
    const b = e.target.closest("[data-sim]"); if (!b) return;
    S.changes = { [b.dataset.sim]: Math.round(+b.dataset.pct) }; buildSliders(); runWhatIf();
    $("#sliders").closest(".card").scrollIntoView({ behavior: "smooth", block: "center" });
  };
  $("#speed").onclick = async (e) => {
    const s = e.target.dataset.s; if (s == null) return;
    await api("/api/control", { method: "POST", body: JSON.stringify(s === "0" ? { paused: true } : { paused: false, speed: +s }) });
    $("#speed").querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.s === s));
  };
  $("#ffBtn").onclick = async () => { toast("Fast-forwarding 2 hours and relearning…"); await api("/api/fastforward?steps=120", { method: "POST" }); };
  $("#faultBtn").onclick = (e) => { e.stopPropagation(); $("#faultMenu").classList.toggle("open"); };
  document.addEventListener("click", () => $("#faultMenu").classList.remove("open"));
  $("#faultList").onclick = async (e) => {
    const f = e.target.dataset.f; if (!f) return;
    await api(`/api/fault/${f}`, { method: "POST" });
    toast(f === "clear" ? "Faults cleared" : "Fault injected. Watch the risk and the graph adapt (try ⏩ to speed it up)");
    e.target.classList.toggle("active", f !== "clear");
    if (f === "clear") $("#faultList").querySelectorAll(".active").forEach((b) => b.classList.remove("active"));
  };
  // modals
  document.querySelectorAll(".modal").forEach((m) => m.addEventListener("click", (e) => { if (e.target === m || e.target.hasAttribute("data-close")) m.classList.remove("open"); }));
  $("#checkBtn").onclick = () => { $("#checkGrid").innerHTML = CHECKLIST.map(([a, b]) => `<div class="item"><span class="ok">✓ live</span><b>${a}</b><span>${b}</span></div>`).join(""); $("#checkModal").classList.add("open"); };
  $("#uploadBtn").onclick = () => $("#upModal").classList.add("open");
  const drop = $("#drop");
  drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("hover"); };
  drop.ondragleave = () => drop.classList.remove("hover");
  drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove("hover"); upload(e.dataTransfer.files[0]); };
  $("#file").onchange = (e) => upload(e.target.files[0]);
}

async function upload(f) {
  if (!f) return;
  const fd = new FormData(); fd.append("file", f);
  toast("Learning the causal structure of your data…");
  const r = await fetch("/api/upload", { method: "POST", body: fd, headers: { "X-Session": SID } });
  const j = await r.json();
  if (!r.ok) return toast("Upload failed: " + j.detail);
  $("#upModal").classList.remove("open");
  toast(`Loaded ${j.rows} rows · failure column "${j.failure_column}"`);
  await load();
}

function addLog(e) {
  const d = document.createElement("div");
  d.className = "ev " + e.kind;
  d.innerHTML = `<span class="t">t=${e.t}</span><span class="i"></span><span>${e.text}</span>`;
  const l = $("#log"); l.prepend(d);
  while (l.children.length > 80) l.lastChild.remove();
}

const CHECKLIST = [
  ["Ingest heterogeneous time-series + events", "Telemetry panel streams continuous sensors, setpoints and 0/1 event logs; upload any CSV via “Your CSV”."],
  ["Discover potential causal relationships", "Conditional-Granger tests on a lagged design, conditioning on every other variable (Dynamic causal graph)."],
  ["Separate correlation from intervention-based causality", "Correlation ≠ causation panel, amber “not causal” overlays on the graph, and the correlation-only ML tile."],
  ["Simulate what-if interventions", "What-if simulator: do()-style shift interventions propagated by Monte Carlo through the fitted SCM."],
  ["Predict downstream effects", "Risk trajectories over the horizon with bootstrap bands, plus the causal path each change acts through."],
  ["Recommend the smallest intervention", "Smallest fix: bisection over each lever for the minimum % change that hits the target, ranked by operating cost."],
  ["Dynamic causal graph", "Relearns every 30 steps on a sliding window. Inject “Lubrication loss” or “DB index regression” to watch a new link appear."],
  ["Confidence / explanation layer", "Edge evidence table (lag, β, p-value, bootstrap stability), credible bands, plain-English explanations."],
  ["Demonstration dataset", "Two simulated worlds (manufacturing, cloud) with hidden ground truth, so discovery is scored live: precision / recall."],
  ["Negligible-effect detection", "Levers with no causal path (conveyor speed, log verbosity) are flagged as “negligible improvement”."],
];

boot().catch((e) => { console.error(e); toast("Failed to start: " + e.message); });
