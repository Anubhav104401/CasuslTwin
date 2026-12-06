"""Model zoo trained on every relearn and served with ONNX Runtime.

- GBM failure predictor   : the strongest *predictive* (correlation-only) baseline. Great AUC, wrong fixes.
- Isolation Forest        : unsupervised early-warning score on the current state.
- Neural SCM              : one MLP per node, inputs masked to the node's discovered causal parents
                            (graph-constrained neural networks), used as a nonlinear what-if simulator.
All three are exported to ONNX once and executed by onnxruntime, the same artefact an edge device would run.
"""
import logging
import time

import numpy as np
import onnxruntime as ort
from skl2onnx import to_onnx
from sklearn.ensemble import GradientBoostingClassifier, IsolationForest
from sklearn.metrics import roc_auc_score
from sklearn.neural_network import MLPRegressor

from .engine import _sig

log = logging.getLogger("causaltwin.zoo")
_OPTS = ort.SessionOptions()
_OPTS.intra_op_num_threads = 1
_OPTS.inter_op_num_threads = 1


def _session(model, X, options=None):
    onx = to_onnx(model, X[:1].astype(np.float32), options=options, target_opset={"": 17, "ai.onnx.ml": 3})
    blob = onx.SerializeToString()
    return ort.InferenceSession(blob, _OPTS, providers=["CPUExecutionProvider"]), len(blob)


def _run(sess, X):
    return sess.run(None, {sess.get_inputs()[0].name: np.ascontiguousarray(X, dtype=np.float32)})


