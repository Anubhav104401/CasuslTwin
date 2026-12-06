"""CausalTwin engine: discovery -> structural model -> do-interventions -> recommendations.

Pipeline (all numpy, no black boxes):
1. Discovery    conditional Granger tests on a lagged design (PCMCI-style idea):
                X_i -> X_j is kept only if X_i's past still predicts X_j after
                conditioning on the past of *every* other variable, so pure
                correlations through a common cause or a shared descendant are cut.
2. SCM fit      each node is re-fitted on its own lags + discovered parents only.
                Failure hazard is a logistic model on its discovered parents.
3. do(X)        shift intervention: X := f(pa(X)) + delta. Only the intervened node's
                equation is edited; its descendants respond through the fitted graph,
                while non-descendants (and mere correlates) stay untouched.
                Monte Carlo rollouts with common random numbers give P(failure).
4. Confidence   bootstrap re-discovery gives edge stability; bootstrap SCMs give
                credible bands on every what-if.
"""
import numpy as np
from scipy import stats

LAGS = 2
ALPHA = 1e-3
MIN_BETA = 0.07
MIN_HAZ = 0.15
ALPHA_FAIL = 5e-3


def _sig(x):
    return 1.0 / (1.0 + np.exp(-np.clip(x, -30, 30)))


def _logistic(X, y, ridge=1e-2, iters=30):
    """IRLS logistic regression with intercept; returns weights, std errors."""
    Xd = np.column_stack([np.ones(len(X)), X])
    w = np.zeros(Xd.shape[1])
    w[0] = np.log((y.mean() + 1e-3) / (1 - y.mean() + 1e-3))
    for _ in range(iters):
        p = _sig(Xd @ w)
        W = p * (1 - p) + 1e-9
        H = Xd.T @ (Xd * W[:, None]) + ridge * np.eye(len(w))
        step = np.linalg.solve(H, Xd.T @ (y - p) - ridge * w)
        w += step
        if np.abs(step).max() < 1e-6:
            break
    cov = np.linalg.pinv(H)
    return w, np.sqrt(np.clip(np.diag(cov), 1e-12, None))


