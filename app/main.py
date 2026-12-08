"""FastAPI service: per-session twins, REST + WebSocket, closed-loop actions, AI insights,
integrations, ingestion (REST + MQTT), Prometheus metrics."""
import asyncio
import csv
import io
import json
import logging
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import numpy as np
from fastapi import Depends, FastAPI, Header, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest
from pydantic import BaseModel, Field

from . import db, ingest, insights, integrations, subscribers
from .config import settings
from .scenarios import CNC, SCENARIOS
from .simulator import Simulator
from .twin import Twin

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)   # request URLs can contain bot tokens: never log them
log = logging.getLogger("causaltwin")
STATIC = Path(__file__).resolve().parent.parent / "static"
TICK_SECONDS = 0.5
RELEARN_EVERY = 30
IDLE_PAUSE_S = 90
IDLE_EVICT_S = 1800

M_RISK = Gauge("causaltwin_failure_risk", "P(failure within horizon)", ["twin", "scenario"])
M_ANOM = Gauge("causaltwin_anomaly_score", "Isolation Forest anomaly score", ["twin", "scenario"])
M_EDGES = Gauge("causaltwin_causal_edges", "Discovered causal links", ["twin", "scenario"])
M_PREC = Gauge("causaltwin_discovery_precision", "Precision vs ground truth", ["twin", "scenario"])
M_MAE = Gauge("causaltwin_prediction_mae", "Mean abs error predicted vs realised risk", ["twin", "scenario"])
M_TWINS = Gauge("causaltwin_active_twins", "Twins in memory")
M_ALERTS = Counter("causaltwin_alerts_total", "Alerts fanned out", ["kind"])
M_ACTIONS = Counter("causaltwin_actions_total", "Interventions applied", ["source"])
M_RELEARN = Histogram("causaltwin_relearn_seconds", "Time to relearn the causal model")
M_HTTP = Histogram("causaltwin_http_seconds", "HTTP latency", ["path", "method"])


# ---------------------------------------------------------------- warm spares
# Building a twin (simulate a window, discover the graph, train + export the zoo) takes seconds on a small VM.
# Keep one ready-made twin per scenario so a visitor or a scenario switch gets one instantly; refill in the background.
SPARE, _building, _spare_lock = {}, set(), threading.Lock()


def _build(scid):
    tw = Twin(scid)
    tw.current_risk()
    return tw


def _refill(scid):
    with _spare_lock:
        if scid in SPARE or scid in _building:
            return
        _building.add(scid)

    def run():
        try:
            tw = _build(scid)
            with _spare_lock:
                SPARE[scid] = tw
        except Exception as e:                     # a failed spare only means the next switch builds inline
            log.warning("spare twin %s failed: %s", scid, e)
        finally:
            with _spare_lock:
                _building.discard(scid)
    threading.Thread(target=run, daemon=True, name=f"spare-{scid}").start()


def fresh_twin(scid):
    with _spare_lock:
        tw = SPARE.pop(scid, None)
    if tw is None:
        tw = _build(scid)
    tw.last_seen = time.time()
    _refill(scid)
    return tw


# ---------------------------------------------------------------- session pool
class Pool:
    def __init__(self):
        self.twins = {}            # twin id -> Twin
        self.session = {}          # session id -> twin id
        self.subs = {}             # twin id -> set(WebSocket)
        self.seen = {}             # twin id -> last time a client touched it
        self.counter = {}          # twin id -> steps since relearn
        self.speed = {}
        self.paused = set()
        self.lock = asyncio.Lock()
        self.last_alert = 0.0
        self.edge = None

    def get(self, sid):
        tid = self.session.get(sid)
        tw = self.twins.get(tid)
        if tw is None:
            tw = fresh_twin("cnc")
            self.attach(sid, tw)
        self.seen[tw.id] = time.time()
        return tw

    def attach(self, sid, tw):
        old = self.session.get(sid)
        self.twins[tw.id] = tw
        self.session[sid] = tw.id
        self.counter[tw.id] = 0
        self.seen[tw.id] = time.time()
        if old and old != tw.id and old != "edge" and old not in self.session.values():
            self.drop(old)
        self._evict()

    def drop(self, tid):
        self.twins.pop(tid, None)
        self.subs.pop(tid, None)
        self.seen.pop(tid, None)

    def _evict(self):
        now = time.time()
        for tid, t in list(self.seen.items()):
            if tid != "edge" and now - t > IDLE_EVICT_S:
                self.drop(tid)
        while len(self.twins) > settings.max_sessions:
            tid = min((k for k in self.seen if k != "edge"), key=self.seen.get)
            self.drop(tid)
        M_TWINS.set(len(self.twins))


