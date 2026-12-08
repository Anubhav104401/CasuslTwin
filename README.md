# CausalTwin: AI that discovers *why* a system is failing, and fixes it

> SpectoV hackathon · problem **SNH-AI-01**: a causal digital twin that keeps rebuilding a causal graph of a live system, separates correlation from causation, simulates what-if interventions, recommends the **smallest** change that prevents the failure, applies it, and checks afterwards whether the prediction was right.

Most predictive-maintenance models say *"82% failure probability"*. CausalTwin says (illustrative output; live numbers vary with the stream):

> **Reduce Feed rate by 7%** → failure risk 78% → 41% (80% interval 35–47%), acting through *Feed rate → Vibration → Spindle failure*.
> Changing **Conveyor speed** produces **negligible improvement**: it has no causal path to failure.
> **Acoustic emission** correlates with failure (r = 0.49) but is a symptom: forcing it down changes nothing. A gradient-boosting model would have predicted a large drop.
> *Fix verified: predicted 12%, realised 12% (without the fix: 32%).*

![python](https://img.shields.io/badge/python-3.12-blue) ![onnx](https://img.shields.io/badge/inference-ONNX%20Runtime-a78bfa) ![llm](https://img.shields.io/badge/LLM-Gemini%20(grounded)-4fd1ff) ![db](https://img.shields.io/badge/DB-TimescaleDB-34d399)

![Control room: live causal graph, failure risk and the smallest fix](docs/img/control.png)

| AI insights (grounded LLM + Shapley root cause) | Model zoo (accuracy is not advice) |
|---|---|
| ![AI insights](docs/img/insights.png) | ![Model zoo](docs/img/models.png) |
| **Incidents and verified fixes** | **3D / AR twin** |
| ![Incidents](docs/img/incidents.png) | ![3D twin](docs/img/twin3d.png) |

> **Live demo:** https://causaltwin.duckdns.org (guided tour: https://causaltwin.duckdns.org/?demo)
>
> **Fastest way to judge it:** open the app and press **▶ Guided demo** (or go to `/?demo`). Twelve narrated steps perform every action themselves in about three minutes. Every tab is also a deep link: `/#insights`, `/#incidents`, `/#models`, `/#twin3d`, `/#integrations`.

## What it does

| Brief requirement | How CausalTwin does it | Where in the UI |
|---|---|---|
| Ingest heterogeneous time-series + events | Sensors, setpoints and 0/1 event logs from the simulator, a CSV upload, REST (`/api/ingest`) or MQTT from a real device | Telemetry, *Your CSV*, Edge device |
| Discover causal relationships | **Conditional Granger / PCMCI-style tests** on a lagged design (F-tests; logistic Wald tests for the failure node), conditioning on every other variable | Dynamic causal graph |
| Separate correlation from causation | Correlation vs effect under an actual intervention; a gradient-boosting model is shown side by side to prove that high AUC ≠ good advice | Correlation ≠ causation, Model zoo |
| Simulate what-if interventions | Structural causal model with shift interventions `do(X := f(pa(X)) + δ)`; 300 Monte Carlo rollouts with common random numbers, 6 bootstrap models for bands; switchable **linear or neural SCM** | What-if simulator |
| Predict downstream effects | Failure-probability trajectory over the horizon plus the causal path(s) the change acts through | What-if chart |
| Recommend the smallest intervention | Bisection per lever for the minimum % change, ranked by operating cost; a two-lever optimiser proposes a cheaper combined plan; negligible levers are flagged | Smallest fix |
| Confidence / explanation layer | p-values, lags, bootstrap stability, 80% intervals, exact **Shapley root cause**, calibration of every forecast against what really happened | Edge evidence, AI insights, Model zoo |
| Dynamic graph | Relearns every 30 steps on a 2,000-step window; injected faults change the true system and new edges glow; a **time-travel slider** replays graph versions | Inject fault, graph slider |
| Demonstration | Two simulated worlds with hidden ground truth (CNC spindle line, checkout microservice), so discovery is scored live (precision 1.00, recall ≈ 0.9) | Score vs ground truth |

### Beyond the brief

- **Closed loop.** ⚡ *Apply* pushes a fix into the running system. The twin replays the same random future without the fix (a counterfactual) and reports predicted vs realised vs counterfactual risk.
- **Incidents.** Risk above threshold for 3 steps opens an incident with its root cause; it resolves after 8 calm steps. Everything is stored (SQLite locally, TimescaleDB hypertables in production).
- **AI insights.** A trading-app-style pulse (risk ▲/▼ vs an hour ago, alarms, top movers in σ, cause vs symptom tags) and an AI highlight with next best actions. Gemini writes the prose from a computed fact sheet; every number comes from the twin, and a deterministic writer takes over if the LLM is unavailable. *Ask the twin* answers questions grounded in the live graph.
- **Model zoo on ONNX Runtime.** Gradient boosting (predictive baseline), Isolation Forest (label-free early warning), and a graph-masked neural SCM (one MLP per node, inputs restricted to its causal parents). All exported with skl2onnx, the same artefact an edge device would run.
- **Alerts with a fix button.** Email (Gmail SMTP), Slack (Block Kit + signed interactivity), Telegram (inline buttons, `/status`), monday.com incident board (GraphQL), Google Sheets audit ledger, generic webhooks.
- **3D / AR twin.** three.js causal graph with live values and pulsing edges; WebXR AR on supported phones.
- **Operations.** Per-visitor twin sessions, rate limiting, API-key ingest, Prometheus `/metrics` with a Grafana dashboard, edge device agent, Docker Compose, CI that tests and redeploys.
- **Connect your system.** `/connect` is a developer guide for REST, MQTT, CSV, webhooks, metrics and gateways.

## Run locally

```bash
python -m venv .venv
.venv/Scripts/activate        # Windows  (Linux/macOS: source .venv/bin/activate)
pip install -r requirements-dev.txt
cp .env.example .env          # optional: add any integration tokens
uvicorn app.main:app --reload
# open http://localhost:8000
pytest -q                     # engine, models, closed loop, API
```

## Demo script (4 minutes)

The **▶ Guided demo** button plays this script automatically. To present it by hand:

1. **The problem.** The gauge shows the risk; the graph shows *why*.
2. **Correlation trap.** *Acoustic emission* is the most correlated variable, yet marked spurious. In the what-if, enable *Intervene on sensors* and push it −30%: the twin predicts no change; gradient boosting predicts a big drop. The Model zoo shows GBM has the higher AUC: accuracy is not advice.
3. **Smallest fix → apply → verify.** Press ⚡ *Apply* on the best recommendation (or the combined plan). Within 15 steps *Incidents & fixes* shows predicted vs realised vs without-fix.
4. **Dynamic graph and incidents.** ⚡ *Inject fault → Lubrication loss*, then ⏩ *+2h*: a new edge appears, an incident opens with its Shapley root cause, alerts go out with an *Apply fix* button. Drag the time-travel slider to compare graph versions.
5. **AI insights.** The pulse tiles and the AI highlight summarise the last hour; ask *“Why is risk rising?”*.
6. **3D / AR** and **Connect your system** for the finish.

## Architecture

```
app/
  scenarios.py     ground-truth SCMs (used by the simulator and the scorer, never by the learner)
  simulator.py     telemetry, faults, operator drift
  engine.py        discovery → SCM fit → Monte Carlo do() → bootstrap confidence
  zoo.py           GBM, Isolation Forest, neural SCM → ONNX Runtime
  twin.py          live twin: window, relearning, what-if, recommender, optimiser, closed loop, incidents, Shapley
  insights.py      fact sheet → tickers, Gemini/template insight, grounded chat
  integrations.py  email, Slack, Telegram, monday.com, Sheets, webhooks
  ingest.py        MQTT subscriber
  db.py            SQLAlchemy Core: SQLite or TimescaleDB
  config.py        settings from .env
  main.py          FastAPI: sessions, REST, WebSocket loop, alerts, metrics
edge/device.py     reference edge agent (MQTT or REST)
static/            zero-build front end: index (vanilla JS + SVG), ar.html (three.js/WebXR), connect.html (docs)
deploy/            Caddy, Oracle VM setup, DuckDNS, Grafana dashboard
```

Limitations (stated honestly): discovery assumes effects appear with a lag of 1–2 steps; unobserved confounders acting at the same lag can still produce spurious edges; the neural SCM fits the discovered graph, so it inherits discovery errors; actuation is only enabled for simulated sources.

## Deploy (Oracle Cloud + DuckDNS + HTTPS)

On an Ubuntu VM with ports 80/443 open in the VCN security list:

```bash
export DUCKDNS_SUBDOMAIN=yourname DUCKDNS_TOKEN=... REPO=https://github.com/<you>/causaltwin.git
curl -fsSL https://raw.githubusercontent.com/<you>/causaltwin/main/deploy/setup_vm.sh | bash
```

This installs Docker, opens the VM firewall, registers DuckDNS, generates database/API/metrics secrets into `.env` (keeping any tokens you copied there) and starts TimescaleDB, the app, Caddy (automatic HTTPS) and the edge agent. Updates: `bash ~/causaltwin/deploy/update.sh`, or automatically from GitHub Actions when the repository variable `DEPLOY_ENABLED=true` and secrets `OCI_HOST`, `OCI_SSH_KEY` are set.
