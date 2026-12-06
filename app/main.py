"""FastAPI service: REST for analysis, one WebSocket for the live stream."""
import asyncio
import csv
import io
import json
from contextlib import asynccontextmanager
from pathlib import Path

import numpy as np
from fastapi import FastAPI, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .scenarios import SCENARIOS
from .simulator import Simulator
from .twin import Twin

STATIC = Path(__file__).resolve().parent.parent / "static"
TICK_SECONDS = 0.5
RELEARN_EVERY = 30


class State:
    twin: Twin = None
    clients: set = set()
    lock = asyncio.Lock()
    speed = 1
    paused = False


S = State()


async def broadcast(msg):
    dead = []
    data = json.dumps(msg)
    for ws in list(S.clients):
        try:
            await ws.send_text(data)
        except Exception:
            dead.append(ws)
    for ws in dead:
        S.clients.discard(ws)


async def loop():
    since = 0
    while True:
        await asyncio.sleep(TICK_SECONDS)
        if S.paused:
            continue
        async with S.lock:
            tw = S.twin
            seen = tw.log[0]["ts"] if tw.log else 0
            row = tw.step(S.speed)
            since += S.speed
            relearned = False
            if since >= RELEARN_EVERY:
                since = 0
                await asyncio.to_thread(tw.relearn)
                relearned = True
            risk = tw.current_risk()
            new_log = [e for e in tw.log if e["ts"] > seen]
            msg = {"type": "tick", "t": tw.t, "row": np.round(row, 4).tolist(), "risk": risk, "log": new_log[::-1]}
            if relearned:
                msg["graph"] = tw.model.graph(tw.truth())
                msg["version"] = tw.version
        await broadcast(msg)


@asynccontextmanager
async def lifespan(app):
    S.twin = await asyncio.to_thread(Twin, "cnc")
    S.twin.current_risk()
    task = asyncio.create_task(loop())
    yield
    task.cancel()


app = FastAPI(title="CausalTwin", version="1.0.0", lifespan=lifespan)


class WhatIf(BaseModel):
    changes: dict[str, float] = Field(default_factory=dict, description="variable key -> percent change, e.g. {'feed_rate': -7}")
    horizon: int = Field(15, ge=5, le=60)


class Control(BaseModel):
    paused: bool | None = None
    speed: int | None = Field(None, ge=1, le=20)


@app.get("/api/health")
def health():
    return {"ok": True, "t": S.twin.t if S.twin else None}


@app.get("/api/scenarios")
def scenarios():
    return [{"id": s["id"], "name": s["name"], "domain": s["domain"]} for s in SCENARIOS.values()]


@app.post("/api/scenario/{sid}")
async def switch(sid: str):
    if sid not in SCENARIOS:
        raise HTTPException(404, "unknown scenario")
    tw = await asyncio.to_thread(Twin, sid)
    async with S.lock:
        S.twin = tw
        tw.current_risk()
    await broadcast({"type": "reset"})
    return {"ok": True}


@app.get("/api/state")
async def state():
    async with S.lock:
        snap = S.twin.snapshot()
        snap["paused"], snap["speed"] = S.paused, S.speed
        return snap


@app.post("/api/whatif")
async def whatif(body: WhatIf):
    async with S.lock:
        bad = [k for k in body.changes if k not in S.twin.idx]
        if bad:
            raise HTTPException(422, f"unknown variables: {bad}")
        return await asyncio.to_thread(S.twin.whatif, body.changes, body.horizon)


@app.get("/api/recommend")
async def recommend(target: float = 0.5):
    async with S.lock:
        return await asyncio.to_thread(S.twin.recommend, min(max(target, 0.1), 0.9))


@app.get("/api/causation")
async def causation():
    async with S.lock:
        return await asyncio.to_thread(S.twin.correlation_vs_causation)


@app.post("/api/fault/{name}")
async def fault(name: str):
    async with S.lock:
        if name != "clear" and name not in S.twin.scn.get("faults", {}):
            raise HTTPException(404, "unknown fault")
        S.twin.inject(name)
    return {"ok": True}


@app.post("/api/fastforward")
async def fastforward(steps: int = 120):
    steps = min(max(steps, 10), 600)
    async with S.lock:
        S.twin.step(steps)
        await asyncio.to_thread(S.twin.relearn)
        S.twin.current_risk()
    await broadcast({"type": "reset"})
    return {"ok": True}


@app.post("/api/control")
async def control(body: Control):
    if body.paused is not None:
        S.paused = body.paused
    if body.speed is not None:
        S.speed = body.speed
    return {"paused": S.paused, "speed": S.speed}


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
async def upload(file: UploadFile):
    raw = (await file.read()).decode("utf-8-sig", errors="replace")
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
    async with S.lock:
        S.twin = tw
        tw.current_risk()
    await broadcast({"type": "reset"})
    return {"ok": True, "rows": len(data), "failure_column": header[fcol]}


@app.websocket("/ws")
async def ws(sock: WebSocket):
    await sock.accept()
    S.clients.add(sock)
    try:
        while True:
            await sock.receive_text()
    except WebSocketDisconnect:
        S.clients.discard(sock)


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")