P = Pool()


def sid_of(x_session: str | None = Header(None)):
    return (x_session or "default")[:64]


def twin_of(sid: str = Depends(sid_of)) -> Twin:
    return P.get(sid)


def require_key(x_api_key: str | None = Header(None)):
    import hmac
    if not x_api_key or not hmac.compare_digest(x_api_key, settings.api_key):
        raise HTTPException(401, "missing or invalid X-API-Key")


# ---------------------------------------------------------------- background work
async def send(tid, msg):
    data = json.dumps(msg, default=float)
    for ws in list(P.subs.get(tid, ())):
        try:
            await ws.send_text(data)
        except Exception:
            P.subs.get(tid, set()).discard(ws)


async def alert(kind, tw, inc):
    """Fan an incident out to every configured channel (global cooldown so a demo can't spam inboxes)."""
    try:
        if kind == "incident":
            if time.time() - P.last_alert < settings.alert_cooldown_s:
                return
            P.last_alert = time.time()
            inc["alerted"] = True
        elif not inc.get("alerted"):
            return
        rec = await asyncio.to_thread(tw.recommend, 0.5)
        ins = await asyncio.to_thread(insights.insight, tw, rec, 0)
        payload = {"risk": inc["peak"], "root_cause": inc["root_cause"], "plan": rec.get("plan") or _single_plan(rec),
                   "insight": ins["insight"], "text": f"Incident resolved after {inc.get('t_end', tw.t) - inc['t_start']} steps (peak {inc['peak']:.0%})."}
        msg = await integrations.broadcast(kind, tw, payload, inc)
        db.add_alert(twin=tw.id, scenario=tw.scn["id"], risk=inc["peak"], text=msg["title"], channels=integrations.STATS["sent"])
        M_ALERTS.labels(kind).inc()
        tw.note("alert", f"Alert sent: {msg['title']}", None)
    except Exception as e:
        log.warning("alert failed: %s", e)


async def _payload(tw, risk, rc, max_age=0):
    rec = await asyncio.to_thread(tw.recommend, 0.5)
    ins = await asyncio.to_thread(insights.insight, tw, rec, max_age)
    return {"risk": risk, "root_cause": rc, "plan": rec.get("plan") or _single_plan(rec), "insight": ins["insight"]}


async def personal_alert(tw, sub, kind, risk):
    """Warning / all-clear / test for one subscriber, rendered like the owner alerts."""
    try:
        if kind == "resolved":
            msg = integrations.compose("resolved", tw, {"text": f"{tw.scn['failure_label']} risk is back to {risk:.0%}, "
                                                            f"below your {sub['threshold']:.0%} threshold."})
        else:
            async with P.lock:
                rc = tw.root_cause()
            msg = integrations.compose("incident", tw, await _payload(tw, risk, rc, 60))
            msg["title"] = (f"⚠️ Early warning · {tw.scn['failure_label']} risk {risk:.0%} (your threshold {sub['threshold']:.0%}) · {tw.scn['name']}"
                            if kind == "warning" else f"🔔 Test alert · {tw.scn['failure_label']} risk {risk:.0%} · {tw.scn['name']}")
        res = await subscribers.deliver(sub, msg, kind)
        tw.note("alert", f"Personal {kind} sent to {sub['name']} via {', '.join(k for k, v in res.items() if v == 'sent') or 'no channel'}", None)
        return msg, res
    except Exception as e:
        log.warning("personal alert failed: %s", e)
        return None, {"error": str(e)}