class ModelZoo:
    def __init__(self, cm, prev=None, retrain_gbm=True):
        self.cm = cm
        X, y = cm.X, cm.Y[:, cm.fi]
        n = len(X)
        self.split = int(n * 0.8)
        Xtr, Xte, ytr, yte = X[:self.split], X[self.split:], y[:self.split], y[self.split:]
        self.cards = {}
        t0 = time.time()
        # --- gradient boosting (predictive baseline) ------------------------------
        if retrain_gbm or prev is None or prev.gbm is None:
            gbm = GradientBoostingClassifier(n_estimators=60, max_depth=3, learning_rate=0.12, subsample=0.8, random_state=0)
            gbm.fit(Xtr, ytr)
            self.gbm, size = _session(gbm, X, {id(gbm): {"zipmap": False}})
            self.gbm_size = size
            self.gbm_imp = gbm.feature_importances_
        else:
            self.gbm, self.gbm_size, self.gbm_imp = prev.gbm, prev.gbm_size, prev.gbm_imp
        p_gbm = self.gbm_proba(Xte)
        nsrc = len(cm.src)
        p_causal = _sig(Xte[:, :nsrc] @ cm.params["hw"] + cm.params["hb"])
        auc = lambda p: float(roc_auc_score(yte, p)) if 0 < yte.sum() < len(yte) else float("nan")
        imp = {}
        for k, s in enumerate(cm.src):
            imp[cm.keys[s]] = float(sum(self.gbm_imp[k + l * nsrc] for l in range(len(self.gbm_imp) // nsrc)))
        self.cards["gbm"] = {"name": "Gradient boosting failure predictor", "kind": "Predictive (correlation-only)",
                             "runtime": "ONNX Runtime", "auc": auc(p_gbm), "size_kb": self.gbm_size // 1024,
                             "importance": dict(sorted(imp.items(), key=lambda x: -x[1])[:6])}
        self.cards["causal"] = {"name": "Causal hazard model", "kind": "Structural (discovered parents only)",
                                "runtime": "NumPy", "auc": auc(p_causal),
                                "parents": [cm.keys[a] for (a, b) in cm.edges if b == cm.fi]}
        # --- isolation forest (early warning) ---------------------------------------
        S = cm.Z[:, cm.src]
        iso = IsolationForest(n_estimators=60, max_samples=256, random_state=0).fit(S)
        self.iso, isz = _session(iso, S)
        sc = self._iso_raw(S)
        self.iso_lo, self.iso_hi = float(np.percentile(sc, 50)), float(np.percentile(sc, 99.5))
        self.cards["iso"] = {"name": "Isolation Forest anomaly detector", "kind": "Unsupervised early warning",
                             "runtime": "ONNX Runtime", "size_kb": isz // 1024}
        self.neural = prev.neural if prev is not None and prev.neural and prev.neural["edges"] == set(cm.edges) else None
        if self.neural:
            self.cards["neural"] = prev.cards.get("neural")
        self.train_s = round(time.time() - t0, 2)

    # ------------------------------------------------------------------ inference
    def gbm_proba(self, X):
        out = _run(self.gbm, X)
        return out[1][:, 1]

    def _iso_raw(self, S):
        out = _run(self.iso, S)
        return -np.asarray(out[1]).ravel()     # higher = more anomalous

    def anomaly(self, z_row):
        raw = float(self._iso_raw(z_row[None, self.cm.src])[0])
        return float(np.clip((raw - self.iso_lo) / max(self.iso_hi - self.iso_lo, 1e-9), 0, 1))

    def naive_effect(self, interventions, H):
        """A predictive model's (wrong) view of an intervention: shift the feature, no causal propagation."""
        cm = self.cm
        f = np.concatenate([cm.last[-l][cm.src] for l in range(1, 3)])[None]
        g = f.copy()
        for i, d in interventions.items():
            if i in cm.src:
                k = cm.src.index(i)
                g[0, k] += d
                g[0, k + len(cm.src)] += d
        h0, h1 = self.gbm_proba(np.vstack([f, g]))
        p0, p1 = 1 - (1 - h0) ** H, 1 - (1 - h1) ** H
        return float(p0), float(p1)

    # ------------------------------------------------------------------ neural SCM
    def train_neural(self):
        cm = self.cm
        X, Y = cm.X, cm.Y
        tr = slice(0, self.split)
        te = slice(self.split, None)
        nets, s, r2n, r2l = {}, np.zeros(cm.V), [], []
        t0 = time.time()
        for j in cm.cont:
            cols = (cm._cols(j) if j in cm.src else []) + [cc for (a, b) in cm.edges if b == j for cc in cm._cols(a)]
            mlp = MLPRegressor(hidden_layer_sizes=(24, 12), activation="tanh", max_iter=300, early_stopping=True,
                               learning_rate_init=3e-3, random_state=0)
            mlp.fit(X[tr][:, cols], Y[tr, j])
            sess, _ = _session(mlp, X[:, cols])
            pred = _run(sess, X[:, cols])[0].ravel()
            res = Y[:, j] - pred
            s[j] = float(res[tr].std())
            lin = X[:, cols] @ cm.params["W"][j, cols] + cm.params["c"][j]
            var = Y[te, j].var() + 1e-9
            r2n.append(1 - float(((Y[te, j] - pred[te]) ** 2).mean()) / var)
            r2l.append(1 - float(((Y[te, j] - lin[te]) ** 2).mean()) / var)
            nets[j] = (cols, sess)
        self.neural = {"nets": nets, "s": s, "edges": set(cm.edges)}
        self.cards["neural"] = {"name": "Neural structural causal model", "kind": "Graph-masked MLP per node (24-12, tanh)",
                                "runtime": "ONNX Runtime", "r2_neural": float(np.mean(r2n)), "r2_linear": float(np.mean(r2l)),
                                "nodes": len(nets), "train_s": round(time.time() - t0, 2)}
        return self.cards["neural"]

    def neural_params(self):
        if not self.neural:
            return None
        cm, nets = self.cm, self.neural["nets"]

        def predict(F):
            out = np.zeros((len(F), cm.V))
            for j, (cols, sess) in nets.items():
                out[:, j] = _run(sess, F[:, cols])[0].ravel()
            return out
        return {**cm.params, "predict": predict, "s": self.neural["s"]}