class CausalModel:
    """Everything learned from one window of telemetry."""

    def __init__(self, data, meta, boot=8, seed=0):
        self.meta = meta
        self.keys = [m["key"] for m in meta]
        self.V = len(self.keys)
        self.roles = [m["role"] for m in meta]
        self.fi = self.roles.index("failure")
        self.ev = [i for i, r in enumerate(self.roles) if r == "event"]
        self.cont = [i for i, r in enumerate(self.roles) if r not in ("event", "failure")]
        self.src = [i for i in range(self.V) if i != self.fi]
        self.rng = np.random.default_rng(seed)
        data = np.asarray(data, float)
        self.mu = data.mean(0)
        self.sd = data.std(0) + 1e-9
        self.sd[self.fi] = 1.0
        self.mu[self.fi] = 0.0
        Z = (data - self.mu) / self.sd
        self.Z = Z
        self.last = Z[-LAGS:].copy()
        self.last_phys = data[-1].copy()
        self.event_rate = {i: float(data[:, i].mean()) for i in self.ev}
        self.fail_rate = float(data[:, self.fi].mean())
        # lagged design: row t holds Z[t-1], Z[t-2]
        n = len(Z)
        self.X = np.column_stack([Z[LAGS - l:n - l][:, self.src] for l in range(1, LAGS + 1)])
        self.Y = Z[LAGS:]
        self.edges = self._discover(np.arange(len(self.Y)), with_stats=True)
        self.params = self._fit(np.arange(len(self.Y)), self.edges)
        self._correlations()
        self._bootstrap(boot)

    # ------------------------------------------------------------------ discovery
    def _cols(self, s):
        k = self.src.index(s)
        return [k + l * len(self.src) for l in range(LAGS)]

    def _discover(self, rows, with_stats=False):
        X, Y = self.X[rows], self.Y[rows]
        n, p = X.shape
        Xd = np.column_stack([np.ones(n), X])
        edges = {}
        for j in self.cont:
            y = Y[:, j]
            beta, *_ = np.linalg.lstsq(Xd, y, rcond=None)
            rss_f = float(((y - Xd @ beta) ** 2).sum())
            for s in self.src:
                if s == j:
                    continue
                cols = self._cols(s)
                keep = [0] + [c + 1 for c in range(p) if c not in cols]
                b_r, *_ = np.linalg.lstsq(Xd[:, keep], y, rcond=None)
                rss_r = float(((y - Xd[:, keep] @ b_r) ** 2).sum())
                F = ((rss_r - rss_f) / LAGS) / (rss_f / (n - p - 1))
                pv = float(stats.f.sf(F, LAGS, n - p - 1))
                bl = [beta[c + 1] for c in cols]
                lag = int(np.argmax(np.abs(bl)))
                if pv < ALPHA and abs(bl[lag]) > MIN_BETA:
                    edges[(s, j)] = {"beta": float(bl[lag]), "lag": lag + 1, "p": pv} if with_stats else 1
        # failure: logistic on lag-1 of all sources
        X1 = X[:, :len(self.src)]
        w, se = _logistic(X1, Y[:, self.fi])
        for k, s in enumerate(self.src):
            z = w[k + 1] / se[k + 1]
            pv = float(2 * stats.norm.sf(abs(z)))
            if pv < ALPHA_FAIL and abs(w[k + 1]) > MIN_HAZ:
                edges[(s, self.fi)] = {"beta": float(w[k + 1]), "lag": 1, "p": pv} if with_stats else 1
        return edges

    # ------------------------------------------------------------------ SCM fit
    def _fit(self, rows, edges):
        X, Y = self.X[rows], self.Y[rows]
        n = len(X)
        W = np.zeros((self.V, X.shape[1]))
        c = np.zeros(self.V)
        s = np.zeros(self.V)
        for j in self.cont:
            cols = (self._cols(j) if j in self.src else []) + \
                   [cc for (a, b) in edges if b == j for cc in self._cols(a)]
            Xd = np.column_stack([np.ones(n), X[:, cols]])
            beta, *_ = np.linalg.lstsq(Xd, Y[:, j], rcond=None)
            c[j] = beta[0]
            W[j, cols] = beta[1:]
            s[j] = float(np.std(Y[:, j] - Xd @ beta))
        par = [a for (a, b) in edges if b == self.fi]
        hw = np.zeros(len(self.src))
        if par:
            ks = [self.src.index(a) for a in par]
            w, _ = _logistic(X[:, ks], Y[:, self.fi])
            hb = w[0]
            hw[ks] = w[1:]
        else:
            hb = np.log(self.fail_rate + 1e-4)
        return {"W": W, "c": c, "s": s, "hw": hw, "hb": hb}

    def _correlations(self):
        y = self.Y[:, self.fi]
        X1 = self.X[:, :len(self.src)]
        self.corr, self.naive = {}, {}
        for k, s in enumerate(self.src):
            x = X1[:, k]
            self.corr[s] = float(np.corrcoef(x, y)[0, 1]) if x.std() > 0 and y.std() > 0 else 0.0
            w, _ = _logistic(x[:, None], y)
            self.naive[s] = float(w[1])

    def _bootstrap(self, B):
        n = len(self.Y)
        counts, self.boot = {}, []
        for b in range(B):
            rows = self.rng.integers(0, n, n)
            e = self._discover(rows)
            for k in e:
                counts[k] = counts.get(k, 0) + 1
            if b < 6:
                self.boot.append(self._fit(rows, {**e}))
        self.stability = {k: counts.get(k, 0) / max(B, 1) for k in set(counts) | set(self.edges)}

    # ------------------------------------------------------------------ rollouts
    def rollout(self, params, interventions=None, H=15, R=300, seed=1):
        """Monte Carlo forward simulation. interventions: {var_index: delta_z}.
        Returns per-step cumulative failure probability, shape (H,)."""
        interventions = interventions or {}
        rng = np.random.default_rng(seed)          # common random numbers
        eps = rng.standard_normal((H, R, self.V))
        u = rng.random((H, R, self.V))
        hist = np.repeat(self.last[None], R, 0)   # (R, LAGS, V) as the world really is
        nat = {i: hist[:, :, i].copy() for i in interventions}   # intervened node without the shift
        for i, d in interventions.items():        # the shift applies from now on
            hist[:, -1, i] += d
        W, c, s = params["W"], params["c"], params["s"]
        mean_fn = params.get("predict") or (lambda F: F @ W.T + c)   # linear SCM, or the neural SCM from zoo.py
        surv = np.ones(R)
        out = np.zeros(H)
        nsrc = len(self.src)

        def lagged(hh):
            return np.concatenate([hh[:, -l, :][:, self.src] for l in range(1, LAGS + 1)], 1)

        for h in range(H):
            feats = lagged(hist)
            haz = _sig(feats[:, :nsrc] @ params["hw"] + params["hb"])
            surv *= 1 - haz
            out[h] = 1 - surv.mean()
            new = mean_fn(feats) + eps[h] * s
            for e in self.ev:
                r = self.event_rate[e]
                new[:, e] = ((u[h, :, e] < r).astype(float) - self.mu[e]) / self.sd[e]
            new[:, self.fi] = 0.0
            for i, d in interventions.items():
                if i in self.cont:
                    # shift intervention do(X := f(pa(X), own natural past) + d):
                    # parents keep acting, own inertia uses the un-shifted past, so d does not compound
                    hn = hist.copy()
                    hn[:, :, i] = nat[i]
                    val = mean_fn(lagged(hn))[:, i] + eps[h, :, i] * s[i]
                    nat[i] = np.column_stack([nat[i][:, 1:], val])
                    new[:, i] = val + d
                else:
                    new[:, i] = hist[:, -1, i]
            hist = np.concatenate([hist[:, 1:], new[:, None]], 1)
        return out

    def risk(self, interventions=None, H=15, R=300, bands=False, params=None):
        base = self.rollout(params or self.params, interventions, H, R)
        if not bands:
            return base
        bs = np.array([self.rollout(p, interventions, H, R // 2, seed=7 + k) for k, p in enumerate(self.boot)])
        return base, np.percentile(bs, 10, 0), np.percentile(bs, 90, 0)

    # ------------------------------------------------------------------ helpers
    def delta_z(self, i, pct):
        """Percent change of the variable's current physical value, in z units."""
        phys = self.last_phys[i]
        ref = phys if abs(phys) > 1e-6 else self.sd[i]
        return pct / 100.0 * ref / self.sd[i]

    def paths(self, i, max_len=5):
        """All directed paths i -> failure in the discovered graph with strength."""
        adj = {}
        for (a, b), e in self.edges.items():
            adj.setdefault(a, []).append((b, e["beta"]))
        out = []

        def dfs(node, path, strength):
            if node == self.fi:
                out.append((path, strength))
                return
            if len(path) > max_len:
                return
            for nb, w in adj.get(node, []):
                if nb not in path:
                    dfs(nb, path + [nb], strength * w)
        dfs(i, [i], 1.0)
        return sorted(out, key=lambda x: -abs(x[1]))

    def graph(self, truth=None):
        nodes = [{"key": m["key"], "label": m["label"], "role": m["role"], "unit": m["unit"],
                  "corr": round(self.corr.get(i, 0.0), 3)} for i, m in enumerate(self.meta)]
        edges = []
        for (a, b), e in self.edges.items():
            edges.append({"src": self.keys[a], "dst": self.keys[b], "beta": round(e["beta"], 3), "lag": e["lag"],
                          "p": float(f"{e['p']:.2e}"), "stability": round(self.stability.get((a, b), 0), 2),
                          "truth": None if truth is None else (self.keys[a], self.keys[b]) in truth})
        g = {"nodes": nodes, "edges": edges}
        if truth is not None:
            found = {(self.keys[a], self.keys[b]) for (a, b) in self.edges}
            tp = len(found & truth)
            g["metrics"] = {"precision": round(tp / max(len(found), 1), 3), "recall": round(tp / max(len(truth), 1), 3),
                            "tp": tp, "found": len(found), "true": len(truth),
                            "missed": [list(e) for e in sorted(truth - found)]}
        return g
