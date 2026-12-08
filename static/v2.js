/* CausalTwin v2: tabs (AI insights, incidents, model zoo, 3D/AR, integrations), closed-loop apply, graph time-travel.
   Loaded after app.js and reuses its globals ($, S, api, pct, fmt, label, toast, svg, SID). */
"use strict";
const V2 = { tab: "control", anom: [], timer: null, chat: [], hist: [] };
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const ago = (ts) => { const s = Math.max(0, Date.now() / 1000 - ts); return s < 60 ? `${s | 0}s ago` : s < 3600 ? `${(s / 60) | 0} min ago` : `${(s / 3600) | 0} h ago`; };
const chg = (d, goodDown = true) => {
  if (d == null || !isFinite(d)) return `<span class="flat">–</span>`;
  const cls = Math.abs(d) < 0.005 ? "flat" : (d > 0) === goodDown ? "up" : "down";
  return `<span class="${cls}">${d > 0 ? "▲" : d < 0 ? "▼" : "■"} ${Math.abs(d * 100).toFixed(1)}%</span>`;
};
const chList = (c) => Object.entries(c).map(([k, v]) => `${esc(label(k))} ${v > 0 ? "+" : ""}${(+v).toFixed(1)}%`).join(", ");

/* ------------------------------------------------------------------ apply (closed loop) */
async function applyChanges(changes) {
  if (!S.state?.controllable) return toast("This source is read-only: the twin can advise but not actuate.");
  try {
    const a = await api("/api/apply", { method: "POST", body: JSON.stringify({ changes }) });
    toast(`Applied ${chList(a.changes)} · predicted ${pct(a.p_base, 0)} → ${pct(a.p_pred, 0)}; verifying over the next ${S.state.horizon} steps`);
  } catch (e) { toast("Apply failed: " + e.message); }
}

/* ------------------------------------------------------------------ tabs */
function showTab(t) {
  V2.tab = t;
  document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("on", b.dataset.tab === t));
  if (location.hash.slice(1) !== t) history.replaceState(null, "", t === "control" ? location.pathname + location.search : "#" + t);
  document.querySelectorAll(".tab").forEach((s) => s.classList.toggle("on", s.id === "tab-" + t));
  clearInterval(V2.timer);
  const R = RENDER[t]; if (!R) return;
  R(); V2.timer = setInterval(R, t === "insights" ? 15000 : 6000);
}

