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
