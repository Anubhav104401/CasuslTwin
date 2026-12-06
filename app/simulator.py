"""Generates telemetry from a scenario's ground-truth SCM, one step at a time."""
import numpy as np


class Simulator:
    def __init__(self, scn, seed=7):
        self.scn = scn
        self.rng = np.random.default_rng(seed)
        self.vars = scn["vars"]
        self.keys = [v["key"] for v in self.vars]
        self.idx = {k: i for i, k in enumerate(self.keys)}
        self.V = len(self.keys)
        self.z = np.zeros(self.V)
        self.setpoint = np.zeros(self.V)
        self.extra_edges = []          # edges added by injected faults
        self.fault_setpoint = np.zeros(self.V)
        self.pending_pulse = set()
        self.active_faults = set()
        self._build()

    def _build(self):
        V, s = self.V, self.scn
        self.B = np.zeros((V, V))      # B[dst, src]
        for a, b, w in list(s["edges"]) + self.extra_edges:
            self.B[self.idx[b], self.idx[a]] += w
        self.ar = np.zeros(V)
        self.noise = np.zeros(V)
        for i, v in enumerate(self.vars):
            if v["role"] == "ctrl":
                self.ar[i], self.noise[i] = 0.9, 0.2
            else:
                self.ar[i] = s["ar"].get(v["key"], 0.0)
                self.noise[i] = s["noise"].get(v["key"], 0.0)
        self.hz = np.zeros(V)
        for k, w in s["hazard"].items():
            if k != "intercept":
                self.hz[self.idx[k]] = w
        self.anchored = np.array([v["role"] in ("ctrl", "env") for v in self.vars])

    # ---- faults ---------------------------------------------------------
    def inject(self, name):
        f = self.scn["faults"][name]
        self.active_faults.add(name)
        for k, d in f.get("setpoint", {}).items():
            self.fault_setpoint[self.idx[k]] = d
        if f.get("edges"):
            self.extra_edges = [e for n in self.active_faults for e in self.scn["faults"][n].get("edges", [])]
            self._build()
        if f.get("pulse"):
            self.pending_pulse.add(f["pulse"])
            self.active_faults.discard(name)   # one-shot

    def clear_faults(self):
        self.active_faults.clear()
        self.extra_edges, self.fault_setpoint = [], np.zeros(self.V)
        self._build()

    # ---- operator / environment drift ------------------------------------
    def nudge(self):
        """Occasionally an operator moves a setpoint or the environment drifts."""
        cand = [i for i, v in enumerate(self.vars) if v["role"] in ("ctrl", "env")]
        i = int(self.rng.choice(cand))
        self.setpoint[i] = float(np.clip(0.5 * self.setpoint[i] + self.rng.normal(0, 0.45), -1.0, 1.0))   # mean-reverting drift
        return self.keys[i]

    # ---- one tick ---------------------------------------------------------
    def step(self):
        z, rng = self.z, self.rng
        new = self.ar * z + self.B @ z + self.noise * rng.standard_normal(self.V)
        sp = self.setpoint + self.fault_setpoint
        new[self.anchored] += (1 - self.ar[self.anchored]) * sp[self.anchored]
        for i, v in enumerate(self.vars):
            if v["role"] == "event":
                fire = rng.random() < v.get("rate", 0) or v["key"] in self.pending_pulse
                new[i] = 1.0 if fire else 0.0
        self.pending_pulse.clear()
        h = 1 / (1 + np.exp(-(self.scn["hazard"]["intercept"] + self.hz @ z)))
        fi = self.idx["failure"]
        new[fi] = 1.0 if rng.random() < h else 0.0
        self.z = new
        return self.physical(new), float(h)

    def physical(self, z):
        return np.array([v["nominal"] + v["scale"] * z[i] if v["role"] not in ("event", "failure") else z[i]
                         for i, v in enumerate(self.vars)])

    def truth_edges(self):
        out = {(a, b) for a, b, _ in list(self.scn["edges"]) + self.extra_edges}
        out |= {(k, "failure") for k in self.scn["hazard"] if k != "intercept"}
        return out