/* ------------------------------------------------------------------ AI insights */
async function renderInsights() {
  const el = $("#tab-insights");
  if (!el.dataset.built) {
    el.dataset.built = 1;
    el.innerHTML = `
    <section class="card c12"><h2>Market-style pulse <span class="tag">live</span></h2><div class="sub">Each tile compares the last hour with the hour before, like a trading app.</div><div class="tickers" id="tickers" style="margin-top:12px"></div></section>
    <section class="card c7"><h2>✨ AI highlight <span class="tag" id="aiEngine">…</span></h2>
      <div class="ai-head" id="aiHead">Reading the twin…</div><div class="ai-body" id="aiSum"></div>
      <div class="ai-body muted" id="aiOut" style="margin-top:8px"></div>
      <h2 style="margin-top:16px">Next best actions</h2><ul class="actions-list" id="aiNext"></ul>
      <div style="display:flex;gap:8px;margin-top:12px" id="aiBtns"></div>
      <div class="ai-src" id="aiSrc"></div></section>
    <section class="card c5"><h2>Root cause, right now <span class="tag">Shapley</span></h2><div class="sub">How much each causal parent adds to the failure hazard, and what pushed it there.</div><svg id="rcChart" viewBox="0 0 420 240" style="width:100%;margin-top:8px"></svg><div id="rcUp" class="ai-body" style="font-size:12.5px"></div></section>
    <section class="card c12"><h2>💬 Ask the twin</h2><div class="sub">Answers are grounded in the live causal graph, recommendations and fact sheet.</div>
      <div class="chat" id="chatLog"></div>
      <div class="chatbar"><input id="chatQ" placeholder="e.g. Why is risk rising? What happens if I cut feed rate by 10%?" maxlength="500"><button class="btn primary" id="chatGo">Ask</button></div>
      <div class="chips" id="chatChips">${["Why is risk rising?", "What is the root cause?", "What should I do next?", "Is coolant flow a cause or a symptom?", "How accurate are your predictions?"].map((q) => `<button class="chip">${q}</button>`).join("")}</div></section>`;
    const ask = async (q) => {
      q = q.trim(); if (!q) return;
      V2.chat.push({ q }); drawChat(); $("#chatQ").value = "";
      try { const r = await api("/api/chat", { method: "POST", body: JSON.stringify({ question: q }) }); V2.chat.at(-1).a = r.answer; V2.chat.at(-1).e = r.engine; }
      catch (e) { V2.chat.at(-1).a = "Error: " + e.message; }
      drawChat();
    };
    $("#chatGo").onclick = () => ask($("#chatQ").value);
    $("#chatQ").addEventListener("keydown", (e) => { if (e.key === "Enter") ask($("#chatQ").value); });
    $("#chatChips").onclick = (e) => e.target.classList.contains("chip") && ask(e.target.textContent);
    drawChat();
  }
  const [d, rc] = await Promise.all([api("/api/insight"), api("/api/rootcause")]);
  const fmtT = (t) => t.fmt === "pct" ? pct(t.value || 0, 0) : t.fmt === "int" ? t.value : t.fmt === "x" ? (+t.value).toFixed(1) + "×" : `${fmt(t.value, 1)} <small class="muted">${esc(t.unit)}</small>`;
  $("#tickers").innerHTML = d.tickers.map((t) => `<div class="tick"><div class="k">${esc(t.label)}${t.causal ? ` <span class="badge ok">cause</span>` : t.causal === false ? (t.role === "sensor" ? ` <span class="badge warn">symptom</span>` : ` <span class="badge">no effect</span>`) : ""}</div>
    <div class="v">${fmtT(t)}</div><div class="d">${t.good_down === null ? (t.delta == null ? "" : `<span class="flat">${t.delta > 0 ? "▲" : "▼"} ${Math.abs(t.delta * 100).toFixed(1)}%</span> · ${t.sigma > 0 ? "+" : ""}${t.sigma}σ`) : chg(t.delta, t.good_down)}</div></div>`).join("");
  const ins = d.insight;
  $("#aiEngine").textContent = ins.engine.startsWith("gemini") ? "Gemini" : ins.engine;
  $("#aiHead").textContent = ins.headline; $("#aiSum").textContent = ins.summary; $("#aiOut").textContent = "Outlook: " + ins.outlook;
  $("#aiNext").innerHTML = (ins.next_actions || []).map((a, i) => `<li><b>${i + 1}</b><span>${esc(a)}</span></li>`).join("");
  const plan = d.facts.combined_plan, best = S.recs?.recommendations?.find((x) => x.feasible);
  $("#aiBtns").innerHTML = S.state.controllable ? (best ? `<button class="btn primary" data-k="${best.key}" data-p="${best.signed_pct}">⚡ Apply best action</button>` : "") + (plan ? `<button class="btn" id="aiPlan">⚡ Apply combined plan</button>` : "") : `<span class="muted">Read-only source: actions are advisory.</span>`;
  $("#aiBtns").onclick = (e) => { const b = e.target.closest("button"); if (!b) return; b.id === "aiPlan" ? applyChanges(plan.changes) : applyChanges({ [b.dataset.k]: +b.dataset.p }); };
  $("#aiSrc").textContent = `Generated ${ago(d.generated)} from a fact sheet of ${Object.keys(d.facts).length} computed fields · numbers come from the twin, never from the LLM`;
  drawRootCause(rc);
}