def _single_plan(rec):
    r = next((x for x in rec.get("recommendations", []) if x["feasible"]), None)
    return {"changes": {r["key"]: r["signed_pct"]}, "p_after": r["p_after"], "cost": r["cost"]} if r else None


async def loop():
    while True:
        await asyncio.sleep(TICK_SECONDS)
        now = time.time()
        for tid, tw in list(P.twins.items()):
            active = P.subs.get(tid) or tid == "edge"
            if not active and now - P.seen.get(tid, 0) > IDLE_PAUSE_S:
                continue
            if tid in P.paused:
                continue
            async with P.lock:
                seen = tw.log[0]["ts"] if tw.log else 0
                before = tw.t
                row = tw.step(P.speed.get(tid, 1))
                P.counter[tid] = P.counter.get(tid, 0) + (tw.t - before)
                relearned = False
                if P.counter[tid] >= RELEARN_EVERY:
                    P.counter[tid] = 0
                    t0 = time.time()
                    await asyncio.to_thread(tw.relearn)
                    M_RELEARN.observe(time.time() - t0)
                    relearned = True
                if tw.t == before and not relearned:
                    continue
                risk = tw.current_risk()
                ev = tw.check_incident(risk, settings.alert_threshold)
                if ev == "opened":
                    asyncio.create_task(alert("incident", tw, tw.incident))
                elif ev == "resolved":
                    asyncio.create_task(alert("resolved", tw, tw.last_incident))
                subs = subscribers.watchers(tid, P.session)
                for sub, kind in subscribers.crossings(subs, risk) if subs else ():
                    asyncio.create_task(personal_alert(tw, sub, kind, risk))
                if tw.t % 10 == 0:
                    db.add_risk([{"ts": now, "twin": tid, "scenario": tw.scn["id"], "t": tw.t, "risk": risk, "anomaly": tw.anomaly}])
                lbl = (tid, tw.scn["id"])
                M_RISK.labels(*lbl).set(risk)
                M_ANOM.labels(*lbl).set(tw.anomaly)
                new_log = [e for e in tw.log if e["ts"] > seen]
                msg = {"type": "tick", "t": tw.t, "row": np.round(row, 4).tolist(), "risk": risk, "anomaly": tw.anomaly,
                       "log": new_log[::-1], "incident": tw.incident and {k: v for k, v in tw.incident.items() if k in ("id", "t_start", "peak", "status")}}
                if relearned:
                    g = tw.model.graph(tw.truth())
                    msg.update(graph=g, version=tw.version)
                    M_EDGES.labels(*lbl).set(len(g["edges"]))
                    if g.get("metrics"):
                        M_PREC.labels(*lbl).set(g["metrics"]["precision"])
                    cal = tw.calibration()
                    if cal.get("mae") is not None:
                        M_MAE.labels(*lbl).set(cal["mae"])
            await send(tid, msg)
        P._evict()


async def apply_token(tok, source):
    a = integrations.take_action(tok)
    if not a:
        return "This action expired or was already used."
    tw = P.twins.get(a["twin"])
    if tw is None:
        return "That twin is no longer running."
    async with P.lock:
        try:
            act = await asyncio.to_thread(tw.apply, a["changes"], source)
        except ValueError as e:
            return str(e)
    M_ACTIONS.labels(source).inc()
    await integrations.ledger("action", tw, f"Applied via {source}", json.dumps(a["changes"]))
    return f"Applied {', '.join(f'{k} {v:+.1f}%' for k, v in a['changes'].items())}. Predicted risk {act['p_base']:.0%} → {act['p_pred']:.0%}. Verifying."


