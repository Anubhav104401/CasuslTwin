import numpy as np
from fastapi.testclient import TestClient

from app.main import app
from app.twin import Twin


def test_discovery_recovers_ground_truth():
    tw = Twin("cnc")
    m = tw.model.graph(tw.truth())["metrics"]
    assert m["precision"] >= 0.9 and m["recall"] >= 0.7


def test_spurious_sensor_has_no_causal_effect():
    tw = Twin("cnc")
    rows = {r["key"]: r for r in tw.correlation_vs_causation()}
    assert abs(rows["acoustic"]["corr"]) > 0.3          # strongly correlated with failure...
    assert not rows["acoustic"]["has_path"]              # ...but not a cause
    assert rows["acoustic"]["causal"] < 0.01
    assert rows["feed_rate"]["causal"] > 0.05            # a real lever


def test_recommender_flags_negligible_lever():
    r = Twin("cnc").recommend(0.5)
    assert any(n["key"] == "conveyor_speed" for n in r["negligible"])
    assert r["recommendations"] and r["recommendations"][0]["p_after"] < r["p_base"]


def test_intervention_on_cause_beats_correlate():
    tw = Twin("cloud")
    w = tw.whatif({"replicas": 10})
    assert w["p_after"] < w["p_base"]
    n = tw.whatif({"error_logs": -20})
    assert abs(n["p_after"] - n["p_base"]) < 0.02


def test_api_roundtrip():
    with TestClient(app) as c:
        assert c.get("/api/health").json()["ok"]
        r = c.post("/api/whatif", json={"changes": {"feed_rate": -7}}).json()
        assert len(r["baseline"]) == 15 and np.isfinite(r["p_after"])
        assert c.post("/api/whatif", json={"changes": {"nope": 1}}).status_code == 422


# ---------------------------------------------------------------- v2
def test_shapley_root_cause_is_exact():
    rc = Twin("cnc").root_cause()
    assert abs(sum(d["shapley"] for d in rc["drivers"]) - (rc["hazard"] - rc["normal"])) < 1e-9


def test_model_zoo_and_neural_scm():
    tw = Twin("cnc")
    cards = tw.models()
    assert cards["gbm"]["auc"] > 0.6 and cards["causal"]["auc"] > 0.6
    assert 0 <= tw.anomaly <= 1
    nn = tw.zoo.train_neural()
    assert nn["r2_neural"] > 0.5
    w = tw.whatif({"feed_rate": -15}, engine="neural")
    assert w["engine"] == "neural" and w["p_after"] < w["p_base"]


def test_closed_loop_fix_is_verified():
    tw = Twin("cnc")
    a = tw.apply({"feed_rate": -15})
    for _ in range(20):
        tw.step()
        tw.current_risk()
    assert a["p_real"] is not None and 0 <= a["p_real"] <= 1


def test_insight_template_and_chat_fallback():
    from app import insights
    tw = Twin("cnc")
    rec = tw.recommend(0.5)
    d = insights.insight(tw, rec)
    assert d["insight"]["headline"] and d["tickers"]
    assert insights.chat(tw, rec, "what is the root cause?")["answer"]


def test_api_v2_security_and_sessions():
    with TestClient(app) as c:
        assert c.post("/api/ingest/edge", json={"rows": [{"x": 1}]}).status_code == 401
        a = c.get("/api/state", headers={"X-Session": "alice"}).json()
        c.post("/api/scenario/cloud", headers={"X-Session": "bob"})
        b = c.get("/api/state", headers={"X-Session": "bob"}).json()
        assert a["scenario"]["id"] == "cnc" and b["scenario"]["id"] == "cloud"
        assert c.get("/api/insight", headers={"X-Session": "alice"}).json()["insight"]["headline"]