function drawRootCause(rc, chartSel = "#rcChart", upSel = "#rcUp") {
  const el = $(chartSel); el.innerHTML = "";
  const ds = rc.drivers.slice(0, 5), W = 420, L = 120, R = 92, row = 30, top = 24;
  const total = rc.hazard;
  // Scale on every end point of the waterfall (baseline, each running sum, now), so no bar can leave the card.
  let run = rc.normal; const ends = [0, rc.normal, total];
  ds.forEach((d) => { run += d.shapley; ends.push(run); });
  const lo = Math.min(...ends), hi = Math.max(...ends, 1e-6), span = (hi - lo) * 1.04 || 1e-6;
  const x = (v) => L + ((v - lo) / span) * (W - L - R);
  svg("text", { x: 0, y: 14, "font-size": 11, fill: "#8b97ad" }, el).textContent = `hazard per step: normal ${pct(rc.normal, 2)} → now ${pct(total, 2)}`;
  let acc = rc.normal;
  const bars = [{ label: "baseline", v: rc.normal, base: 0, c: "#5b667c" }].concat(ds.map((d) => { const b = { label: d.label, v: d.shapley, base: acc, c: d.shapley >= 0 ? "#ff5d6c" : "#34d399", z: d.z }; acc += d.shapley; return b; }));
  bars.push({ label: "= now", v: total, base: 0, c: "#a78bfa" });
  bars.forEach((b, i) => {
    const y = top + i * row, x0 = x(Math.min(b.base, b.base + b.v)), w = Math.max(2, Math.abs(x(b.base + b.v) - x(b.base)));
    svg("text", { x: L - 8, y: y + 15, "text-anchor": "end", "font-size": 11.5, fill: "#e6ebf5" }, el).textContent = b.label.length > 17 ? b.label.slice(0, 16) + "…" : b.label;
    svg("rect", { x: x0, y: y + 4, width: w, height: 16, rx: 4, fill: b.c, opacity: 0.85 }, el);
    svg("text", { x: x0 + w + 5, y: y + 16, "font-size": 10.5, fill: "#8b97ad", "font-family": "JetBrains Mono" }, el).textContent = (i && i <= ds.length ? (b.v >= 0 ? "+" : "") : "") + pct(b.v, 2) + (b.z != null ? ` ${b.z > 0 ? "+" : ""}${b.z.toFixed(1)}σ` : "");
  });
  el.setAttribute("viewBox", `0 0 ${W} ${top + bars.length * row + 6}`);
  $(upSel).innerHTML = ds.filter((d) => d.upstream.length).slice(0, 2).map((d) => `<div>↳ <b>${esc(d.label)}</b> is being pushed by ${d.upstream.map((u) => `${esc(u.label)} (${u.push > 0 ? "+" : ""}${u.push.toFixed(2)}σ)`).join(", ")}</div>`).join("") || `<div class="muted">No upstream pressure: drivers are at their own noise level.</div>`;
}

function drawChat() {
  const el = $("#chatLog"); if (!el) return;
  el.innerHTML = V2.chat.length ? V2.chat.map((m) => `<div class="msg q">${esc(m.q)}</div>${m.a ? `<div class="msg a">${esc(m.a)}<div class="ai-src">${esc(m.e)}</div></div>` : `<div class="msg a muted">thinking…</div>`}`).join("") : `<div class="empty">Ask anything about this machine: causes, fixes, history, confidence.</div>`;
  el.scrollTop = el.scrollHeight;
}

