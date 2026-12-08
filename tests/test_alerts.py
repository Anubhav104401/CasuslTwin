import pytest

from app import integrations, subscribers


@pytest.fixture(autouse=True)
def isolated_state(tmp_path, monkeypatch):
    monkeypatch.setattr(integrations, "STATE_FILE", tmp_path / "state.json")
    subscribers._CACHE.update(t=0.0, v={})
    subscribers.ARMED.clear()


def test_validation_rejects_bad_input():
    with pytest.raises(ValueError):
        subscribers.upsert("s1", {"email": "not-an-email"})
    with pytest.raises(ValueError):
        subscribers.upsert("s1", {"slack": "http://169.254.169.254/latest"})
    with pytest.raises(ValueError):
        subscribers.upsert("s1", {"discord": "https://evil.example/api/webhooks/1/x"})
    s = subscribers.upsert("s1", {"name": "<script>Judge", "email": "judge@example.com", "threshold": 0.05})
    assert s["name"] == "scriptJudge" and s["threshold"] == 0.3
    assert "sid" not in subscribers.public(s) and "key" not in subscribers.public(s)


def test_threshold_crossing_has_hysteresis_and_cooldown():
    s = subscribers.upsert("s1", {"email": "judge@example.com", "threshold": 0.6})
    s["last_sent"] = 0
    assert subscribers.crossings([s], 0.5) == []
    assert [k for _, k in subscribers.crossings([s], 0.65)] == ["warning"]
    assert subscribers.crossings([s], 0.58) == []            # inside the hysteresis band: no flapping
    assert [k for _, k in subscribers.crossings([s], 0.4)] == ["resolved"]
    assert subscribers.crossings([s], 0.7) == []             # cooldown: no second warning right away


def test_unsubscribe_needs_the_key():
    s = subscribers.upsert("s1", {"email": "judge@example.com"})
    assert subscribers.remove(sub_id=s["id"], key="wrong") is None
    assert subscribers.remove(sub_id=s["id"], key=s["key"])["id"] == s["id"]
