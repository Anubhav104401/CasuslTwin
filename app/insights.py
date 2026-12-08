"""AI insights in the style of a trading app: tickers with deltas, then a narrative and next actions.

Every number comes from the engine (`facts`). The LLM (Gemini) only narrates that fact sheet ("grounded
generation"), so it cannot invent metrics. Without an API key a deterministic writer produces the same structure.
"""
import json
import logging
import re
import time

import httpx
import numpy as np

from .config import settings

log = logging.getLogger("causaltwin.ai")
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
_cache = {}
FALLBACK_MODEL = "gemini-flash-lite-latest"


def _pct(a, b):
    return None if b in (0, None) or a is None else (a - b) / abs(b)


def facts(tw, rec=None):
    """Numbers only. Window = last 60 steps vs the 60 before."""
    m = tw.model
    data = np.array(tw.data)
    H = 60
    rh = [r["risk"] for r in tw.risk_hist]
    risk_now = rh[-1] if rh else None
    risk_prev = rh[-H] if len(rh) >= H else (rh[0] if rh else None)
    fails_now = int(data[-H:, tw.fi].sum())
    fails_prev = int(data[-2 * H:-H, tw.fi].sum())
    movers = []
    for i, meta in enumerate(tw.meta):
        if meta["role"] in ("event", "failure"):
            continue
        now, prev = data[-5:, i].mean(), data[-H - 5:-H, i].mean()
        movers.append({"key": meta["key"], "label": meta["label"], "unit": meta["unit"], "now": round(float(now), meta["dp"]),
                       "delta_sigma": round(float((now - prev) / m.sd[i]), 2), "delta_pct": _pct(float(now), float(prev)),
                       "causal": bool(m.paths(i)), "role": meta["role"]})
    movers.sort(key=lambda x: -abs(x["delta_sigma"]))
    slope = float(np.polyfit(np.arange(len(rh[-30:])), rh[-30:], 1)[0]) if len(rh) >= 10 else 0.0
    rc = tw.root_cause()
    cal = tw.calibration()
    best = None
    if rec and rec.get("recommendations"):
        r = next((x for x in rec["recommendations"] if x["feasible"]), rec["recommendations"][0])
        best = {"lever": r["label"], "direction": r["direction"], "pct": r["pct"], "risk_after": round(r["p_after"], 3),
                "from": r["from"], "to": r["to"], "unit": r["unit"]}
    discoveries = [e["text"] for e in tw.log if e["kind"] in ("discovery", "pruned")][:3]
    g = m.graph(tw.truth())
    return {
        "system": tw.scn["name"], "domain": tw.scn["domain"], "failure": tw.scn["failure_label"], "step": tw.scn["step_label"],
        "risk_now": risk_now, "risk_1h_ago": risk_prev, "risk_change": _pct(risk_now, risk_prev), "risk_trend_per_step": slope,
        "alarms_last_hour": fails_now, "alarms_prev_hour": fails_prev, "alarm_change": _pct(fails_now, fails_prev),
        "anomaly_score": round(tw.anomaly, 3), "top_movers": movers[:4],
        "root_cause": [{"driver": d["label"], "sigma": round(d["z"], 2), "share_of_risk": round(d["shapley"], 3),
                        "upstream": [u["label"] for u in d["upstream"][:2]]} for d in rc["drivers"][:3]],
        "hazard_now": round(rc["hazard"], 4), "hazard_normal": round(rc["normal"], 4),
        "best_action": best, "combined_plan": (rec or {}).get("plan") and {k: rec["plan"][k] for k in ("changes", "p_after", "cost")},
        "negligible_levers": [n["label"] for n in (rec or {}).get("negligible", [])],
        "recent_graph_changes": discoveries, "causal_links": len(m.edges),
        "discovery_precision": (g.get("metrics") or {}).get("precision"),
        "prediction_error_mae": cal.get("mae"), "incident_open": tw.incident is not None,
        "verified_fixes": [{"pred": a["p_pred"], "real": a["p_real"]} for a in cal.get("acts", []) if a.get("p_real") is not None][-3:],
    }