/* ------------------------------------------------------------------ incidents & fixes */
async function renderIncidents() {
  const el = $("#tab-incidents");
  const [inc, m] = await Promise.all([api("/api/incidents"), api("/api/models")]);
  const cal = m.calibration || { acts: [] };
  const cur = inc.current;
  const curHtml = cur ? `<div class="ai-head" style="color:var(--red);-webkit-text-fill-color:var(--red)">Open incident #${esc(cur.id)} · peak ${pct(cur.peak, 0)}</div>
      <div class="ai-body">Started at t=${cur.t_start} (${S.state ? S.state.t - cur.t_start : "?"} steps ago), ${cur.failures_60} alarms in the hour before.</div>
      <h2 style="margin-top:12px">Root cause at opening</h2><div class="bars">${(cur.root_cause?.drivers || []).slice(0, 4).map((d) => `<div class="bar"><span>${esc(d.label)}</span><div class="t"><i style="width:${Math.min(100, (d.shapley / Math.max(cur.root_cause.hazard, 1e-9)) * 100)}%"></i></div><span class="n">${pct(d.shapley, 2)}</span></div>`).join("")}</div>`
    : `<div class="ai-head">No open incident</div><div class="ai-body muted">An incident opens when the 15-step risk stays above the alert threshold for 3 steps, and resolves after 8 calm steps. Try <b>Inject fault</b> on the control room.</div>`;
  const acts = cal.acts.slice().reverse();
  el.innerHTML = `
  <section class="card c5"><h2>Current incident <span class="tag">${cur ? "open" : "clear"}</span></h2>${curHtml}</section>
  <section class="card c7"><h2>Fixes applied, and did they work? <span class="tag">closed loop</span></h2>
    <div class="sub">Each fix is verified against its counterfactual: the same random future replayed without the fix.</div>
    ${acts.length ? `<table class="tbl"><tr><th>t</th><th>Change</th><th>Via</th><th class="num">Before</th><th class="num">Predicted</th><th class="num">Realised</th><th class="num">Without fix</th><th>Verdict</th></tr>
    ${acts.map((a) => { const done = a.p_real != null, err = done ? Math.abs(a.p_real - a.p_pred) : null;
      return `<tr><td class="mono">${a.t}</td><td>${chList(a.changes)}</td><td>${esc(a.source)}</td><td class="num">${pct(a.p_base, 0)}</td><td class="num">${pct(a.p_pred, 0)}</td><td class="num">${done ? pct(a.p_real, 0) : "…"}</td><td class="num">${pct(a.p_cf, 0)}</td>
      <td>${done ? `<span class="badge ${err < 0.1 ? "ok" : "warn"}">${err < 0.1 ? "✓ as predicted" : "± off by " + pct(err, 0)}</span>` : `<span class="badge">verifying</span>`}</td></tr>`; }).join("")}</table>`
    : `<div class="empty">No fixes applied yet. Press ⚡ Apply on a recommendation; the twin will verify it over the next ${S.state?.horizon ?? 15} steps.</div>`}</section>
  <section class="card c7"><h2>Incident history <span class="tag">${esc(m.discovery ? "database" : "")}</span></h2>
    ${inc.history.length ? `<table class="tbl"><tr><th>#</th><th>Start</th><th>End</th><th class="num">Peak</th><th>Main driver</th><th>Status</th></tr>
    ${inc.history.map((h) => `<tr><td class="mono">${h.id}</td><td class="mono">t=${h.t_start}</td><td class="mono">${h.t_end ?? "–"}</td><td class="num">${pct(h.peak_risk || 0, 0)}</td><td>${esc(h.root_cause?.drivers?.[0]?.label || "–")}</td><td><span class="badge ${h.status === "open" ? "bad" : "ok"}">${esc(h.status)}</span></td></tr>`).join("")}</table>`
    : `<div class="empty">No incidents recorded for this scenario yet.</div>`}</section>
  <section class="card c5"><h2>Recent alarms</h2><div class="sub">Click one to see why it happened.</div>
    <div id="failList" style="margin-top:8px">${inc.failures.length ? inc.failures.map((f) => `<button class="chip" data-t="${f.t}">t=${f.t} · ${ago(f.ts)}</button>`).join(" ") : `<div class="empty">No alarms in the recent window.</div>`}</div>
    <svg id="rcChart2" viewBox="0 0 420 200" style="width:100%;margin-top:10px"></svg><div id="rcUp2" class="ai-body" style="font-size:12.5px"></div></section>`;
  $("#failList").onclick = async (e) => {
    const t = e.target.dataset.t; if (!t) return;
    drawRootCause(await api(`/api/rootcause?t=${t}`), "#rcChart2", "#rcUp2");
  };
}

