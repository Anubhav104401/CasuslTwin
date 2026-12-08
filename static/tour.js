/* Guided demo: a narrated, clickable walk through the whole story (about 3 minutes).
   Each step spotlights a card, performs the action itself and explains what to look at. */
"use strict";
const TOUR = { i: -1, busy: false };
const card = (sel) => document.querySelector(sel)?.closest(".card") || document.querySelector(sel);
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

const STEPS = [
  { title: "Meet the twin", tab: "control", spot: "#graph",
    text: "This is a live CNC spindle line. Every 30 steps the twin relearns <b>which variable causes which</b> from raw telemetry alone: the arrows on this graph were discovered, not drawn by hand. Ground-truth scoring (P/R in the strip above) proves it.",
    run: async () => { if (S.state.scenario.id !== "cnc") { await api("/api/scenario/cnc", { method: "POST" }); await load(); } } },
  { title: "Failure risk, right now", tab: "control", spot: "#gauge",
    text: "The gauge is the probability of a spindle failure in the next 15 steps, from 250 Monte Carlo simulations of the learned causal model. The anomaly score comes from an Isolation Forest running on ONNX Runtime." },
  { title: "The correlation trap", tab: "control", spot: "#cvc",
    text: "<b>Acoustic emission</b> is among the variables most correlated with failure. A normal ML model would say: make the machine quieter. The twin marks it <b>spurious</b>: it is a symptom of tool wear, not a cause." },
  { title: "Prove it with a what-if", tab: "control", spot: "#sliders",
    text: "We now force acoustic emission down 30%. The causal twin predicts <b>no change</b>, while the correlation-only gradient-boosting model predicts a big drop. Compare the two tiles under the chart.",
    run: async () => { S.sensors = true; $("#tgSensors").classList.add("on"); S.changes = { acoustic: -30 }; buildSliders(); await runWhatIf(); } },
  { title: "The smallest fix that works", tab: "control", spot: "#recs",
    text: "For every lever, the twin searches for the <b>smallest</b> change that halves the risk, and an optimiser looks for a cheaper two-lever plan. Levers with no causal path (conveyor speed) are flagged as negligible.",
    run: async () => { const best = S.recs?.recommendations?.find((x) => x.feasible); S.changes = best ? { [best.key]: Math.round(best.signed_pct) } : {}; S.sensors = false; $("#tgSensors").classList.remove("on"); buildSliders(); await runWhatIf(); } },
  { title: "Apply it to the live system", tab: "control", spot: "#log",
    text: "One click pushes the fix into the running machine. The twin records its prediction <b>and</b> replays the same random future without the fix, so in 15 steps we will know whether it really worked.",
    run: async () => { const p = S.recs?.plan?.changes || (() => { const b = S.recs?.recommendations?.find((x) => x.feasible); return b && { [b.key]: b.signed_pct }; })(); if (p) await applyChanges(p); } },
  { title: "Break the machine", tab: "control", spot: "#graph",
    text: "We inject <b>lubrication loss</b> (a brand-new physical cause: heat now drives vibration) and fast-forward two hours. Watch a new glowing arrow appear and the event stream log <i>New causal link</i>. That is the <b>dynamic</b> graph.",
    run: async () => { await api("/api/fault/lubrication_loss", { method: "POST" }); toast("Fault injected, fast-forwarding 2 hours…"); await api("/api/fastforward?steps=240", { method: "POST" }); await wait(1500); } },
  { title: "Incidents, verified fixes", tab: "incidents", spot: "#tab-incidents",
    text: "High risk opens an <b>incident</b> with its root cause and alerts Slack, Telegram, email, monday.com and Sheets, each with an <i>Apply fix</i> button. Below: every applied fix with <b>predicted vs realised vs without-fix</b> risk." },
  { title: "AI insight, stock-app style", tab: "insights", spot: "#tab-insights",
    text: "Tiles show what moved in the last hour (▲▼, σ, cause vs symptom). The AI highlight is written by Gemini <b>only from computed facts</b>, so it cannot invent numbers. The waterfall is an exact Shapley breakdown of the current hazard. Try asking the twin a question." },
  { title: "Accuracy is not advice", tab: "models", spot: "#tab-models",
    text: "The gradient-boosting model often has the <b>higher AUC</b>, yet it leans on symptoms. The causal model is slightly less accurate and far more useful. The calibration chart shows the twin's past forecasts against what really happened." },
  { title: "See it in 3D / AR", tab: "twin3d", spot: "#tab-twin3d",
    text: "The same live graph in three.js. On an AR-capable phone, open it full screen and tap <b>Start AR</b> to put the twin on your desk." },
  { title: "Plug in your own system", tab: "integrations", spot: "#tab-integrations",
    text: "Real machines stream in over REST or MQTT (HiveMQ), metrics go to Prometheus/Grafana, and the developer guide shows how to connect anything." },
  { title: "Now get the alert yourself", tab: "control", spot: "#alertFab",
    text: "Press <b>🔔 Get alerts on your phone</b>: add your e-mail or tap <b>Connect Telegram</b>, pick your own risk line, then <b>Simulate a failure</b>. The warning, with its root cause and smallest fix, lands on your phone. Thanks for watching!" },
];

function tourUI() {
  let el = document.getElementById("tourBox");
  if (!el) {
    el = document.createElement("div"); el.id = "tourBox"; el.className = "tourbox";
    document.body.appendChild(el);
    el.onclick = (e) => { const a = e.target.dataset.t; if (a === "next") tourGo(TOUR.i + 1); if (a === "prev") tourGo(TOUR.i - 1); if (a === "end") tourEnd(); };
  }
  return el;
}

async function tourGo(i) {
  if (TOUR.busy || i < 0) return;
  if (i >= STEPS.length) return tourEnd();
  TOUR.busy = true; TOUR.i = i;
  const s = STEPS[i], box = tourUI();
  document.querySelectorAll(".spot").forEach((e) => e.classList.remove("spot"));
  box.innerHTML = `<div class="tb-k">Guided demo · ${i + 1}/${STEPS.length}</div><h3>${s.title}</h3><p>${s.text}</p>
    <div class="tb-bar"><i style="width:${((i + 1) / STEPS.length) * 100}%"></i></div>
    <div class="tb-btns"><button class="btn sm" data-t="end">Exit</button><span><button class="btn sm" data-t="prev" ${i ? "" : "disabled"}>◂ Back</button>
    <button class="btn sm primary" data-t="next" disabled>working…</button></span></div>`;
  box.classList.add("on");
  try {
    if (s.tab && V2.tab !== s.tab) showTab(s.tab);
    if (s.run) await s.run();
    await wait(s.tab === "control" ? 150 : 900);
    const t = card(s.spot); if (t) { t.classList.add("spot"); t.scrollIntoView({ behavior: "smooth", block: "center" }); }
  } catch (e) { console.warn(e); }
  const nb = box.querySelector('[data-t="next"]'); nb.disabled = false; nb.textContent = i === STEPS.length - 1 ? "Finish ✓" : "Next ▸";
  TOUR.busy = false;
}

function tourEnd() {
  document.querySelectorAll(".spot").forEach((e) => e.classList.remove("spot"));
  tourUI().classList.remove("on"); TOUR.i = -1;
  if (V2.tab !== "control") showTab("control");
}

$("#tourBtn").onclick = () => tourGo(0);
document.addEventListener("keydown", (e) => { if (TOUR.i < 0) return; if (e.key === "ArrowRight") tourGo(TOUR.i + 1); if (e.key === "Escape") tourEnd(); });
if (new URLSearchParams(location.search).has("demo")) setTimeout(() => tourGo(0), 1500);