def tickers(f):
    def t(label, value, delta=None, good_when_down=True, fmt="pct"):
        return {"label": label, "value": value, "delta": delta, "good_down": good_when_down, "fmt": fmt}
    out = [t("Failure risk (15 steps)", f["risk_now"], f["risk_change"]),
           t("Alarms this hour", f["alarms_last_hour"], f["alarm_change"], fmt="int"),
           t("Anomaly score", f["anomaly_score"], None),
           t("Hazard vs normal", f["hazard_now"] / max(f["hazard_normal"], 1e-9), None, fmt="x")]
    for mv in f["top_movers"][:3]:
        out.append({"label": mv["label"], "value": mv["now"], "unit": mv["unit"], "delta": mv["delta_pct"], "sigma": mv["delta_sigma"],
                    "fmt": "num", "causal": mv["causal"], "role": mv["role"], "good_down": None})
    return out


def template(f):
    """Deterministic writer: always available, same structure as the LLM output."""
    risk = f["risk_now"] or 0
    ch = f["risk_change"]
    mood = "elevated" if risk > 0.6 else "moderate" if risk > 0.3 else "low"
    arrow = "" if ch is None else (f" ({'▲' if ch > 0 else '▼'} {abs(ch):.0%} vs an hour ago)")
    rc = f["root_cause"]
    if rc and f["hazard_now"] > f["hazard_normal"] * 1.1 and rc[0]["share_of_risk"] > 0:
        up = f" pushed by {', '.join(rc[0]['upstream'])}" if rc[0]["upstream"] else ""
        tail = f"main driver: {rc[0]['driver']}{up}."
    else:
        tail = "hazard is at or below its normal level, no driver stands out."
    head = f"{f['failure']} risk is {mood} at {risk:.0%}{arrow}; {tail}"
    mv = f["top_movers"][0] if f["top_movers"] else None
    s = [head]
    if mv:
        s.append(f"Biggest mover: {mv['label']} {'+' if mv['delta_sigma'] > 0 else ''}{mv['delta_sigma']}σ in the last hour"
                 + ("" if mv["causal"] else " (a symptom, not a cause)" if mv["role"] == "sensor" else " (no causal path to failure)") + ".")
    s.append(f"Alarms: {f['alarms_last_hour']} this hour vs {f['alarms_prev_hour']} the hour before.")
    if f["recent_graph_changes"]:
        s.append("Structure change: " + f["recent_graph_changes"][0] + ".")
    nxt = []
    b = f["best_action"]
    if b:
        nxt.append(f"{b['direction'].capitalize()} {b['lever']} by {b['pct']}% ({b['from']} → {b['to']} {b['unit']}); predicted risk {b['risk_after']:.0%}.")
    if f["combined_plan"]:
        ch = ", ".join(f"{k} {v:+.1f}%" for k, v in f["combined_plan"]["changes"].items())
        nxt.append(f"Cheaper combined plan: {ch} → {f['combined_plan']['p_after']:.0%}.")
    if f["negligible_levers"]:
        nxt.append(f"Do not spend effort on {', '.join(f['negligible_levers'])}: negligible causal effect.")
    if f["anomaly_score"] > 0.8:
        nxt.append("Anomaly score is high: inspect sensors for drift before acting.")
    outlook = ("Rising" if f["risk_trend_per_step"] > 0.002 else "Falling" if f["risk_trend_per_step"] < -0.002 else "Stable") + \
              " risk trend over the last 30 steps."
    return {"headline": head, "summary": " ".join(s[1:]), "outlook": outlook, "next_actions": nxt, "engine": "template"}


PROMPT = """You are the reliability analyst inside CausalTwin, a causal digital twin of "{system}" ({domain}).
Write a short, punchy insight like a trading app's AI summary, for an operations manager.
Use ONLY the numbers in the JSON fact sheet. Never invent numbers. Percentages as whole numbers.
Distinguish causes from symptoms (top_movers with causal=false are symptoms).
Return strict JSON with keys: headline (max 22 words), summary (2-3 sentences), outlook (1 sentence),
next_actions (array of 2-4 imperative sentences, most impactful first).

FACT SHEET:
{facts}"""