/* ------------------------------------------------------------------ model zoo */
async function renderModels() {
  const el = $("#tab-models");
  const m = await api("/api/models");
  const g = m.gbm || {}, c = m.causal || {}, n = m.neural, iso = m.iso || {}, d = m.discovery || {}, cal = m.calibration || {};
  const imp = Object.entries(g.importance || {}), imx = Math.max(1e-6, ...imp.map(([, v]) => v));
  const parents = new Set(c.parents || []);
  const auc = (v) => (v == null || isNaN(v) ? "–" : v.toFixed(3));
  el.innerHTML = `
  <section class="card c4 mcard"><h2>Gradient boosting <span class="tag">ONNX</span></h2><div class="sub">${esc(g.kind)}</div><div class="big">${auc(g.auc)}</div><div class="muted">held-out AUC · ${g.size_kb ?? "–"} KB model</div>
    <h2 style="margin-top:12px">What it relies on</h2><div class="bars">${imp.map(([k, v]) => `<div class="bar"><span>${esc(label(k))} ${parents.has(k) ? "" : `<span class="badge warn">not causal</span>`}</span><div class="t"><i style="width:${(v / imx) * 100}%"></i></div><span class="n">${v.toFixed(2)}</span></div>`).join("")}</div>
    <div class="ai-src">High accuracy is not the same as good advice: it leans on symptoms, so its what-if answers are wrong.</div></section>
  <section class="card c4 mcard"><h2>Causal hazard model <span class="tag">NumPy</span></h2><div class="sub">${esc(c.kind)}</div><div class="big">${auc(c.auc)}</div><div class="muted">held-out AUC using only discovered causes</div>
    <h2 style="margin-top:12px">Discovered parents of failure</h2><div class="chips">${[...parents].map((p) => `<span class="badge ok">${esc(label(p))}</span>`).join(" ") || "<span class='muted'>none yet</span>"}</div>
    <h2 style="margin-top:12px">Discovery engine</h2><div class="ai-body">${d.edges ?? "–"} causal links · ${d.bootstraps} bootstraps${d.metrics ? ` · precision <b>${pct(d.metrics.precision, 0)}</b>, recall <b>${pct(d.metrics.recall, 0)}</b> vs hidden truth` : ""}</div>
    <div class="ai-src">Retrained every 30 steps in ${m.train_s ?? "–"} s on a sliding 2,000-row window.</div></section>
  <section class="card c4 mcard"><h2>Neural SCM <span class="tag">ONNX</span></h2><div class="sub">Graph-masked MLP per node (24-12, tanh): nonlinear what-ifs that still respect the causal graph.</div>
    ${n ? `<div class="big">${n.r2_neural.toFixed(3)}</div><div class="muted">held-out R² (linear SCM ${n.r2_linear.toFixed(3)}) · ${n.nodes} nets · trained in ${n.train_s}s</div>`
      : `<div class="big muted">untrained</div><div class="muted">Train it once, then switch the what-if engine to “Neural SCM”.</div>`}
    <button class="btn primary" id="trainNN" style="margin-top:12px">${n ? "Retrain" : "Train"} neural SCM</button>
    <h2 style="margin-top:16px">Isolation Forest <span class="tag">ONNX</span></h2><div class="sub">${esc(iso.kind)} · ${iso.size_kb ?? "–"} KB</div><svg id="anomSpark" viewBox="0 0 300 60" style="width:100%;margin-top:6px"></svg></section>
  <section class="card c6"><h2>Is the twin honest? <span class="tag">calibration</span></h2><div class="sub">Every prediction is stored and later scored against what really happened.</div>
    ${cal.n ? `<div class="statrow" style="grid-template-columns:repeat(3,1fr)"><div class="stat"><div class="k">Verified predictions</div><div class="v">${cal.n}</div></div><div class="stat"><div class="k">Mean abs. error</div><div class="v">${pct(cal.mae, 1)}</div></div><div class="stat"><div class="k">Bias</div><div class="v">${cal.bias > 0 ? "+" : ""}${pct(cal.bias, 1)}</div></div></div><svg id="relChart" viewBox="0 0 300 200" style="width:100%;max-width:420px;display:block;margin:10px auto 0"></svg>`
      : `<div class="empty">Collecting: each risk forecast is verified ${S.state?.horizon ?? 15} steps later.</div>`}</section>
  <section class="card c6"><h2>Why several models?</h2><div class="ai-body" style="line-height:1.7">
    <p><b>Predict</b> with gradient boosting: best raw accuracy, but it cannot tell a cause from a symptom.</p>
    <p><b>Explain and act</b> with the causal model: slightly lower AUC, but every recommendation follows a real causal path.</p>
    <p><b>Warn early</b> with the Isolation Forest: it needs no failure labels, so it flags new failure modes.</p>
    <p><b>Go nonlinear</b> with the neural SCM: same graph, more flexible equations. All models are exported to ONNX, the same artefact an edge device would run.</p></div></section>`;
  $("#trainNN").onclick = async (e) => { e.target.disabled = true; e.target.textContent = "Training…"; try { const r = await api("/api/models/neural", { method: "POST" }); V2.neuralOk = true; toast(`Neural SCM trained: R² ${r.r2_neural.toFixed(3)}`); } catch (x) { toast(x.message); } renderModels(); };
  drawSpark();
  if (cal.n) drawRel(cal.bins);
}

