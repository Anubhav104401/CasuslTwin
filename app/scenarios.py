"""Ground-truth worlds the digital twin observes.

Each scenario is a lagged structural causal model (SCM) written in standardised
"z-space": every variable is a deviation from its nominal value, measured in
units of `scale`.  The twin never reads these equations; it only sees the
physical telemetry they produce and has to rediscover the structure.  Keeping
the truth here lets us score the discovery engine (precision / recall).
"""

# role: env (exogenous), ctrl (operator can change it), state (internal),
#       sensor (pure observation), event (0/1 log), failure (0/1 alarm)

CNC = {
    "id": "cnc",
    "name": "CNC Spindle Line",
    "domain": "Manufacturing",
    "step_label": "1 min",
    "failure_label": "Spindle failure",
    "vars": [
        {"key": "ambient_temp", "label": "Ambient temp", "unit": "°C", "nominal": 24, "scale": 3, "role": "env", "dp": 1},
        {"key": "humidity", "label": "Humidity", "unit": "%RH", "nominal": 45, "scale": 6, "role": "sensor", "dp": 0},
        {"key": "spindle_speed", "label": "Spindle speed", "unit": "rpm", "nominal": 12000, "scale": 900, "role": "ctrl", "dp": 0, "cost": 1.0},
        {"key": "feed_rate", "label": "Feed rate", "unit": "mm/min", "nominal": 800, "scale": 70, "role": "ctrl", "dp": 0, "cost": 1.2},
        {"key": "coolant_flow", "label": "Coolant flow", "unit": "L/min", "nominal": 20, "scale": 2.5, "role": "ctrl", "dp": 1, "cost": 0.4},
        {"key": "conveyor_speed", "label": "Conveyor speed", "unit": "m/min", "nominal": 12, "scale": 1.5, "role": "ctrl", "dp": 1, "cost": 0.8},
        {"key": "spindle_temp", "label": "Spindle temp", "unit": "°C", "nominal": 62, "scale": 6, "role": "state", "dp": 1},
        {"key": "vibration", "label": "Vibration", "unit": "mm/s", "nominal": 2.8, "scale": 0.7, "role": "state", "dp": 2},
        {"key": "tool_wear", "label": "Tool wear", "unit": "%", "nominal": 40, "scale": 18, "role": "state", "dp": 0},
        {"key": "acoustic", "label": "Acoustic emission", "unit": "dB", "nominal": 78, "scale": 4, "role": "sensor", "dp": 1},
        {"key": "power_draw", "label": "Power draw", "unit": "kW", "nominal": 18, "scale": 2.5, "role": "sensor", "dp": 1},
        {"key": "tool_change", "label": "Tool change", "unit": "event", "nominal": 0, "scale": 1, "role": "event", "dp": 0, "rate": 0.008},
        {"key": "failure", "label": "Spindle failure", "unit": "alarm", "nominal": 0, "scale": 1, "role": "failure", "dp": 0},
    ],
    # autoregression and noise of every continuous variable
    "ar": {"ambient_temp": 0.98, "humidity": 0.5, "spindle_temp": 0.5, "vibration": 0.5, "tool_wear": 0.97,
           "acoustic": 0.3, "power_draw": 0.4},
    "noise": {"ambient_temp": 0.08, "humidity": 0.3, "spindle_temp": 0.3, "vibration": 0.3, "tool_wear": 0.08,
              "acoustic": 0.3, "power_draw": 0.25},
    "edges": [
        ("ambient_temp", "humidity", 0.6),
        ("ambient_temp", "spindle_temp", 0.35),
        ("spindle_speed", "spindle_temp", 0.5),
        ("coolant_flow", "spindle_temp", -0.55),
        ("feed_rate", "vibration", 0.6),
        ("tool_wear", "vibration", 0.3),
        ("feed_rate", "tool_wear", 0.03),
        ("spindle_temp", "tool_wear", 0.02),
        ("tool_change", "tool_wear", -2.0),
        ("tool_wear", "acoustic", 0.7),
        ("vibration", "acoustic", 0.35),
        ("spindle_speed", "power_draw", 0.45),
        ("feed_rate", "power_draw", 0.35),
        ("conveyor_speed", "power_draw", 0.3),
    ],
    "hazard": {"intercept": -4.5, "vibration": 1.2, "spindle_temp": 1.0, "tool_wear": 1.0},
    "faults": {
        "coolant_degradation": {"label": "Coolant pump degradation", "setpoint": {"coolant_flow": -1.8}},
        "lubrication_loss": {"label": "Lubrication loss (new causal link)", "edges": [("spindle_temp", "vibration", 0.9)],
                             "setpoint": {"ambient_temp": 1.2}},   # dry bearings: heat now shakes the spindle, friction warms the enclosure
        "heatwave": {"label": "Ambient heatwave", "setpoint": {"ambient_temp": 2.5}},
    },
}