def _gemini(prompt, temperature=0.4, json_mode=True):
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": temperature, **({"responseMimeType": "application/json"} if json_mode else {})}}
    # Busy (503), rate-limited (429) or slow (timeout) model: fall back to the lighter model once instead of the template.
    for model in (settings.gemini_model, FALLBACK_MODEL):
        last = model == FALLBACK_MODEL
        try:
            r = httpx.post(GEMINI_URL.format(model=model), json=body, timeout=25 if last else 15,
                           headers={"x-goog-api-key": settings.gemini_key})
        except httpx.TimeoutException:
            if last:
                raise
            continue
        if r.status_code not in (429, 503) or last:
            break
    r.raise_for_status()
    parts = r.json()["candidates"][0]["content"]["parts"]
    return "".join(p.get("text", "") for p in parts if not p.get("thought"))


def insight(tw, rec, max_age=45):
    """Cached per twin: the LLM is called at most once per `max_age` seconds per twin."""
    key = tw.id
    hit = _cache.get(key)
    if hit and time.time() - hit["at"] < max_age and hit["version"] == tw.version:
        return hit["data"]
    f = facts(tw, rec)
    out = template(f)
    if settings.gemini_key:
        try:
            txt = _gemini(PROMPT.format(system=f["system"], domain=f["domain"], facts=json.dumps(f, default=float)))
            j = json.loads(re.sub(r"^```(json)?|```$", "", txt.strip()))
            out = {**out, **{k: j[k] for k in ("headline", "summary", "outlook", "next_actions") if k in j}, "engine": "gemini"}
        except Exception as e:
            log.warning("gemini insight failed, using template: %s", e)
            out["engine"] = "template (LLM unavailable)"
    data = {"insight": out, "tickers": tickers(f), "facts": f, "generated": time.time()}
    _cache[key] = {"at": time.time(), "version": tw.version, "data": data}
    return data


CHAT = """You are CausalTwin's assistant for "{system}". Answer the operator's question in at most 120 words,
grounded ONLY in the JSON context (causal graph edges, recommendations, facts). If the context does not contain
the answer, say so. Prefer concrete numbers from the context. Mention whether something is a cause or a symptom.

CONTEXT:
{ctx}

QUESTION: {q}"""


def chat(tw, rec, question):
    f = facts(tw, rec)
    edges = [f"{e['src']} -> {e['dst']} (beta {e['beta']}, lag {e['lag']}, stability {e['stability']})" for e in tw.model.graph()["edges"]]
    ctx = {"facts": f, "causal_edges": edges,
           "recommendations": [{k: r[k] for k in ("label", "direction", "pct", "p_after", "feasible")} for r in rec["recommendations"]]}
    if settings.gemini_key:
        try:
            return {"answer": _gemini(CHAT.format(system=f["system"], ctx=json.dumps(ctx, default=float), q=question[:500]),
                                      temperature=0.3, json_mode=False).strip(), "engine": "gemini"}
        except Exception as e:
            log.warning("gemini chat failed: %s", e)
    return {"answer": _rule_answer(question, f, tw), "engine": "template"}


def _rule_answer(q, f, tw):
    ql = q.lower()
    t = template(f)
    if any(w in ql for w in ("why", "cause", "root")):
        rc = f["root_cause"]
        return "Main causal drivers right now: " + "; ".join(
            f"{d['driver']} ({d['sigma']:+.1f}σ, {d['share_of_risk']:.0%} of hazard" + (f", driven by {', '.join(d['upstream'])}" if d["upstream"] else "") + ")"
            for d in rc) + "."
    if any(w in ql for w in ("do", "fix", "should", "recommend", "action")):
        return " ".join(t["next_actions"]) or "No lever currently reaches the target."
    for m in tw.meta:
        if m["label"].lower() in ql or m["key"] in ql:
            i = tw.idx[m["key"]]
            ex = tw._explain(i)["text"] if m["role"] not in ("failure",) else ""
            return f"{m['label']}: corr. with failure {tw.model.corr.get(i, 0):+.2f}. {ex}"
    return t["headline"] + " " + t["summary"] + " (Set GEMINI_API_KEY for free-form answers.)"