function drawSpark() {
  const el = $("#anomSpark"); if (!el) return; el.innerHTML = "";
  const a = V2.anom; if (a.length < 2) { svg("text", { x: 0, y: 34, "font-size": 11, fill: "#5b667c" }, el).textContent = "streaming…"; return; }
  const x = (i) => (i / (a.length - 1)) * 300, y = (v) => 56 - v * 52;
  svg("line", { x1: 0, x2: 300, y1: y(0.8), y2: y(0.8), stroke: "rgba(255,93,108,.35)", "stroke-dasharray": "3 3" }, el);
  svg("polyline", { points: a.map((v, i) => `${x(i)},${y(v)}`).join(" "), fill: "none", stroke: "#fbbf24", "stroke-width": 1.8 }, el);
}

function drawRel(bins) {
  const el = $("#relChart"); el.innerHTML = "";
  const L = 34, B = 24, W = 300, H = 200, x = (v) => L + v * (W - L - 8), y = (v) => H - B - v * (H - B - 8);
  svg("line", { x1: x(0), y1: y(0), x2: x(1), y2: y(1), stroke: "rgba(148,163,184,.35)", "stroke-dasharray": "4 4" }, el);
  [0, 0.5, 1].forEach((v) => { svg("text", { x: x(v), y: H - 6, "text-anchor": "middle", "font-size": 10, fill: "#5b667c" }, el).textContent = pct(v, 0); svg("text", { x: L - 4, y: y(v) + 3, "text-anchor": "end", "font-size": 10, fill: "#5b667c" }, el).textContent = pct(v, 0); });
  svg("polyline", { points: bins.map((b) => `${x(b.pred)},${y(b.real)}`).join(" "), fill: "none", stroke: "#4fd1ff", "stroke-width": 2 }, el);
  bins.forEach((b) => svg("circle", { cx: x(b.pred), cy: y(b.real), r: 3 + Math.min(6, Math.sqrt(b.n)), fill: "rgba(79,209,255,.35)", stroke: "#4fd1ff" }, el));
  svg("text", { x: W - 8, y: 16, "text-anchor": "end", "font-size": 10, fill: "#8b97ad" }, el).textContent = "predicted (x) vs realised (y)";
}

/* ------------------------------------------------------------------ 3D / AR */
function renderTwin3d() {
  const el = $("#tab-twin3d");
  if (el.dataset.built) return;
  el.dataset.built = 1;
  el.innerHTML = `<section class="card c12"><div class="card-head"><div><h2>3D causal twin <span class="tag">WebXR</span></h2><div class="sub">Nodes glow with live values, edges pulse with causal strength. On an AR-capable phone, tap “Start AR” to place the twin on your desk.</div></div>
    <a class="btn" href="/ar?sid=${encodeURIComponent(SID)}" target="_blank">Open full screen ↗</a></div>
    <iframe class="frame3d" src="/ar?sid=${encodeURIComponent(SID)}&embed=1" allow="xr-spatial-tracking; fullscreen"></iframe></section>`;
}