def tg_status():
    tw = P.twins.get("edge") or next(iter(P.twins.values()), None)
    if tw is None:
        return "No twin running."
    rec = tw.recommend(0.5)
    ins = insights.insight(tw, rec)["insight"]
    return f"<b>{tw.scn['name']}</b>\n{ins['headline']}\n" + "\n".join("→ " + a for a in ins["next_actions"][:3])


def _ensure_edge():
    if P.edge is None:
        scn = {**CNC, "id": "edge", "name": "CNC-01 (edge, live)", "domain": "Manufacturing · MQTT/REST", "faults": {}}
        P.edge = Twin(external=scn, name="edge")
        P.edge.current_risk()
        P.twins["edge"] = P.edge
        P.counter["edge"] = 0
    return P.edge


@asynccontextmanager
async def lifespan(app):
    db.init()
    for scid in SCENARIOS:
        _refill(scid)
    tasks = [asyncio.create_task(loop())]
    if settings.telegram_token:
        tasks.append(asyncio.create_task(integrations.telegram_poll(apply_token, tg_status)))
    if settings.mqtt_host:
        edge = await asyncio.to_thread(_ensure_edge)
        ingest.start(edge.push)
    log.info("CausalTwin ready · db=%s · integrations=%s", db.kind(),
             [i["id"] for i in integrations.status() if i.get("on")])
    yield
    for t in tasks:
        t.cancel()


app = FastAPI(title="CausalTwin", version="2.0.0", lifespan=lifespan,
              description="Causal digital twin: discovery, do-interventions, smallest-fix recommendations, closed-loop verification.")


# ---------------------------------------------------------------- middleware: rate limit + metrics
_bucket = {}


