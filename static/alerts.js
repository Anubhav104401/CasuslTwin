/* Personal alerts: anyone can route this twin's warnings to their own e-mail, Telegram, Slack or Discord. */
"use strict";
(() => {
  const A = { me: null, open: false, timer: null, watchUntil: 0, seen: 0 };
  const form = $("#alertForm");
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const CH = { email: "📧 e-mail", telegram: "✈️ Telegram", slack: "💬 Slack", discord: "🎮 Discord" };

  function fill(sub) {
    if (!sub) return;
    form.name.value = sub.name === "there" ? "" : sub.name;
    form.email.value = sub.email || "";
    form.slack.value = "";
    form.slack.placeholder = sub.slack ? "✓ saved (paste a new URL to replace)" : "https://hooks.slack.com/services/…";
    form.discord.value = "";
    form.discord.placeholder = sub.discord ? "✓ saved (paste a new URL to replace)" : "https://discord.com/api/webhooks/…";
    form.threshold.value = Math.round(sub.threshold * 100);
    form.resolved.checked = sub.resolved;
    form.querySelector(`[name=watch][value=${sub.watch}]`).checked = true;
  }

  function render() {
    const m = A.me; if (!m) return;
    const sub = m.sub;
    const thr = +form.threshold.value / 100;
    $("#thrVal").textContent = Math.round(thr * 100) + "%";
    $("#abThr").textContent = `your ${Math.round(thr * 100)}% line`;
    $("#abMark").style.left = thr * 100 + "%";
    $("#abSys").textContent = `${m.system} · P(${m.failure.toLowerCase()})`;
    $("#abRisk").textContent = pct(m.risk, 0);
    $("#abRisk").style.color = riskColor(m.risk);
    $("#abFill").style.width = Math.min(100, m.risk * 100) + "%";
    $("#abFill").style.background = riskColor(m.risk);
    $("#watchEdge").style.display = m.edge ? "" : "none";
    // telegram
    const tg = $(".ab-tg");
    tg.style.display = m.channels.telegram ? "" : "none";
    tg.classList.toggle("linked", !!sub?.telegram);
    $("#tgState").textContent = sub?.telegram ? "✓ Linked. Alerts arrive in your Telegram chat (send /stop there to unlink)."
      : (m.channels.bot ? `Opens @${m.channels.bot}` : "Opens our bot") + ": tap Start and this chat is linked to you.";
    $("#tgBtn").textContent = sub?.telegram ? "Re-link" : "Connect Telegram";
    // actions
    const hasCh = sub && (sub.email || sub.telegram || sub.slack || sub.discord);
    $("#alertTest").disabled = !hasCh;
    const canSim = hasCh && sub.watch === "mine" && m.faults.length;
    $("#alertSim").disabled = !canSim;
    $("#simHint").textContent = !sub ? "Save your settings first, then simulate a failure and watch the warning land."
      : !hasCh ? "Add an e-mail, Telegram, Slack or Discord first."
      : sub.watch === "edge" ? "You're watching the live edge machine: warnings arrive when the real device drifts. Switch to “my twin” to simulate one."
      : !m.faults.length ? "This data source can't take an injected fault (uploaded CSV). Switch scenario to simulate."
      : "Injects a real fault into your twin at 5× speed. When risk crosses your line, the causal engine finds the root cause and the warning (with the smallest fix) goes to every channel you set.";
    $("#alertDel").hidden = !sub;
    $("#alertSave").textContent = sub ? "Save changes" : "Save & subscribe";
    // log
    const log = sub?.log || [];
    $("#alertLog").innerHTML = log.length ? log.map((e) => `<div class="aev"><b>${esc(e.title)}</b>
      <span class="muted">${new Date(e.ts * 1000).toLocaleTimeString()} · ${e.kind}</span><br>
      ${Object.entries(e.channels).map(([k, v]) => `<span class="ch ${v === "sent" ? "" : "bad"}">${CH[k] || k} ${v === "sent" ? "✓" : "· " + esc(v)}</span>`).join("") || '<span class="ch bad">no channel</span>'}</div>`).join("")
      : '<div class="muted">Nothing sent yet.</div>';
    // floating button
    const fab = $("#alertFab");
    fab.classList.toggle("on", !!hasCh);
    fab.querySelector("b").textContent = hasCh ? (sub.name && sub.name !== "there" ? `Alerts on · ${sub.name}` : "Alerts on") : "Get alerts on your phone";
    fab.querySelector("small").textContent = hasCh ? `warning at ${Math.round(sub.threshold * 100)}% · ${[sub.email && "e-mail", sub.telegram && "Telegram", sub.slack && "Slack", sub.discord && "Discord"].filter(Boolean).join(" · ")}`
      : "e-mail · Telegram · Slack · Discord";
  }

  async function refresh(first) {
    try { A.me = await api("/api/alerts/me"); } catch { return; }
    const log = A.me.sub?.log || [];
    if (log[0] && A.seen && log[0].ts > A.seen && !A.open) toast(`🔔 Sent to you: ${log[0].title}`);
    A.seen = log[0]?.ts || A.seen || 1;
    if (first) fill(A.me.sub);
    render();
  }

  function schedule() {
    clearTimeout(A.timer);
    const fast = A.open || Date.now() < A.watchUntil;
    A.timer = setTimeout(async () => { await refresh(); schedule(); }, fast ? 2000 : 20000);
  }

  async function save() {
    const f = new FormData(form);
    const body = { name: f.get("name"), email: f.get("email"), slack: f.get("slack") || (A.me.sub?.slack ? "keep" : ""), discord: f.get("discord") || (A.me.sub?.discord ? "keep" : ""),
                   threshold: +f.get("threshold") / 100, resolved: form.resolved.checked, watch: f.get("watch") };
    const r = await api("/api/alerts/me", { method: "POST", body: JSON.stringify(body) });
    A.me.sub = r.sub; fill(r.sub); render();
    return r.sub;
  }

  $("#alertFab").onclick = async () => {
    A.open = true; $("#alertModal").classList.add("open");
    await refresh(!A.me); schedule();
  };
  $("#alertModal").addEventListener("click", (e) => {
    if (e.target.id === "alertModal" || e.target.hasAttribute("data-close")) { A.open = false; schedule(); }
  });
  form.threshold.oninput = render;
  form.onsubmit = async (e) => {
    e.preventDefault();
    try { await save(); $("#alertMsg").textContent = "✓ Saved"; toast("Alert settings saved"); }
    catch (err) { $("#alertMsg").textContent = "⚠ " + err.message; }
    setTimeout(() => ($("#alertMsg").textContent = ""), 4000);
  };
  $("#tgBtn").onclick = async (e) => {
    e.preventDefault();
    const w = window.open("about:blank", "_blank");
    try {
      const sub = await save();
      if (!sub.telegram_link) throw new Error("Telegram is not configured on this server");
      if (w) w.location = sub.telegram_link; else location.href = sub.telegram_link;
      $("#tgState").textContent = "Waiting for you to tap Start in Telegram…";
      A.watchUntil = Date.now() + 120000; schedule();
    } catch (err) { w && w.close(); $("#alertMsg").textContent = "⚠ " + err.message; }
  };
  $("#alertDel").onclick = async () => {
    await api("/api/alerts/me", { method: "DELETE" });
    form.reset(); A.me.sub = null; render(); toast("Unsubscribed");
  };
  $("#alertTest").onclick = async () => {
    const b = $("#alertTest"); b.disabled = true; b.textContent = "Sending…";
    try {
      await save();
      const r = await api("/api/alerts/test", { method: "POST" });
      const ok = Object.entries(r.channels).filter(([, v]) => v === "sent").map(([k]) => CH[k] || k);
      toast(ok.length ? `Test sent via ${ok.join(", ")}` : "Nothing was delivered, check the log");
      await refresh();
    } catch (err) { toast(err.message); }
    b.textContent = "📨 Send me a test alert now"; render();
  };
  $("#alertSim").onclick = async () => {
    try {
      await save();
      const f = A.me.faults[0];
      await api(`/api/fault/${f}`, { method: "POST" });
      await api("/api/control", { method: "POST", body: JSON.stringify({ paused: false, speed: 5 }) });
      document.querySelectorAll("#speed button").forEach((b) => b.classList.toggle("on", b.dataset.s === "5"));
      document.querySelector(`#faultList [data-f="${f}"]`)?.classList.add("active");
      A.watchUntil = Date.now() + 180000; schedule();
      toast("Fault injected at 5×. Watch the bar climb to your line…");
    } catch (err) { toast(err.message); }
  };

  refresh(true).then(() => {
    schedule();
    if (location.hash === "#alerts" || new URLSearchParams(location.search).has("alerts")) $("#alertFab").click();
  });
})();