/* ------------------------------------------------------------------ integrations */
async function renderIntegrations() {
  const el = $("#tab-integrations");
  const d = await api("/api/integrations");
  const on = d.channels.filter((c) => c.on).length;
  el.innerHTML = `
  <section class="card c8"><h2>Connected channels <span class="tag">${on}/${d.channels.length} live</span></h2>
    <div class="sub">Incidents open alerts on every live channel, with a one-tap “apply fix” on Slack and Telegram. Configure tokens in <span class="mono">.env</span>; nothing is hard-coded.</div>
    <div class="intg">${d.channels.map((c) => `<div class="it"><h3>${esc(c.name)} <span class="badge ${c.on ? "ok" : ""}">${c.on ? "● live" : "○ off"}</span></h3><p>${esc(c.role)}</p>${c.detail ? `<p class="mono" style="margin-top:4px">${esc(c.detail)}</p>` : ""}
      ${d.stats?.sent?.[c.id] ? `<p style="margin-top:4px">sent ${d.stats.sent[c.id]} · last ${ago(d.stats.last[c.id])}</p>` : ""}</div>`).join("")}</div></section>
  <section class="card c4"><h2>Alert policy</h2>
    <div class="statrow"><div class="stat"><div class="k">Threshold</div><div class="v">${pct(d.alert_threshold, 0)}</div></div><div class="stat"><div class="k">Cooldown</div><div class="v">${Math.round(d.cooldown_s / 60)} min</div></div>
    <div class="stat"><div class="k">Database</div><div class="v" style="font-size:13px">${esc(d.db)}</div></div><div class="stat"><div class="k">MQTT</div><div class="v" style="font-size:13px">${d.mqtt?.connected ? "connected" : "off"}</div></div></div>
    ${d.mqtt?.messages ? `<div class="ai-src">${d.mqtt.messages} MQTT messages received${d.mqtt.last ? ", last " + ago(d.mqtt.last) : ""}</div>` : ""}
    <button class="btn primary" id="testAlert" style="margin-top:14px;width:100%;justify-content:center">🔔 Send a test alert to all live channels</button>
    <a class="btn" href="/connect" target="_blank" style="margin-top:8px;width:100%;justify-content:center">📘 Developer guide: connect your system</a>
    <div class="ai-src">Failed sends: ${Object.entries(d.stats?.errors || {}).map(([k, v]) => `${esc(k)} ${v}`).join(", ") || "none"}</div></section>`;
  $("#testAlert").onclick = async (e) => {
    e.target.disabled = true;
    try { const r = await api("/api/integrations/test", { method: "POST" }); toast("Sent: " + r.sent); } catch (x) { toast(x.message); }
    setTimeout(renderIntegrations, 2500);
  };
}

const RENDER = { insights: renderInsights, incidents: renderIncidents, models: renderModels, twin3d: renderTwin3d, integrations: renderIntegrations };

/* ------------------------------------------------------------------ hooks from app.js */
window.onTickV2 = (m) => {
  V2.anom.push(m.anomaly || 0); if (V2.anom.length > 120) V2.anom.shift();
  if (V2.tab === "models") drawSpark();
  const b = $("#incBanner");
  if (m.incident) {
    b.innerHTML = `<span>🚨</span><span class="grow"><b>Incident #${esc(m.incident.id)}</b> open since t=${m.incident.t_start} · peak risk ${pct(m.incident.peak, 0)}. Alerts sent to live channels.</span><button class="btn sm" data-go="insights">Why?</button><button class="btn sm primary" data-fix="1">Fix it</button>`;
    b.classList.add("on");
  } else b.classList.remove("on");
};
window.onGraphV2 = () => { refreshMae(); loadHistory(); };
window.onLoadV2 = (st) => {
  V2.anom = []; V2.chat = []; S.graphOverride = null;
  $("#ttV").textContent = "live";
  document.querySelectorAll("#tab-insights,#tab-twin3d").forEach((e) => { delete e.dataset.built; e.innerHTML = ""; });
  loadHistory(); refreshMae();
  if (V2.tab !== "control") showTab(V2.tab);
  if (st.incident) window.onTickV2({ incident: st.incident, anomaly: st.anomaly });
};