@app.middleware("http")
async def guard(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api/"):
        ip = request.headers.get("x-forwarded-for", request.client.host if request.client else "?").split(",")[-1].strip()   # last hop = added by our proxy
        tokens, ts = _bucket.get(ip, (60.0, time.time()))
        tokens = min(60.0, tokens + (time.time() - ts) * 20)
        if tokens < 1:
            return JSONResponse({"detail": "rate limit exceeded"}, status_code=429)
        _bucket[ip] = (tokens - 1, time.time())
    t0 = time.time()
    resp = await call_next(request)
    route = request.scope.get("route")
    M_HTTP.labels(getattr(route, "path", "other"), request.method).observe(time.time() - t0)
    return resp


# ---------------------------------------------------------------- request models
class WhatIf(BaseModel):
    changes: dict[str, float] = Field(default_factory=dict, description="variable key -> percent change, e.g. {'feed_rate': -7}")
    horizon: int = Field(15, ge=5, le=60)
    engine: str = Field("linear", pattern="^(linear|neural)$")


class Apply(BaseModel):
    changes: dict[str, float]


class Control(BaseModel):
    paused: bool | None = None
    speed: int | None = Field(None, ge=1, le=20)


class Chat(BaseModel):
    question: str = Field(..., min_length=2, max_length=500)


class Ingest(BaseModel):
    rows: list[dict[str, float]] = Field(..., min_length=1, max_length=5000)


# ---------------------------------------------------------------- core API
@app.get("/api/health")
def health():
    return {"ok": True, "twins": len(P.twins), "db": db.kind(), "version": app.version}


@app.get("/api/scenarios")
def scenarios():
    out = [{"id": s["id"], "name": s["name"], "domain": s["domain"]} for s in SCENARIOS.values()]
    if P.edge is not None:
        out.append({"id": "edge", "name": P.edge.scn["name"], "domain": P.edge.scn["domain"]})
    return out


@app.post("/api/scenario/{scid}")
async def switch(scid: str, sid: str = Depends(sid_of)):
    if scid == "edge":
        if P.edge is None:
            raise HTTPException(404, "no live edge stream: configure MQTT or POST to /api/ingest/edge")
        P.session[sid] = "edge"
        return {"ok": True}
    if scid not in SCENARIOS:
        raise HTTPException(404, "unknown scenario")
    tw = await asyncio.to_thread(fresh_twin, scid)
    async with P.lock:
        P.attach(sid, tw)
    return {"ok": True}


@app.get("/api/state")
async def state(tw: Twin = Depends(twin_of)):
    async with P.lock:
        snap = tw.snapshot()
    snap["paused"], snap["speed"] = tw.id in P.paused, P.speed.get(tw.id, 1)
    snap["shared"] = tw.id == "edge"
    return snap


@app.post("/api/whatif")
async def whatif(body: WhatIf, tw: Twin = Depends(twin_of)):
    bad = [k for k in body.changes if k not in tw.idx]
    if bad:
        raise HTTPException(422, f"unknown variables: {bad}")
    async with P.lock:
        return await asyncio.to_thread(tw.whatif, body.changes, body.horizon, body.engine)


@app.get("/api/recommend")
async def recommend(target: float = 0.5, tw: Twin = Depends(twin_of)):
    async with P.lock:
        return await asyncio.to_thread(tw.recommend, min(max(target, 0.1), 0.9))


@app.get("/api/causation")
async def causation(tw: Twin = Depends(twin_of)):
    async with P.lock:
        return await asyncio.to_thread(tw.correlation_vs_causation)


@app.post("/api/apply")
async def apply(body: Apply, tw: Twin = Depends(twin_of)):
    bad = [k for k in body.changes if k not in tw.idx]
    if bad:
        raise HTTPException(422, f"unknown variables: {bad}")
    async with P.lock:
        try:
            act = await asyncio.to_thread(tw.apply, body.changes, "ui")
        except ValueError as e:
            raise HTTPException(409, str(e))
    M_ACTIONS.labels("ui").inc()
    asyncio.create_task(integrations.ledger("action", tw, "Applied via dashboard", json.dumps(body.changes)))
    return {k: v for k, v in act.items() if k != "db_id"}


@app.get("/api/rootcause")
async def rootcause(t: int | None = None, tw: Twin = Depends(twin_of)):
    async with P.lock:
        return tw.root_cause(t)


@app.get("/api/insight")
async def insight(tw: Twin = Depends(twin_of)):
    async with P.lock:
        rec = await asyncio.to_thread(tw.recommend, 0.5)
    return await asyncio.to_thread(insights.insight, tw, rec)


@app.post("/api/chat")
async def chat(body: Chat, tw: Twin = Depends(twin_of)):
    async with P.lock:
        rec = await asyncio.to_thread(tw.recommend, 0.5)
    return await asyncio.to_thread(insights.chat, tw, rec, body.question)


@app.get("/api/models")
async def models(tw: Twin = Depends(twin_of)):
    return tw.models()


@app.post("/api/models/neural")
async def train_neural(tw: Twin = Depends(twin_of)):
    if tw.zoo is None:
        raise HTTPException(503, "model zoo unavailable")
    card = await asyncio.to_thread(tw.zoo.train_neural)
    return card


@app.get("/api/graph/history")
def graph_history(tw: Twin = Depends(twin_of)):
    return [{"version": g["version"], "t": g["t"], "edges": len(g["graph"]["edges"])} for g in tw.graph_hist]


@app.get("/api/graph/version/{v}")
def graph_version(v: int, tw: Twin = Depends(twin_of)):
    g = next((g for g in tw.graph_hist if g["version"] == v), None)
    if g is None:
        raise HTTPException(404, "version not kept")
    return g


@app.get("/api/incidents")
def incidents(tw: Twin = Depends(twin_of)):
    cur = tw.incident and {k: v for k, v in tw.incident.items() if k != "db_id"}
    hist = [{k: v for k, v in r.items() if k != "external"} for r in db.recent("incidents", scenario=tw.scn["id"], limit=25)]
    live = tw.incident and tw.incident.get("db_id")
    for h in hist:                                 # "open" rows left by twins that were since closed or evicted
        if h.get("status") == "open" and h.get("id") != live:
            h["status"] = "ended"
    fails = [{"t": e["t"], "ts": e["ts"]} for e in tw.log if e["kind"] == "failure"][:20]
    return {"current": cur, "history": hist, "failures": fails}


@app.post("/api/fault/{name}")
async def fault(name: str, tw: Twin = Depends(twin_of)):
    if name != "clear" and name not in tw.scn.get("faults", {}):
        raise HTTPException(404, "unknown fault")
    async with P.lock:
        tw.inject(name)
    return {"ok": True}


@app.post("/api/incident/close")
async def incident_close(tw: Twin = Depends(twin_of)):
    """Operator sign-off after Fix it: faults cleared and the fix applied, so the incident is closed."""
    async with P.lock:
        ev = tw.close_incident("resolved by Fix it")
    if ev:
        asyncio.create_task(alert("resolved", tw, tw.last_incident))
        await send(tw.id, {"type": "reset"})
    return {"ok": True, "closed": bool(ev)}


@app.post("/api/fastforward")
async def fastforward(steps: int = 120, tw: Twin = Depends(twin_of)):
    if not tw.controllable:
        raise HTTPException(409, "fast-forward needs a simulated source")
    steps = min(max(steps, 10), 600)
    th = settings.alert_threshold
    async with P.lock:
        events = []
        for _ in range(steps // 10):
            tw.step(10)
            events.append(tw.check_incident(tw.current_risk(), th))
        await asyncio.to_thread(tw.relearn)
        risk = tw.current_risk()
        # A fast-forward with a fault injected is the demo of "break it": if risk is clearly elevated, open the
        # incident now instead of waiting for three more live ticks above the line.
        faulty = bool(tw.sim and tw.sim.active_faults)
        # Same for the way back: faults cleared and risk under the line closes the incident at once.
        events.append(tw.check_incident(risk, th, force=(faulty and risk >= th - 0.35) if tw.incident is None
                                        else (not faulty and risk < th)))
    for ev in events:
        if ev == "opened" and tw.incident:
            asyncio.create_task(alert("incident", tw, tw.incident))
        elif ev == "resolved" and tw.last_incident:
            asyncio.create_task(alert("resolved", tw, tw.last_incident))
    await send(tw.id, {"type": "reset"})
    return {"ok": True}


@app.post("/api/control")
async def control(body: Control, tw: Twin = Depends(twin_of)):
    if body.paused is not None:
        (P.paused.add if body.paused else P.paused.discard)(tw.id)
    if body.speed is not None:
        P.speed[tw.id] = body.speed
    return {"paused": tw.id in P.paused, "speed": P.speed.get(tw.id, 1)}


@app.get("/api/sample.csv", response_class=PlainTextResponse)
def sample():
    sim = Simulator(SCENARIOS["cnc"], seed=42)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(sim.keys)
    for _ in range(2000):
        row, _ = sim.step()
        w.writerow([f"{x:.4g}" for x in row])
    return PlainTextResponse(buf.getvalue(), headers={"Content-Disposition": "attachment; filename=cnc_sample.csv"})


@app.post("/api/upload")
async def upload(file: UploadFile, sid: str = Depends(sid_of)):
    raw = (await file.read(5_000_000)).decode("utf-8-sig", errors="replace")
    rows = list(csv.reader(io.StringIO(raw)))
    if len(rows) < 300:
        raise HTTPException(422, "need a header row and at least 300 time steps")
    header = [h.strip() for h in rows[0]]
    try:
        data = np.array([[float(x) for x in r] for r in rows[1:] if len(r) == len(header)])
    except ValueError:
        raise HTTPException(422, "all columns must be numeric")
    if data.shape[1] < 3 or data.shape[1] > 30:
        raise HTTPException(422, "use between 3 and 30 columns")
    names = [h.lower() for h in header]
    fcol = next((i for i, h in enumerate(names) if h in ("failure", "fail", "failed", "label", "target", "alarm")), len(header) - 1)
    if not set(np.unique(data[:, fcol])) <= {0.0, 1.0}:
        raise HTTPException(422, f"failure column '{header[fcol]}' must be 0/1")
    meta = []
    for i, h in enumerate(header):
        col = data[:, i]
        binary = set(np.unique(col)) <= {0.0, 1.0}
        role = "failure" if i == fcol else ("event" if binary else "ctrl")
        m = {"key": "failure" if i == fcol else h, "label": h.replace("_", " ").title(), "unit": "", "role": role,
             "nominal": float(col.mean()), "scale": float(col.std() or 1), "dp": 2, "cost": 1.0}
        if binary:
            m["rate"] = float(col.mean())
        meta.append(m)
    scn = {"id": "upload", "name": file.filename or "Uploaded dataset", "domain": "Your data", "step_label": "1 step",
           "failure_label": header[fcol].replace("_", " ").title(), "vars": meta, "faults": {}}
    tw = await asyncio.to_thread(Twin, None, {"scn": scn, "rows": data})
    tw.current_risk()
    async with P.lock:
        P.attach(sid, tw)
    return {"ok": True, "rows": len(data), "failure_column": header[fcol]}


# ---------------------------------------------------------------- integrations
@app.get("/api/integrations")
def integrations_status():
    from .ingest import STATUS as MQ
    return {"channels": integrations.status(), "stats": integrations.STATS, "mqtt": MQ, "db": db.kind(),
            "public_url": settings.public_url, "alert_threshold": settings.alert_threshold,
            "cooldown_s": settings.alert_cooldown_s, "edge": P.edge is not None}


_last_test = {"t": 0}


@app.post("/api/integrations/test")
async def integrations_test(tw: Twin = Depends(twin_of)):
    if time.time() - _last_test["t"] < 60:
        raise HTTPException(429, "one test alert per minute")
    _last_test["t"] = time.time()
    async with P.lock:
        rc = tw.root_cause()
        risk = tw.risk_hist[-1]["risk"] if tw.risk_hist else 0
    inc = {"peak": risk, "root_cause": rc, "t_start": tw.t}
    rec = await asyncio.to_thread(tw.recommend, 0.5)
    ins = await asyncio.to_thread(insights.insight, tw, rec, 0)
    msg = await integrations.broadcast("test", tw, {"risk": risk, "root_cause": rc, "plan": rec.get("plan") or _single_plan(rec),
                                                    "insight": ins["insight"]}, None)
    return {"sent": msg["title"], "stats": integrations.STATS}


# ---------------------------------------------------------------- personal alert subscriptions
def _watched(sub, sid):
    return P.edge if sub and sub["watch"] == "edge" and P.edge else P.get(sid)


@app.get("/api/alerts/me")
def alerts_me(sid: str = Depends(sid_of)):
    sub = subscribers.by_session(sid)
    tw = _watched(sub, sid)
    risk = tw.risk_hist[-1]["risk"] if tw.risk_hist else tw.current_risk()
    return {"sub": subscribers.public(sub), "risk": risk, "system": tw.scn["name"], "failure": tw.scn["failure_label"],
            "faults": list(tw.scn.get("faults", {})), "edge": P.edge is not None,
            "channels": {"email": bool(settings.smtp_user and settings.smtp_pass), "telegram": bool(settings.telegram_token),
                         "bot": integrations.BOT.get("username")}}


@app.post("/api/alerts/me")
def alerts_save(body: dict, sid: str = Depends(sid_of)):
    try:
        sub = subscribers.upsert(sid, body)
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    return {"sub": subscribers.public(sub)}


@app.delete("/api/alerts/me")
def alerts_delete(sid: str = Depends(sid_of)):
    return {"removed": bool(subscribers.remove(sid=sid))}


@app.post("/api/alerts/test")
async def alerts_test(sid: str = Depends(sid_of)):
    sub = subscribers.by_session(sid)
    if not sub:
        raise HTTPException(404, "Save your alert settings first.")
    if not (sub.get("email") or sub.get("telegram_chat") or sub.get("slack") or sub.get("discord")):
        raise HTTPException(400, "Add at least one channel: an e-mail, Telegram, Slack or Discord.")
    why = subscribers.test_allowed(sub)
    if why:
        raise HTTPException(429, why)
    tw = _watched(sub, sid)
    risk = tw.risk_hist[-1]["risk"] if tw.risk_hist else 0
    msg, res = await personal_alert(tw, sub, "test", risk)
    return {"title": msg and msg["title"], "channels": res}


@app.get("/api/alerts/unsubscribe/{sub_id}", response_class=HTMLResponse)
def alerts_unsubscribe(sub_id: str, k: str = ""):
    gone = subscribers.remove(sub_id=sub_id, key=k)
    text = "You're unsubscribed. No more CausalTwin alerts." if gone else "This link is no longer valid (already unsubscribed?)."
    return f"""<!doctype html><meta name=viewport content="width=device-width"><body style="font-family:Segoe UI,Arial;background:#05070d;color:#e5e7eb;display:grid;place-items:center;height:90vh">
    <div style="text-align:center"><h2>🔕 {text}</h2><a style="color:#4fd1ff" href="/">Back to CausalTwin</a></div>"""


@app.post("/api/integrations/slack/actions")
async def slack_actions(request: Request):
    body = await request.body()
    if not integrations.verify_slack(body, request.headers.get("x-slack-request-timestamp", ""),
                                     request.headers.get("x-slack-signature", "")):
        raise HTTPException(401, "bad Slack signature")
    from urllib.parse import parse_qs
    try:
        payload = json.loads(parse_qs(body.decode())["payload"][0])
    except (KeyError, ValueError):
        raise HTTPException(400, "expected a Slack interaction payload")
    act = (payload.get("actions") or [{}])[0]
    text = await apply_token(act.get("value", ""), "slack") if act.get("action_id") == "apply" else "Ignored."
    return {"response_type": "in_channel", "replace_original": False, "text": f"{payload.get('user', {}).get('name', 'someone')}: {text}"}


# ---------------------------------------------------------------- ingestion (machines)
@app.post("/api/ingest/{name}", dependencies=[Depends(require_key)])
async def ingest_rows(name: str, body: Ingest):
    if name != "edge":
        raise HTTPException(404, "only the 'edge' stream is provisioned")
    edge = await asyncio.to_thread(_ensure_edge)
    for r in body.rows:
        edge.push(r)
    return {"accepted": len(body.rows), "queued": len(edge.inbox)}


@app.get("/metrics")
def metrics(request: Request):
    tok = settings.metrics_token
    if tok:
        import base64
        import hmac
        auth = request.headers.get("authorization", "")
        given = auth[7:] if auth.lower().startswith("bearer ") else ""
        if auth.lower().startswith("basic "):
            try:
                given = base64.b64decode(auth[6:]).decode().split(":", 1)[1]
            except Exception:
                given = ""
        if not hmac.compare_digest(given, tok):
            return Response(status_code=401, headers={"WWW-Authenticate": "Basic"})
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


# ---------------------------------------------------------------- websocket + pages
@app.websocket("/ws")
async def ws(sock: WebSocket):
    await sock.accept()
    sid = (sock.query_params.get("sid") or "default")[:64]
    tw = P.get(sid)
    tid = tw.id
    P.subs.setdefault(tid, set()).add(sock)
    try:
        while True:
            await asyncio.wait_for(sock.receive_text(), timeout=3600)
    except (WebSocketDisconnect, asyncio.TimeoutError, Exception):
        P.subs.get(tid, set()).discard(sock)


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/connect")
def connect_page():
    return FileResponse(STATIC / "connect.html")


@app.get("/ar")
def ar_page():
    return FileResponse(STATIC / "ar.html")
