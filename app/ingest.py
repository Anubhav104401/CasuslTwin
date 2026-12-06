"""MQTT ingestion (HiveMQ Cloud or any broker). Runs paho's network loop in its own thread."""
import json
import logging
import ssl
import time

from .config import settings

log = logging.getLogger("causaltwin.mqtt")
STATUS = {"connected": False, "messages": 0, "last": None, "error": None}


def start(on_values):
    """on_values(dict) is called from the MQTT thread for every telemetry message."""
    if not settings.mqtt_host:
        return None
    import paho.mqtt.client as mqtt

    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"causaltwin-server-{int(time.time())}")
    if settings.mqtt_user:
        c.username_pw_set(settings.mqtt_user, settings.mqtt_pass)
    if settings.mqtt_tls:
        c.tls_set(cert_reqs=ssl.CERT_REQUIRED)

    def on_connect(client, userdata, flags, reason, props):
        STATUS["connected"] = reason == 0
        STATUS["error"] = None if reason == 0 else str(reason)
        client.subscribe(settings.mqtt_topic, qos=1)
        log.info("mqtt connected (%s), subscribed to %s", reason, settings.mqtt_topic)

    def on_disconnect(client, userdata, flags, reason, props):
        STATUS["connected"] = False

    def on_message(client, userdata, msg):
        try:
            j = json.loads(msg.payload)
            on_values(j.get("values", j))
            STATUS["messages"] += 1
            STATUS["last"] = time.time()
        except Exception as e:
            STATUS["error"] = f"bad message: {e}"

    c.on_connect, c.on_disconnect, c.on_message = on_connect, on_disconnect, on_message
    c.reconnect_delay_set(2, 60)
    c.connect_async(settings.mqtt_host, settings.mqtt_port, keepalive=30)
    c.loop_start()
    return c