async function refreshMae() {
  try { const m = await api("/api/models"); const c = m.calibration; $("#maeV").textContent = c && c.n ? pct(c.mae, 1) : "collecting"; } catch { /* ignore */ }
}

/* ------------------------------------------------------------------ graph time-travel */
async function loadHistory() {
  V2.hist = await api("/api/graph/history");
  const tt = $("#tt"), n = V2.hist.length;
  tt.max = Math.max(0, n - 1);
  if (!S.graphOverride) tt.value = tt.max;
  tt.disabled = n < 2;
}
$("#tt").oninput = debounce(async () => {
  const i = +$("#tt").value, h = V2.hist[i];
  if (!h || i === V2.hist.length - 1) { S.graphOverride = null; $("#ttV").textContent = "live"; }
  else { const g = await api(`/api/graph/version/${h.version}`); S.graphOverride = g.graph; $("#ttV").textContent = `v${h.version} · t=${h.t}`; }
  renderGraph(); renderAudit();
}, 120);

/* ------------------------------------------------------------------ wiring */
$("#tabs").onclick = (e) => { const b = e.target.closest("button[data-tab]"); if (b) showTab(b.dataset.tab); };
$("#incBanner").onclick = (e) => {
  if (e.target.closest("[data-fix]")) return fixIncident(e.target.closest("[data-fix]"));
  const b = e.target.closest("[data-go]"); if (b) showTab(b.dataset.go);
};
// One-click remedy: clear injected faults, apply the twin's own smallest fix, fast-forward so the loop closes.
async function fixIncident(btn) {
  if (!S.state?.controllable) return toast("This source is read-only: the twin can advise but not actuate.");
  btn.disabled = true; btn.textContent = "Fixing…";
  try {
    await api("/api/fault/clear", { method: "POST" });
    $("#faultList").querySelectorAll(".active").forEach((x) => x.classList.remove("active"));
    const r = await api(`/api/recommend?target=${+$("#target").value / 100}`);
    const best = r.recommendations.find((x) => x.feasible) || r.recommendations[0];
    if (best) await applyChanges({ [best.key]: best.signed_pct });
    toast(`Faults cleared${best ? `, applied ${chList({ [best.key]: best.signed_pct })}` : ""}. Fast-forwarding 2 hours to verify…`);
    await api("/api/fastforward?steps=120", { method: "POST" });
    await api("/api/incident/close", { method: "POST" });   // operator sign-off once faults are cleared and the fix is in
    $("#incBanner").classList.remove("on");
    toast("Incident resolved: faults cleared, fix applied, 2 hours verified");
    showTab("incidents");
  } catch (err) { toast("Fix failed: " + err.message); }
  btn.disabled = false; btn.textContent = "Fix it";
}
$("#engineSeg").onclick = (e) => {
  const b = e.target.closest("button"); if (!b) return;
  if (b.dataset.e === "neural" && !confirmNeural()) return;
  S.engine = b.dataset.e;
  $("#engineSeg").querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b));
  runWhatIf();
};
function confirmNeural() { if (V2.neuralOk) return true; api("/api/models").then((m) => { V2.neuralOk = !!m.neural; if (!m.neural) toast("Train the neural SCM first (Model zoo tab)."); else $("#engineSeg [data-e=neural]").click(); }); return false; }
$("#wiApply").onclick = () => {
  const ch = Object.fromEntries(Object.entries(S.changes).filter(([k, v]) => v && meta(k)?.role === "ctrl"));
  if (!Object.keys(ch).length) return toast("Move a controllable slider first.");
  applyChanges(ch);
};
// deep links: /#insights, /#models … open that tab (shareable, and used for README screenshots)
{ const h = location.hash.slice(1); if (RENDER[h]) V2.tab = h; }
window.addEventListener("hashchange", () => { const h = location.hash.slice(1); if (RENDER[h]) showTab(h); });