CLOUD = {
    "id": "cloud",
    "name": "Checkout Microservice",
    "domain": "Cloud infrastructure",
    "step_label": "1 min",
    "failure_label": "SLO breach",
    "vars": [
        {"key": "traffic", "label": "Traffic", "unit": "rps", "nominal": 2400, "scale": 500, "role": "env", "dp": 0},
        {"key": "deploy", "label": "Deploy", "unit": "event", "nominal": 0, "scale": 1, "role": "event", "dp": 0, "rate": 0.004},
        {"key": "replicas", "label": "Replica count", "unit": "pods", "nominal": 12, "scale": 2, "role": "ctrl", "dp": 1, "cost": 1.0},
        {"key": "cache_ttl", "label": "Cache TTL", "unit": "s", "nominal": 300, "scale": 90, "role": "ctrl", "dp": 0, "cost": 0.5},
        {"key": "db_pool", "label": "DB pool size", "unit": "conns", "nominal": 50, "scale": 10, "role": "ctrl", "dp": 0, "cost": 0.6},
        {"key": "log_level", "label": "Log verbosity", "unit": "lvl", "nominal": 3, "scale": 1, "role": "ctrl", "dp": 2, "cost": 0.2},
        {"key": "cache_hit", "label": "Cache hit rate", "unit": "%", "nominal": 88, "scale": 4, "role": "state", "dp": 1},
        {"key": "cpu", "label": "CPU utilisation", "unit": "%", "nominal": 55, "scale": 12, "role": "state", "dp": 0},
        {"key": "db_load", "label": "DB load", "unit": "%", "nominal": 50, "scale": 14, "role": "state", "dp": 0},
        {"key": "queue_depth", "label": "Queue depth", "unit": "req", "nominal": 40, "scale": 15, "role": "state", "dp": 0},
        {"key": "p99", "label": "p99 latency", "unit": "ms", "nominal": 180, "scale": 45, "role": "state", "dp": 0},
        {"key": "error_logs", "label": "Error log rate", "unit": "/min", "nominal": 30, "scale": 10, "role": "sensor", "dp": 0},
        {"key": "disk_io", "label": "Disk I/O", "unit": "MB/s", "nominal": 80, "scale": 15, "role": "sensor", "dp": 0},
        {"key": "failure", "label": "SLO breach", "unit": "alarm", "nominal": 0, "scale": 1, "role": "failure", "dp": 0},
    ],
    "ar": {"traffic": 0.97, "cache_hit": 0.6, "cpu": 0.5, "db_load": 0.5, "queue_depth": 0.55, "p99": 0.4,
           "error_logs": 0.3, "disk_io": 0.4},
    "noise": {"traffic": 0.12, "cache_hit": 0.25, "cpu": 0.25, "db_load": 0.25, "queue_depth": 0.25, "p99": 0.25,
              "error_logs": 0.3, "disk_io": 0.25},
    "edges": [
        ("cache_ttl", "cache_hit", 0.5),
        ("deploy", "cache_hit", -1.5),
        ("traffic", "cpu", 0.55),
        ("replicas", "cpu", -0.55),
        ("traffic", "db_load", 0.4),
        ("cache_hit", "db_load", -0.55),
        ("db_load", "queue_depth", 0.5),
        ("db_pool", "queue_depth", -0.45),
        ("cpu", "p99", 0.5),
        ("queue_depth", "p99", 0.5),
        ("p99", "error_logs", 0.75),
        ("log_level", "disk_io", 0.6),
        ("traffic", "disk_io", 0.3),
    ],
    "hazard": {"intercept": -5.0, "p99": 2.0, "cpu": 1.0},
    "faults": {
        "traffic_spike": {"label": "Flash-sale traffic spike", "setpoint": {"traffic": 2.2}},
        "db_degradation": {"label": "DB index regression (new causal link)", "edges": [("db_load", "p99", 0.55)]},
        "bad_deploy": {"label": "Bad deploy (cache flush)", "pulse": "deploy"},
    },
}

SCENARIOS = {s["id"]: s for s in (CNC, CLOUD)}
