"""The live digital twin: telemetry stream + causal model that keeps relearning, plus the
closed loop (apply -> verify), incidents with root cause, optimiser and graph time-travel."""
import copy
import itertools
import logging
import time
import uuid
from collections import deque

import numpy as np

from . import db
from .engine import CausalModel, _sig
from .scenarios import SCENARIOS
from .simulator import Simulator
from .zoo import ModelZoo

WINDOW = 2000
HORIZON = 15
log = logging.getLogger("causaltwin.twin")


class Twin:
    """source: a scenario id (live simulator), a dataset dict (CSV replay) or an external stream (MQTT / REST)."""

    def __init__(self, scenario="cnc", dataset=None, external=None, name=None):
        self.id = name or uuid.uuid4().hex[:10]
        self.t = 0
        self.log = deque(maxlen=120)
        self.risk_hist = deque(maxlen=400)
        self.graph_hist = deque(maxlen=80)
        self.calib = deque(maxlen=300)          # (t_pred, p_pred) waiting for realisation, then realised
        self.calib_done = deque(maxlen=300)
        self.pending_actions = []
        self.incident = None
        self.anomaly = 0.0
        self.anom_hist = deque(maxlen=400)
        self.model = self.zoo = None
        self.version = 0
        self.rng = np.random.default_rng(3)
        self.inbox = deque(maxlen=5000)         # rows pushed by MQTT / REST ingest
        self.last_seen = time.time()
        self.sim, self.replay = None, None
        if dataset is not None:
            self.scn, self.replay, self.replay_i = dataset["scn"], dataset["rows"], 0
        else:
            self.scn = SCENARIOS[scenario] if external is None else external
            self.sim = Simulator(self.scn, seed=int(self.rng.integers(1e6)))
        self.external = external is not None
        self.meta = self.scn["vars"]
        self.keys = [m["key"] for m in self.meta]
        self.idx = {k: i for i, k in enumerate(self.keys)}
        self.fi = self.idx["failure"]
        self.data = deque(maxlen=WINDOW)
        self.hazard_true = deque(maxlen=WINDOW)
        warm = WINDOW if self.sim else min(len(self.replay), WINDOW)
        for _ in range(warm):
            self._advance(quiet=True)
        if self.external:              # warm-started from the simulator, live rows arrive from outside from now on
            self.sim = None
        self.relearn()

    @property
    def controllable(self):
        return self.sim is not None

    @property
    def source(self):
        return "mqtt" if self.external else ("csv" if self.replay is not None else "simulator")

    # ------------------------------------------------------------------ stream
    def _advance(self, quiet=False):
        if self.external and self.sim is None:
            if not self.inbox:
                return None
            row, h = self.inbox.popleft(), None
        elif self.sim:
            if self.rng.random() < 1 / 120:
                k = self.sim.nudge()
                if not quiet:
                    self.note("operator", f"{self._lab(k)} setpoint moved", k)
            row, h = self.sim.step()
        else:
            row, h = self.replay[self.replay_i % len(self.replay)], None
            self.replay_i += 1
        self.t += 1
        self.data.append(np.asarray(row, float))
        self.hazard_true.append(h)
        if not quiet:
            if row[self.fi] > 0.5:
                self.note("failure", f"{self.scn['failure_label']} alarm raised", "failure")
            for i, m in enumerate(self.meta):
                if m["role"] == "event" and row[i] > 0.5:
                    self.note("event", f"{m['label']} logged", m["key"])
        return row

    def step(self, n=1):
        row = None
        for _ in range(n):
            row = self._advance() if not (self.external and not self.inbox) else row
        return row if row is not None else (self.data[-1] if self.data else None)

    def push(self, values):
        """External ingest: values is a dict key -> number (missing keys keep their last value)."""
        last = self.data[-1] if self.data else np.zeros(len(self.keys))
        row = np.array([float(values.get(k, last[i] if self.meta[i]["role"] not in ("event", "failure") else 0))
                        for i, k in enumerate(self.keys)])
        self.inbox.append(row)

    def note(self, kind, text, key=None, **extra):
        self.log.appendleft({"t": self.t, "kind": kind, "text": text, "key": key, "ts": time.time(), **extra})

    def _lab(self, k):
        return self.meta[self.idx[k]]["label"]

    # ------------------------------------------------------------------ learning
    def relearn(self, neural=False):
        old = self.model
        m = CausalModel(np.array(self.data), self.meta, boot=8, seed=self.t)
        if old is not None:
            before = {(old.keys[a], old.keys[b]) for a, b in old.edges}
            after = {(m.keys[a], m.keys[b]) for a, b in m.edges}
            for a, b in sorted(after - before):
                self.note("discovery", f"New causal link: {self._lab(a)} → {self._lab(b)}", b)
            for a, b in sorted(before - after):
                self.note("pruned", f"Link retired: {self._lab(a)} → {self._lab(b)}", b)
        try:
            zoo = ModelZoo(m, prev=self.zoo, retrain_gbm=(self.version % 3 == 0) or self.zoo is None)
            if neural or (self.zoo and self.zoo.neural):
                if not zoo.neural:
                    zoo.train_neural()
        except Exception as e:                     # zoo is an add-on; the causal core never depends on it
            log.warning("model zoo failed: %s", e)
            zoo = self.zoo
            if zoo is not None:
                zoo.cm = m
        self.model, self.zoo = m, zoo
        self.version += 1
        g = m.graph(self.truth())
        self.graph_hist.append({"version": self.version, "t": self.t, "ts": time.time(), "graph": g})
        return m

    def sync_state(self):
        """Point the model at the newest rows, so risk and what-ifs start from *now*, not from the last relearn."""
        m = self.model
        if len(self.data) >= 2:
            m.last = (np.array(list(self.data)[-2:]) - m.mu) / m.sd
            m.last_phys = np.array(self.data[-1], float)

    def current_risk(self):
        self.sync_state()
        r = float(self.model.risk(H=HORIZON, R=250)[-1])
        if self.zoo is not None and self.data:
            row = self.data[-1]
            z = (row - self.model.mu) / self.model.sd
            self.anomaly = self.zoo.anomaly(z)
        self.risk_hist.append({"t": self.t, "risk": r, "anomaly": self.anomaly})
        self.anom_hist.append(self.anomaly)
        if self.sim is not None and (not self.calib or self.t - self.calib[-1][0] >= 5):
            self.calib.append((self.t, r))
        self._settle()
        return r

    def _realised(self, t0, H=HORIZON):
        """True probability of failure over (t0, t0+H] from the simulator's hidden hazards."""
        hz = list(self.hazard_true)
        start = len(hz) - (self.t - t0)
        seg = [h for h in hz[start:start + H] if h is not None]
        if len(seg) < H:
            return None
        return float(1 - np.prod([1 - h for h in seg]))

    def _settle(self):
        """Close the loop: compare old predictions and applied actions with what really happened."""
        while self.calib and self.t - self.calib[0][0] >= HORIZON:
            t0, p = self.calib.popleft()
            real = self._realised(t0)
            if real is not None:
                self.calib_done.append((p, real))
        for a in list(self.pending_actions):
            if self.t - a["t"] >= HORIZON:
                real = self._realised(a["t"])
                fails = int(sum(r[self.fi] for r in list(self.data)[-(self.t - a["t"]):][:HORIZON]))
                a.update(p_real=real, failures=fails, status="verified")
                self.pending_actions.remove(a)
                err = abs((real or 0) - a["p_pred"])
                self.note("verified", f"Fix verified: predicted {a['p_pred']:.0%}, realised {real:.0%} "
                                      f"(counterfactual without fix {a['p_cf']:.0%}, error {err:.0%})", None, action=a["id"])
                db.update_action(a["db_id"], p_real=real, failures=fails, status="verified")
                self.actions_done.append(a)

    actions_done = None

    def calibration(self):
        done = list(self.calib_done)
        acts = list(self.actions_done or [])
        if not done:
            return {"n": 0, "acts": acts[-12:]}
        p, r = np.array(done).T
        bins = []
        for lo in np.arange(0, 1, 0.2):
            m = (p >= lo) & (p < lo + 0.2)
            if m.sum():
                bins.append({"pred": float(p[m].mean()), "real": float(r[m].mean()), "n": int(m.sum())})
        return {"n": len(done), "mae": float(np.abs(p - r).mean()), "bias": float((p - r).mean()),
                "bins": bins, "acts": [{k: a[k] for k in ("id", "t", "changes", "p_pred", "p_base", "p_real", "p_cf", "source")} for a in acts[-12:]]}

    # ------------------------------------------------------------------ closed loop
    def apply(self, changes, source="ui"):
        """Push an intervention into the live system, predict its effect and schedule verification."""
        if not self.controllable:
            raise ValueError("this data source is read-only: the twin can advise but not actuate")
        changes = {k: float(v) for k, v in changes.items() if v and self.meta[self.idx[k]]["role"] == "ctrl"}
        if not changes:
            raise ValueError("only controllable variables can be applied")
        w = self.whatif(changes)
        cf = copy.deepcopy(self.sim)                 # counterfactual world: same random future, no fix
        hz = [cf.step()[1] for _ in range(HORIZON)]
        p_cf = float(1 - np.prod([1 - h for h in hz]))
        for k, pct in changes.items():
            i = self.idx[k]
            phys = self.data[-1][i]
            dz = pct / 100 * phys / self.meta[i]["scale"]
            self.sim.setpoint[i] += dz
            self.sim.z[i] += dz
        if self.actions_done is None:
            self.actions_done = deque(maxlen=50)
        a = {"id": uuid.uuid4().hex[:8], "t": self.t, "changes": changes, "p_pred": w["p_after"], "p_base": w["p_base"],
             "p_cf": p_cf, "source": source, "p_real": None}
        a["db_id"] = db.add_action(twin=self.id, scenario=self.scn["id"], t=self.t, changes=changes, source=source,
                                   p_pred=w["p_after"], p_base=w["p_base"], status="pending")
        self.pending_actions.append(a)
        desc = ", ".join(f"{self._lab(k)} {v:+.1f}%" for k, v in changes.items())
        self.note("action", f"Applied via {source}: {desc}. Predicted risk {w['p_base']:.0%} → {w['p_after']:.0%}; verifying over {HORIZON} steps", None)
        return a

    # ------------------------------------------------------------------ incidents
    def root_cause(self, t=None):
        """Exact Shapley attribution of the failure hazard over its causal parents, traced one level upstream."""
        m = self.model
        data = list(self.data)
        k = len(data) - 1 if t is None else len(data) - 1 - (self.t - t)
        k = int(np.clip(k, 2, len(data) - 1))
        z1 = (data[k - 1] - m.mu) / m.sd
        z2 = (data[k - 2] - m.mu) / m.sd
        hw, hb = m.params["hw"], m.params["hb"]
        par = [s for kk, s in enumerate(m.src) if abs(hw[kk]) > 1e-9]
        contrib = {s: hw[m.src.index(s)] * z1[s] for s in par}

        def v(S):
            return float(_sig(hb + sum(contrib[s] for s in S)))
        n = len(par)
        shap = {s: 0.0 for s in par}
        for s in par:
            others = [o for o in par if o != s]
            for r in range(n):
                for S in itertools.combinations(others, r):
                    wgt = _fact(r) * _fact(n - r - 1) / _fact(n)
                    shap[s] += wgt * (v(S + (s,)) - v(S))
        hazard, normal = v(tuple(par)), v(())
        drivers = []
        F = np.concatenate([z1[m.src], z2[m.src]])
        for s, val in sorted(shap.items(), key=lambda x: -x[1]):
            ups = []
            if s in m.cont:
                for (a, b), e in m.edges.items():
                    if b == s:
                        cols = m._cols(a)
                        c = float(sum(m.params["W"][s, cc] * F[cc] for cc in cols))
                        ups.append({"key": m.keys[a], "label": self._lab(m.keys[a]), "push": c, "z": float(z1[a])})
                ups.sort(key=lambda u: -u["push"])
            drivers.append({"key": m.keys[s], "label": self._lab(m.keys[s]), "z": float(z1[s]), "shapley": val,
                            "value": float(data[k - 1][s]), "unit": self.meta[s]["unit"], "upstream": ups[:3]})
        return {"t": self.t - (len(data) - 1 - k), "hazard": hazard, "normal": normal, "drivers": drivers}

    def check_incident(self, risk, threshold, force=False):
        """Open an incident when risk stays above threshold (or at once with force); close it when it recovers."""
        inc = self.incident
        if inc is None:
            recent = [r["risk"] for r in list(self.risk_hist)[-3:]]
            if force or (len(recent) == 3 and min(recent) >= threshold):
                rc = self.root_cause()
                fails = int(sum(r[self.fi] for r in list(self.data)[-60:]))
                self.incident = {"id": uuid.uuid4().hex[:8], "t_start": self.t, "peak": risk, "root_cause": rc,
                                 "status": "open", "failures_60": fails, "scenario": self.scn["id"], "twin": self.id}
                self.incident["db_id"] = db.add_incident(twin=self.id, scenario=self.scn["id"], t_start=self.t, failures=fails,
                                                         peak_risk=risk, root_cause=db.to_json(rc), status="open")
                top = rc["drivers"][0]["label"] if rc["drivers"] else "unknown"
                self.note("incident", f"Incident opened: risk {risk:.0%}, main driver {top}", None, incident=self.incident["id"])
                return "opened"
        else:
            inc["peak"] = max(inc["peak"], risk)
            recent = [r["risk"] for r in list(self.risk_hist)[-8:]]
            if max(recent) < threshold - 0.1 or (force and risk < threshold):
                inc["status"], inc["t_end"] = "resolved", self.t
                db.update_incident(inc.get("db_id"), status="resolved", t_end=self.t, peak_risk=inc["peak"])
                self.note("resolved", f"Incident resolved after {self.t - inc['t_start']} steps (peak {inc['peak']:.0%})", None)
                self.last_incident, self.incident = inc, None
                return "resolved"
        return None

    last_incident = None

    def close_incident(self, why="closed by operator"):
        inc = self.incident
        if inc is None:
            return None
        inc["status"], inc["t_end"] = "resolved", self.t
        db.update_incident(inc.get("db_id"), status="resolved", t_end=self.t, peak_risk=inc["peak"])
        self.note("resolved", f"Incident {why} after {self.t - inc['t_start']} steps (peak {inc['peak']:.0%})", None)
        self.last_incident, self.incident = inc, None
        return "resolved"

    # ------------------------------------------------------------------ faults
    def inject(self, name):
        if not self.sim:
            return
        if name == "clear":
            self.sim.clear_faults()
            self.note("fault", "All faults cleared, system nominal")
        else:
            self.sim.setpoint[:] = 0           # a new fault hits the line at its nominal settings, not on top of an earlier fix
            self.sim.inject(name)
            self.note("fault", f"Injected: {self.scn['faults'][name]['label']}")

    # ------------------------------------------------------------------ what-if
    def _iv(self, changes):
        m = self.model
        return {self.idx[k]: m.delta_z(self.idx[k], p) for k, p in changes.items() if p}

    def whatif(self, changes, H=HORIZON, engine="linear"):
        m = self.model
        iv = self._iv(changes)
        params = self.zoo.neural_params() if engine == "neural" and self.zoo and self.zoo.neural else None
        b, bl, bh = m.risk(None, H, bands=True)
        a, al, ah = m.risk(iv, H, bands=True)
        if params:                               # neural SCM: same graph, nonlinear equations
            b = m.risk(None, H, params=params)
            a = m.risk(iv, H, params=params)
            # neural bands: Monte Carlo spread across independent random seeds
            bs = np.array([m.rollout(params, None, H, 150, seed=11 + k) for k in range(4)])
            as_ = np.array([m.rollout(params, iv, H, 150, seed=11 + k) for k in range(4)])
            bl, bh, al, ah = bs.min(0), bs.max(0), as_.min(0), as_.max(0)
        base, after = float(b[-1]), float(a[-1])
        naive = self._naive(iv, base, H)
        return {
            "horizon": H, "step_label": self.scn["step_label"], "engine": "neural" if params else "linear",
            "baseline": b.round(4).tolist(), "baseline_lo": bl.round(4).tolist(), "baseline_hi": bh.round(4).tolist(),
            "intervened": a.round(4).tolist(), "intervened_lo": al.round(4).tolist(), "intervened_hi": ah.round(4).tolist(),
            "p_base": base, "p_after": after, "p_naive": naive["p"], "naive_model": naive["model"],
            "rel_change": (after - base) / max(base, 1e-9),
            "ci": [float(al[-1]), float(ah[-1])],
            "explanations": [self._explain(i) for i in iv],
        }

    def _naive(self, iv, base, H):
        """What a correlation-only model predicts: the ONNX gradient-boosting model, features shifted without propagation."""
        if self.zoo is not None and iv:
            p0, p1 = self.zoo.naive_effect(iv, H)
            rel = (p1 - p0) / max(p0, 1e-9)
            return {"p": float(np.clip(base * (1 + rel), 0, 1)), "model": "gbm-onnx"}
        m = self.model
        lo = np.log(base / (1 - base + 1e-9) + 1e-9)
        shift = sum(m.naive.get(i, 0.0) * d for i, d in iv.items())
        return {"p": float(1 / (1 + np.exp(-(lo + shift)))), "model": "univariate-logistic"}

    def _explain(self, i):
        m = self.model
        ps = m.paths(i)
        key = self.keys[i]
        if not ps:
            return {"key": key, "causal": False,
                    "text": f"{self._lab(key)} has no directed causal path to {self.scn['failure_label'].lower()}. "
                            f"Its correlation with failures (r={m.corr.get(i, 0):+.2f}) comes from shared causes, "
                            f"so changing it will not prevent failure."}
        path, strength = ps[0]
        chain = " → ".join(self.meta[n]["label"] for n in path)
        stab = min(m.stability.get((path[k], path[k + 1]), 0) for k in range(len(path) - 1))
        return {"key": key, "causal": True, "path": [self.keys[n] for n in path], "strength": round(strength, 3),
                "stability": stab,
                "text": f"Acts through {chain} (path strength {strength:+.2f}, weakest link stable in {stab:.0%} of bootstraps)."}

    # ------------------------------------------------------------------ recommender
    def recommend(self, target=0.5, max_pct=30):
        """Smallest single-lever change that cuts failure probability by `target` (relative)."""
        m = self.model
        base = float(m.risk(H=HORIZON)[-1])
        goal = base * (1 - target)
        recs, negligible = [], []
        for i, meta in enumerate(self.meta):
            if meta["role"] != "ctrl":
                continue
            probe = {s: float(m.risk({i: m.delta_z(i, s * 10)}, HORIZON)[-1]) for s in (-1, 1)}
            sign = min(probe, key=probe.get)
            if (base - probe[sign]) / max(base, 1e-9) < 0.03:
                negligible.append({"key": meta["key"], "label": meta["label"],
                                   "effect": round((probe[sign] - base) / max(base, 1e-9), 4)})
                continue
            lo, hi, found = 0.0, float(max_pct), None
            if float(m.risk({i: m.delta_z(i, sign * hi)}, HORIZON)[-1]) <= goal:
                for _ in range(9):
                    mid = (lo + hi) / 2
                    if float(m.risk({i: m.delta_z(i, sign * mid)}, HORIZON)[-1]) <= goal:
                        hi = mid
                    else:
                        lo = mid
                found = round(hi, 1)
            pct = found if found is not None else float(max_pct)
            a, al, ah = m.risk({i: m.delta_z(i, sign * pct)}, HORIZON, bands=True)
            phys = m.last_phys[i]
            recs.append({
                "key": meta["key"], "label": meta["label"], "unit": meta["unit"], "direction": "increase" if sign > 0 else "decrease",
                "pct": pct, "signed_pct": sign * pct, "feasible": found is not None, "from": round(float(phys), meta["dp"]),
                "to": round(float(phys * (1 + sign * pct / 100)), meta["dp"]),
                "p_after": float(a[-1]), "ci": [float(al[-1]), float(ah[-1])],
                "reduction": (base - float(a[-1])) / max(base, 1e-9),
                "cost": round(pct * meta.get("cost", 1.0), 2), "sign": int(sign),
                "explanation": self._explain(i),
            })
        recs.sort(key=lambda r: (not r["feasible"], r["cost"] if r["feasible"] else -r["reduction"]))
        out = {"p_base": base, "goal": goal, "target": target, "horizon": HORIZON, "step_label": self.scn["step_label"],
               "recommendations": recs, "negligible": negligible, "controllable": self.controllable}
        out["plan"] = self.optimize(recs, goal, base)
        return out

    def optimize(self, recs, goal, base, grid=np.arange(0, 22.5, 2.5)):
        """Cheapest combination of two levers meeting the goal (grid search, common random numbers)."""
        m = self.model
        cand = [r for r in recs if r["reduction"] > 0.03][:3]
        single = next((r for r in recs if r["feasible"]), None)
        best = {"cost": single["cost"]} if single else None     # a plan must beat the best single lever
        for r1, r2 in itertools.combinations(cand, 2):
            i1, i2 = self.idx[r1["key"]], self.idx[r2["key"]]
            c1, c2 = self.meta[i1].get("cost", 1), self.meta[i2].get("cost", 1)
            for p1 in grid[1:]:
                for p2 in grid[1:]:
                    cost = p1 * c1 + p2 * c2
                    if best and cost >= best["cost"]:
                        continue
                    p = float(m.risk({i1: m.delta_z(i1, r1["sign"] * p1), i2: m.delta_z(i2, r2["sign"] * p2)}, HORIZON, R=200)[-1])
                    if p <= goal:
                        best = {"cost": round(cost, 2), "p_after": p,
                                "changes": {r1["key"]: r1["sign"] * float(p1), r2["key"]: r2["sign"] * float(p2)}}
                        break
        if best is None or "changes" not in best:
            return None
        iv = {self.idx[k]: m.delta_z(self.idx[k], v) for k, v in best["changes"].items()}
        a, al, ah = m.risk(iv, HORIZON, bands=True)
        best.update(p_after=float(a[-1]), ci=[float(al[-1]), float(ah[-1])], reduction=(base - float(a[-1])) / max(base, 1e-9),
                    saving=round(single["cost"] - best["cost"], 2) if single else None,
                    labels={k: self._lab(k) for k in best["changes"]})
        return best

    # ------------------------------------------------------------------ snapshot
    def correlation_vs_causation(self):
        m = self.model
        base = float(m.risk(H=HORIZON)[-1])
        rows = []
        imp = (self.zoo.cards["gbm"]["importance"] if self.zoo else {})
        for i, meta in enumerate(self.meta):
            if meta["role"] in ("failure", "event"):
                continue
            eff = max((base - float(m.risk({i: m.delta_z(i, s * 10)}, HORIZON)[-1])) / max(base, 1e-9) for s in (-1, 1))
            rows.append({"key": meta["key"], "label": meta["label"], "role": meta["role"], "corr": round(m.corr.get(i, 0), 3),
                         "causal": round(max(eff, 0.0), 4), "naive": round(m.naive.get(i, 0), 3),
                         "gbm_importance": round(imp.get(meta["key"], 0.0), 3), "has_path": bool(m.paths(i))})
        rows.sort(key=lambda r: -abs(r["corr"]))
        return rows

    def truth(self):
        """The hidden answer key: only a simulator has one."""
        return self.sim.truth_edges() if self.sim else None

    def models(self):
        cards = dict(self.zoo.cards) if self.zoo else {}
        cards["discovery"] = {"name": "Conditional Granger discovery", "kind": "Lagged conditional-independence tests",
                              "runtime": "NumPy + SciPy", "edges": len(self.model.edges), "bootstraps": 8,
                              "metrics": self.model.graph(self.truth()).get("metrics")}
        cards["calibration"] = self.calibration()
        cards["train_s"] = self.zoo.train_s if self.zoo else None
        return cards

    def snapshot(self, n=180):
        hist = np.array(list(self.data)[-n:])
        return {
            "twin": self.id, "source": self.source, "controllable": self.controllable,
            "scenario": {k: self.scn[k] for k in ("id", "name", "domain", "step_label", "failure_label")},
            "faults": [{"id": k, "label": f["label"]} for k, f in self.scn.get("faults", {}).items()] if self.sim else [],
            "active_faults": sorted(self.sim.active_faults) if self.sim else [],
            "vars": self.meta, "t": self.t, "version": self.version,
            "history": {k: hist[:, i].round(4).tolist() for i, k in enumerate(self.keys)},
            "graph": self.model.graph(self.truth()), "log": list(self.log),
            "risk_hist": list(self.risk_hist), "horizon": HORIZON, "window": len(self.data),
            "fail_rate": self.model.fail_rate, "anomaly": self.anomaly,
            "incident": _public(self.incident), "versions": [{"version": g["version"], "t": g["t"]} for g in self.graph_hist],
        }


def _fact(n):
    out = 1
    for k in range(2, n + 1):
        out *= k
    return out


def _public(inc):
    return None if inc is None else {k: v for k, v in inc.items() if k != "db_id"}
