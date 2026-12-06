"""The live digital twin: a telemetry stream + a causal model that keeps relearning."""
import time
from collections import deque

import numpy as np

from .engine import CausalModel
from .scenarios import SCENARIOS
from .simulator import Simulator

WINDOW = 2000
HORIZON = 15


class Twin:
    def __init__(self, scenario="cnc", dataset=None):
        self.t = 0
        self.log = deque(maxlen=80)
        self.risk_hist = deque(maxlen=240)
        self.model = None
        self.version = 0
        self.rng = np.random.default_rng(3)
        if dataset is not None:
            self.sim, self.scn = None, dataset["scn"]
            self.replay, self.replay_i = dataset["rows"], 0
        else:
            self.scn = SCENARIOS[scenario]
            self.sim = Simulator(self.scn)
        self.meta = self.scn["vars"]
        self.keys = [m["key"] for m in self.meta]
        self.idx = {k: i for i, k in enumerate(self.keys)}
        self.data = deque(maxlen=WINDOW)
        self.hazard_true = deque(maxlen=WINDOW)
        warm = WINDOW if self.sim else min(len(self.replay), WINDOW)
        for _ in range(warm):
            self._advance(quiet=True)
        self.relearn()

    # ------------------------------------------------------------------ stream
    def _advance(self, quiet=False):
        self.t += 1
        if self.sim:
            if self.rng.random() < 1 / 120:
                k = self.sim.nudge()
                if not quiet:
                    i = self.idx[k]
                    self.note("operator", f"{self.meta[i]['label']} setpoint moved", k)
            row, h = self.sim.step()
        else:
            row, h = self.replay[self.replay_i % len(self.replay)], None
            self.replay_i += 1
        self.data.append(row)
        self.hazard_true.append(h)
        if not quiet:
            fi = self.idx["failure"]
            if row[fi] > 0.5:
                self.note("failure", f"{self.scn['failure_label']} alarm raised", "failure")
            for i, m in enumerate(self.meta):
                if m["role"] == "event" and row[i] > 0.5:
                    self.note("event", f"{m['label']} logged", m["key"])
        return row

    def step(self, n=1):
        return [self._advance() for _ in range(n)][-1]

    def note(self, kind, text, key=None):
        self.log.appendleft({"t": self.t, "kind": kind, "text": text, "key": key, "ts": time.time()})

    # ------------------------------------------------------------------ learning
    def relearn(self):
        old = self.model
        m = CausalModel(np.array(self.data), self.meta, boot=8, seed=self.t)
        if old is not None:
            before = {(old.keys[a], old.keys[b]) for a, b in old.edges}
            after = {(m.keys[a], m.keys[b]) for a, b in m.edges}
            for a, b in sorted(after - before):
                self.note("discovery", f"New causal link: {self._lab(a)} → {self._lab(b)}", b)
            for a, b in sorted(before - after):
                self.note("pruned", f"Link retired: {self._lab(a)} → {self._lab(b)}", b)
        self.model = m
        self.version += 1
        return m

    def _lab(self, k):
        return self.meta[self.idx[k]]["label"]

    def current_risk(self):
        r = float(self.model.risk(H=HORIZON, R=250)[-1])
        self.risk_hist.append({"t": self.t, "risk": r})
        return r

    # ------------------------------------------------------------------ faults
    def inject(self, name):
        if not self.sim:
            return
        if name == "clear":
            self.sim.clear_faults()
            self.note("fault", "All faults cleared, system nominal")
        else:
            self.sim.inject(name)
            self.note("fault", f"Injected: {self.scn['faults'][name]['label']}")

    # ------------------------------------------------------------------ what-if
    def whatif(self, changes, H=HORIZON):
        """changes: {key: pct}. Returns baseline vs intervened risk curves with bands."""
        m = self.model
        iv = {self.idx[k]: m.delta_z(self.idx[k], p) for k, p in changes.items() if p}
        b, bl, bh = m.risk(None, H, bands=True)
        a, al, ah = m.risk(iv, H, bands=True)
        naive = self._naive(iv, b)
        base, after = float(b[-1]), float(a[-1])
        out = {
            "horizon": H, "step_label": self.scn["step_label"],
            "baseline": b.round(4).tolist(), "baseline_lo": bl.round(4).tolist(), "baseline_hi": bh.round(4).tolist(),
            "intervened": a.round(4).tolist(), "intervened_lo": al.round(4).tolist(), "intervened_hi": ah.round(4).tolist(),
            "p_base": base, "p_after": after, "p_naive": naive,
            "rel_change": (after - base) / max(base, 1e-9),
            "ci": [float(al[-1]), float(ah[-1])],
            "explanations": [self._explain(i) for i in iv],
        }
        return out

    def _naive(self, iv, base_curve):
        """What a correlation-only model would predict: shift logit by its univariate slope."""
        m = self.model
        base = float(base_curve[-1])
        lo = np.log(base / (1 - base + 1e-9) + 1e-9)
        shift = sum(m.naive.get(i, 0.0) * d for i, d in iv.items())
        return float(1 / (1 + np.exp(-(lo + shift))))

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
                "pct": pct, "feasible": found is not None, "from": round(float(phys), meta["dp"]),
                "to": round(float(phys * (1 + sign * pct / 100)), meta["dp"]),
                "p_after": float(a[-1]), "ci": [float(al[-1]), float(ah[-1])],
                "reduction": (base - float(a[-1])) / max(base, 1e-9),
                "cost": round(pct * meta.get("cost", 1.0), 2),
                "explanation": self._explain(i),
            })
        recs.sort(key=lambda r: (not r["feasible"], r["cost"] if r["feasible"] else -r["reduction"]))
        return {"p_base": base, "goal": goal, "target": target, "horizon": HORIZON, "step_label": self.scn["step_label"],
                "recommendations": recs, "negligible": negligible}

    # ------------------------------------------------------------------ snapshot
    def correlation_vs_causation(self):
        m = self.model
        base = float(m.risk(H=HORIZON)[-1])
        rows = []
        for i, meta in enumerate(self.meta):
            if meta["role"] in ("failure", "event"):
                continue
            eff = max((base - float(m.risk({i: m.delta_z(i, s * 10)}, HORIZON)[-1])) / max(base, 1e-9) for s in (-1, 1))
            rows.append({"key": meta["key"], "label": meta["label"], "role": meta["role"], "corr": round(m.corr.get(i, 0), 3),
                         "causal": round(max(eff, 0.0), 4), "naive": round(m.naive.get(i, 0), 3),
                         "has_path": bool(m.paths(i))})
        rows.sort(key=lambda r: -abs(r["corr"]))
        return rows

    def truth(self):
        return self.sim.truth_edges() if self.sim else None

    def snapshot(self, n=180):
        hist = np.array(list(self.data)[-n:])
        return {
            "scenario": {k: self.scn[k] for k in ("id", "name", "domain", "step_label", "failure_label")},
            "faults": [{"id": k, "label": f["label"]} for k, f in self.scn.get("faults", {}).items()],
            "active_faults": sorted(self.sim.active_faults) if self.sim else [],
            "vars": self.meta, "t": self.t, "version": self.version,
            "history": {k: hist[:, i].round(4).tolist() for i, k in enumerate(self.keys)},
            "graph": self.model.graph(self.truth()), "log": list(self.log),
            "risk_hist": list(self.risk_hist), "horizon": HORIZON, "window": len(self.data),
            "fail_rate": self.model.fail_rate,
        }
