"""Edge device simulator: a CNC machine controller that publishes telemetry once per second.

Over MQTT (HiveMQ Cloud or any broker):   python -m edge.device
Over HTTPS to the REST ingest endpoint:    python -m edge.device --rest https://<host> --key <API_KEY>
Reads MQTT_HOST / MQTT_PORT / MQTT_USER / MQTT_PASS / MQTT_TOPIC from the environment or .env.
"""
import argparse
import json
import ssl
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.config import settings  # noqa: E402
from app.scenarios import CNC  # noqa: E402
from app.simulator import Simulator  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rest", help="base URL for REST ingest instead of MQTT")
    ap.add_argument("--key", default=settings.api_key)
    ap.add_argument("--hz", type=float, default=1.0)
    a = ap.parse_args()
    sim = Simulator(CNC, seed=99)
    if a.rest:
        import httpx
        send = lambda v: httpx.post(f"{a.rest}/api/ingest/edge", json={"rows": [v]}, headers={"X-API-Key": a.key}, timeout=10)
    else:
        import paho.mqtt.client as mqtt
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"cnc-01-{int(time.time())}")
        if settings.mqtt_user:
            c.username_pw_set(settings.mqtt_user, settings.mqtt_pass)
        if settings.mqtt_tls:
            c.tls_set(cert_reqs=ssl.CERT_REQUIRED)
        c.connect(settings.mqtt_host, settings.mqtt_port, 30)
        c.loop_start()
        send = lambda v: c.publish(settings.mqtt_topic, json.dumps({"device": "cnc-01", "ts": time.time(), "values": v}), qos=1)
    print(f"edge device cnc-01 publishing at {a.hz} Hz via {'REST' if a.rest else 'MQTT ' + settings.mqtt_host}")
    n = 0
    while True:
        if n % 150 == 0:
            sim.nudge()
        row, _ = sim.step()
        send({k: round(float(x), 4) for k, x in zip(sim.keys, row)})
        n += 1
        time.sleep(1 / a.hz)


if __name__ == "__main__":
    main()
