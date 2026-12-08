# CausalTwin

### A causal digital twin that finds out *why* a system is failing, proves it, fixes it, and checks that the fix worked.

> **SpectoV Hackathon · Problem SNH-AI-01**
>
> 🌐 **Live:** https://causaltwin.duckdns.org  ·  ▶ **Guided demo (3 min, plays itself):** https://causaltwin.duckdns.org/?demo  ·  🔌 **Developer guide:** https://causaltwin.duckdns.org/connect

![python](https://img.shields.io/badge/python-3.12-blue) ![fastapi](https://img.shields.io/badge/API-FastAPI-009688) ![onnx](https://img.shields.io/badge/inference-ONNX%20Runtime-a78bfa) ![llm](https://img.shields.io/badge/LLM-Gemini%20(grounded)-4fd1ff) ![db](https://img.shields.io/badge/DB-TimescaleDB-34d399) ![mqtt](https://img.shields.io/badge/IoT-HiveMQ%20MQTT-f0b429) ![tests](https://img.shields.io/badge/tests-13%20passing-brightgreen)

![Control room: live causal graph, failure risk and the smallest fix](docs/img/control.png)

<table>
<tr>
<td width="50%"><b>🥽 3D causal twin (WebXR / AR)</b><br><img src="docs/img/twin3d.png" alt="3D causal twin"></td>
<td width="50%"><b>✨ AI insights (grounded Gemini)</b><br><img src="docs/img/insights.png" alt="AI insights"></td>
</tr>
<tr>
<td><b>🚨 Incidents &amp; fixes (closed loop)</b><br><img src="docs/img/incidents.png" alt="Incidents and fixes"></td>
<td><b>🧠 Model zoo (ONNX)</b><br><img src="docs/img/models.png" alt="Model zoo"></td>
</tr>
<tr>
<td><b>🔔 Get alerts on your phone (your own e-mail, Telegram, Slack, Discord)</b><br><img src="docs/img/alerts.png" alt="Personal alerts panel"></td>
<td><b>🔌 Integrations (Slack, Telegram, Gmail, monday.com, Sheets, MQTT)</b><br><img src="docs/img/integrations.png" alt="Integrations"></td>
</tr>
</table>

---

## Contents
1. [The 60-second pitch](#the-60-second-pitch)
2. [How to judge it in 3 minutes](#how-to-judge-it-in-3-minutes)
3. [How it works](#how-it-works)
4. [Every requirement of the brief, and where to see it](#every-requirement-of-the-brief-and-where-to-see-it)
5. [Feature tour, tab by tab](#feature-tour-tab-by-tab)
6. [The models](#the-models)
7. [External services: what each one does and why it is there](#external-services-what-each-one-does-and-why-it-is-there)
8. [Technology choices](#technology-choices)
9. [Architecture](#architecture)
10. [Security, reliability and honesty](#security-reliability-and-honesty)
11. [Run it yourself](#run-it-yourself)
12. [Deploy it](#deploy-it)
13. [Limitations and what comes next](#limitations-and-what-comes-next)

---

## The 60-second pitch

A normal predictive-maintenance model says *"82% chance of failure"*. That is not actionable: it does not say **what to change**, and when it ranks "important features" it often ranks **symptoms**. A louder spindle correlates with failure, but making it quieter fixes nothing.

CausalTwin answers the questions an operator actually has:

| Question | CausalTwin's answer (live example) |
|---|---|
| **Why** is it failing? | *Vibration is the main driver (Shapley share of hazard), pushed by tool wear and feed rate.* |
| Which signals are **causes**, which are **symptoms**? | *Acoustic emission correlates with failure (r ≈ 0.5) but is a symptom: forcing it down changes nothing.* |
| What is the **smallest** change that prevents it? | *Increase coolant flow by 13% (19.1 → 21.6 L/min): risk 42% → 21% (80% interval 16–34%), acting through coolant → spindle temp → failure.* |
| What should I **not** waste money on? | *Conveyor speed: no causal path to failure, negligible effect.* |
| **Did the fix work?** | *Predicted 21%, realised 19%, and 38% in the same future without the fix.* |

It does this continuously on a live stream, relearning the causal graph every 30 steps, so when the physical system changes (a new fault appears) the graph changes too.

---

## How to judge it in 3 minutes

1. Open **https://causaltwin.duckdns.org/?demo**. The **guided demo** starts by itself: 13 narrated steps that perform every action on the live system (you only press *Next*).
2. Or drive it yourself:
   - Look at the **gauge** (risk) and the **graph** (why).
   - In *What-if*, tick **Intervene on sensors** and push **Acoustic emission −30%**: the causal twin predicts no change, the correlation model predicts a big drop. That is the correlation trap.
   - Press **⚡ Apply** on the best fix. Fifteen steps later the *Incidents & fixes* tab shows predicted vs realised vs without-fix.
   - **⚡ Inject fault → Lubrication loss**, then **⏩ +2h**: a new causal edge appears and an incident opens; alerts go to Slack, Telegram, email, monday.com and Google Sheets.
   - Press **Fix it** on the red incident banner: it clears the fault, applies the twin's smallest fix, verifies it over 2 simulated hours and resolves the incident. Click **CNC Spindle Line** again for a fresh twin.
3. **Get the alert yourself.** Press the glowing **🔔 Get alerts on your phone** button (bottom left, or open [`/#alerts`](https://causaltwin.duckdns.org/#alerts)). Enter your e-mail, tap **Connect Telegram** and press *Start* in the bot, pick your own risk line, then press **⚡ Simulate a failure & get warned**. Within a minute the warning, with its root cause and the smallest fix, lands in your inbox and on your phone.
4. Every tab is a deep link: [`/#insights`](https://causaltwin.duckdns.org/#insights) · [`/#incidents`](https://causaltwin.duckdns.org/#incidents) · [`/#models`](https://causaltwin.duckdns.org/#models) · [`/#twin3d`](https://causaltwin.duckdns.org/#twin3d) · [`/#integrations`](https://causaltwin.duckdns.org/#integrations)

---

## How it works

```mermaid
flowchart LR
    A[Live data<br/>simulator · CSV · REST · MQTT/HiveMQ] --> B[Sliding window<br/>2,000 steps]
    B --> C[Causal discovery<br/>conditional Granger tests<br/>+ bootstrap stability]
    C --> D[Structural causal model<br/>linear or neural equations]
    D --> E[Monte Carlo do-interventions<br/>300 rollouts × 8 bootstrap models]
    E --> F[Recommender<br/>smallest single-lever fix<br/>+ two-lever optimiser]
    D --> G[Explain<br/>exact Shapley root cause<br/>grounded LLM insight]
    F --> H[Apply to the live system]
    H --> I[Verify<br/>predicted vs realised vs counterfactual]
    I --> B
    G --> J[Alerts<br/>Slack · Telegram · Email · monday · Sheets · webhooks]
```

**1. Discover.** For every pair of variables the engine asks: *does X's past still predict Y after conditioning on the past of everything else?* (a conditional Granger test, the core idea behind PCMCI). F-tests for continuous variables, logistic Wald tests for the failure event. Each edge is re-tested on bootstrap resamples, and only stable edges survive. The result is a directed graph with lag, strength (β), p-value and stability on every edge.

**2. Model.** Each variable becomes an equation of its discovered causal parents: a **structural causal model (SCM)**. Two flavours: linear (fast, transparent) and a **graph-masked neural network** per node (captures non-linear effects but is only allowed to see its causal parents).

**3. Simulate.** An intervention is a *shift* `do(X := f(parents) + δ)`. The twin rolls the system forward 15 steps 300 times for each of 8 bootstrap models (2,400 runs per query) with **common random numbers**, so "with" and "without" the change see the same luck and the difference is the effect alone. Output: risk trajectory with an 80% interval and the causal path the change acts through.

**4. Recommend.** For every controllable lever, bisection finds the **smallest** change that meets the target (default: halve the risk), ranked by an operating-cost index. A two-lever optimiser then looks for a cheaper combined plan and must beat the best single lever on cost. Levers with no causal path to failure are reported as negligible.

**5. Explain.** The current hazard is decomposed into contributions of its causal parents with **exact Shapley values**, and each driver is traced upstream ("vibration is high *because* tool wear is high"). Gemini turns a computed fact sheet into a short briefing and next actions; it never sees raw data and cannot invent numbers.

**6. Act and verify (closed loop).** *Apply* changes the live system. At the same moment the twin copies the simulator, random generator included, and replays the same future **without** the fix (a counterfactual). Fifteen steps later it records predicted, realised and counterfactual risk. Every forecast is also scored against reality, which builds the calibration chart.

---

## Every requirement of the brief, and where to see it

| Brief requirement | How CausalTwin meets it | Where in the UI |
|---|---|---|
| Ingest heterogeneous time-series and event data | Continuous sensors, setpoints and 0/1 event logs; sources: built-in simulators, CSV upload, REST `POST /api/ingest/{name}` (API key), MQTT through HiveMQ from a real or simulated edge device | Telemetry card, *Your CSV*, scenario *CNC-01 (edge, live)* |
| Discover causal relationships | Conditional Granger / PCMCI-style tests with bootstrap stability | Dynamic causal graph (click a node or edge for evidence) |
| Separate correlation from causation | Correlation vs effect under intervention for every variable; a gradient-boosting model side by side shows high accuracy ≠ good advice | *Correlation ≠ causation*, *Spurious correlations* toggle, Model zoo |
| Simulate what-if interventions | SCM shift interventions, Monte Carlo with common random numbers, bootstrap bands, linear or neural engine | What-if simulator |
| Predict downstream effects | Full 15-step risk trajectory plus the causal path(s) the change flows through | What-if chart and path text |
| Recommend the minimum intervention | Bisection per lever, cost ranking, two-lever optimiser, negligible levers flagged | *Smallest fix* card |
| Confidence and explanation | p-values, lags, bootstrap stability, 80% intervals, exact Shapley root cause, calibration MAE, grounded AI narrative | Edge evidence, AI insights, Model zoo |
| Dynamic graph | Relearned every 30 steps on a 2,000-step window; injected faults change the true physics and new edges glow; time-travel slider replays every graph version | *Inject fault*, graph time-travel slider, event log |
| Demonstration with ground truth | Simulated CNC spindle line and checkout microservice with hidden true graphs, so discovery is scored live (precision 1.00, recall ≈ 0.83–0.9) | *Score vs ground truth*, header strip |

---

## Feature tour, tab by tab

| Tab | What you see | Why it matters |
|---|---|---|
| **Control room** | Failure-risk gauge, telemetry sparklines, the live causal graph with animated flow, smallest-fix recommendations with *Simulate* / *Apply*, what-if simulator, correlation-vs-causation table, event log | One screen answers *how bad, why, and what to do* |
| **AI insights** | Trading-app style pulse tiles (risk ▲▼ vs an hour ago, alarms, top movers in σ tagged *cause* / *symptom* / *no effect*), AI highlight with next best actions and one-click *Apply best action*, Shapley waterfall, **Ask the twin** chat | A manager can read the situation in 10 seconds; every number is computed, not generated |
| **Incidents & fixes** | Incidents with root cause, duration and peak risk; one-click **Fix it** (clear fault, apply smallest fix, verify, resolve); every applied fix with predicted vs realised vs counterfactual risk; calibration error | Proves the twin's predictions hold up in reality |
| **Model zoo** | GBM vs causal model AUC, feature reliance with *not causal* tags, Isolation Forest anomaly stream, neural SCM training, calibration chart | Shows *why* a causal model is needed even when a black box scores higher |
| **3D / AR twin** | three.js scene of the live graph: glowing nodes with values, pulsing edges, click for details; **WebXR AR** on supported phones | A tangible, spatial view of the system for operators and judges |
| **🔔 Get alerts** (floating button, `/#alerts`) | A panel where *any visitor* routes alerts to themselves: name, e-mail, Telegram (one-tap deep link), optional Slack or Discord webhook, their own risk threshold, *watch my twin* or *the live edge machine*, **Send me a test alert**, **Simulate a failure & get warned**, and a live delivery log with ✓ per channel | Out of the box, alerts go to the owner. This makes the notification pipeline something a judge can feel on their own phone in under a minute |
| **Integrations** | Status of every connected service, alert counters and errors, *Send test alert* | Shows the twin plugged into real tools |
| **Connect your system** (`/connect`) | Developer guide: REST, MQTT, edge agent, CSV rules, webhooks, metrics, gateway pattern | How a real plant would plug in |

The **▶ Guided demo** button walks through all of it in 13 narrated steps, and **✓ Brief checklist** maps every requirement to the live feature.

---

## The models

| Model | Type | Served by | Role |
|---|---|---|---|
| Causal discovery engine | Conditional Granger tests + bootstrap | NumPy / SciPy | Finds the graph |
| Linear SCM | One regression per node over its causal parents | NumPy | Default what-if engine: fast, transparent |
| **Neural SCM** | Graph-masked MLP per node (24-12 units, tanh), inputs restricted to causal parents | **ONNX Runtime** | Non-linear what-ifs that still respect causality |
| Causal hazard model | Logistic model on discovered parents of failure | NumPy | Failure risk and Shapley root cause |
| Gradient boosting | scikit-learn GBM on all variables | **ONNX Runtime** | The correlation-only baseline: higher AUC (≈ 0.88 vs ≈ 0.79) but leans on symptoms, so its what-if answers are wrong |
| Isolation Forest | Unsupervised anomaly detector | **ONNX Runtime** | Early warning without failure labels |
| Gemini (`gemini-flash-latest`, fallback `gemini-flash-lite-latest`) | Large language model | Google AI API | Writes the briefing and answers questions **only from a computed fact sheet** |

All models are trained in the app from the live window (no pre-trained weights to download), and the scikit-learn models are exported with **skl2onnx** so the same artefact could run on an edge device.

---

## External services: what each one does and why it is there

Every integration is **optional**: without a key the app still runs and shows that channel as off. All of them are live on the deployed site.

| Service | What CausalTwin uses it for | How it talks to it | Why this service |
|---|---|---|---|
| **Google Gemini** | AI highlight, next actions and *Ask the twin* chat | REST `generateContent`, JSON mode, grounded on a fact sheet; falls back to a lighter model when busy and to a deterministic writer when offline | Strong, cheap, fast model with a JSON output mode; grounding keeps it from inventing numbers |
| **Slack** | Incident alerts with an **✅ Apply fix** button | Incoming webhook with **Block Kit** messages; button presses come back to `/api/integrations/slack/actions`, verified with Slack's **HMAC-SHA256 signing secret** and a 5-minute replay window | Where operations teams already talk; one click from alert to action |
| **Telegram** | Phone alerts with inline *Apply fix* / *Ignore* buttons, `/status` and `/stop` commands | Bot API with long polling (no public webhook needed). The alerts panel gives each visitor a deep link `t.me/<bot>?start=sub_<id>`, so pressing *Start* links that chat to *their* subscription | Instant mobile push, free, works anywhere |
| **Discord** | Personal alerts for visitors who live on Discord | Channel webhook with a rich embed; only `discord.com/api/webhooks/…` URLs are accepted | Many engineering teams and students use Discord rather than Slack |
| **Gmail (SMTP)** | HTML incident emails to the owner, and personal warnings to anyone who subscribes (greeting, root cause, smallest fix, one-click unsubscribe) | SMTP with STARTTLS on port 587 and a Google **app password** | Universal; reaches managers who are not on chat tools |
| **monday.com** | Incident board: one item per incident, updated with the root cause and resolved automatically | **GraphQL API** (`create_board`, `create_item`, `create_update`, `change_simple_column_value`); the board is created on first use | Shows the twin feeding a real work-management tool; GraphQL lets one request create an item with all its columns |
| **Google Sheets** | Append-only **audit ledger** of every alert, applied fix and verification | Sheets API v4 with a **service account** (JWT via `google-auth`), or an Apps Script web app when keys are blocked | A tamper-evident, shareable log anyone can open; no database access needed |
| **HiveMQ (MQTT)** | Streams live telemetry from the edge device into the twin | MQTT 3.1.1 with QoS 1; the broker runs inside the deployment (`hivemq/hivemq4`), the app subscribes and the edge agent publishes | MQTT is the IIoT standard; HiveMQ is a production-grade broker used in industry |
| **Generic webhooks** | JSON POST of every alert to any URL (Zapier, Teams, n8n, PagerDuty…) | HTTPS POST | Lets a plant connect any tool without code |
| **Prometheus / Grafana** | Metrics: risk, anomaly, edges, precision, MAE, alerts, relearn time | `/metrics` endpoint protected by a bearer token; dashboard JSON in `deploy/grafana-dashboard.json` | Standard observability stack |
| **TimescaleDB** | Stores risk history (hypertable), incidents, actions and alerts | SQLAlchemy Core over psycopg 3 | PostgreSQL with time-series superpowers; SQLite is used automatically for local runs |
| **Oracle Cloud** | Hosts the live demo (Ampere A1 ARM VM, Ubuntu 24.04) | SSH key login, Docker Compose | Generous, fast ARM machines |
| **DuckDNS** | Free domain name `causaltwin.duckdns.org` pointing at the VM | Update URL called from the VM every 5 minutes by cron | Free, simple dynamic DNS |
| **Let's Encrypt (via Caddy)** | Automatic HTTPS certificate and renewal | ACME, handled by Caddy | Free, trusted certificates with zero manual work |
| **GitHub Actions** | Runs the test suite on every push; can redeploy over SSH | Workflow in `.github/workflows/ci-deploy.yml` | Keeps `main` green |

---

## Technology choices

| Layer | Choice | Why |
|---|---|---|
| Causal engine | NumPy + SciPy, written from scratch | Full control and transparency; every test statistic is inspectable; no heavy dependency |
| ML models | scikit-learn → **skl2onnx** → **ONNX Runtime** | Train in Python, serve a portable, fast, edge-ready artefact |
| API server | **FastAPI** + Uvicorn, WebSocket for the live stream | Async, typed, automatic validation, very fast |
| Warm twin pool | One prebuilt twin per scenario, refilled on a background thread | Building a twin takes ~12 s on the VM; visitors and scenario switches get one in milliseconds |
| Front end | Vanilla JS + SVG, no build step; **three.js** + **WebXR** for 3D/AR | Loads instantly, nothing to compile, works on any browser |
| Storage | SQLAlchemy Core: SQLite locally, **TimescaleDB** in production | Same code, right database for each place |
| Messaging | **paho-mqtt** v2, **HiveMQ** broker | Industry-standard IoT path |
| Packaging | **Docker Compose**: db, hivemq, app, caddy, edge | One command brings the whole system up |
| Edge | `edge/device.py` agent publishing over MQTT or REST | Shows how a real machine plugs in |

---

## Architecture

```mermaid
flowchart TB
    subgraph VM[Oracle Cloud VM · Docker Compose]
        Caddy[Caddy<br/>HTTPS :443] --> App[FastAPI app<br/>twin engine · models · alerts]
        Edge[Edge device agent] -- MQTT --> HiveMQ[HiveMQ broker :1883]
        HiveMQ -- MQTT --> App
        App --> DB[(TimescaleDB)]
    end
    Browser[Judge's browser] -- HTTPS + WebSocket --> Caddy
    DuckDNS[DuckDNS<br/>name → IP] -. DNS .-> Browser
    App --> Gemini[Google Gemini]
    App --> Alerts[Slack · Telegram · Gmail · monday.com · Google Sheets · webhooks]
    Slack2[Slack button press] -- signed POST --> Caddy
```

```
app/
  scenarios.py     ground-truth SCMs (used by the simulator and the scorer, never by the learner)
  simulator.py     telemetry, faults, operator drift
  engine.py        discovery → SCM fit → Monte Carlo do() → bootstrap confidence
  zoo.py           GBM, Isolation Forest, neural SCM → ONNX Runtime
  twin.py          live twin: window, relearning, what-if, recommender, optimiser, closed loop, incidents, Shapley
  insights.py      fact sheet → tickers, Gemini/template insight, grounded chat
  integrations.py  email, Slack, Telegram, Discord, monday.com, Sheets, webhooks
  subscribers.py   personal alert subscriptions: validation, threshold crossings, cooldowns, delivery log
  ingest.py        MQTT subscriber
  db.py            SQLAlchemy Core: SQLite or TimescaleDB hypertable
  config.py        settings from .env
  main.py          FastAPI: sessions, REST, WebSocket loop, alerts, metrics
edge/device.py     reference edge agent (MQTT or REST)
static/            index.html + app.js + v2.js + tour.js + alerts.js (UI), ar.html (three.js/WebXR), connect.html (developer guide)
deploy/            Caddyfile, setup_vm.sh, update.sh, Grafana dashboard, Apps Script ledger
tests/             engine, models, closed loop, insights, API security and sessions
```

**API at a glance:** `GET /api/state` · `POST /api/whatif` · `GET /api/recommend` · `POST /api/apply` · `GET /api/rootcause` · `GET /api/insight` · `POST /api/chat` · `GET /api/models` · `GET /api/incidents` · `POST /api/incident/close` · `POST /api/fastforward` · `GET /api/graph/history` · `POST /api/ingest/{name}` · `POST /api/upload` · `GET|POST|DELETE /api/alerts/me` · `POST /api/alerts/test` · `WS /ws` · `GET /metrics`

---

## Security, reliability and honesty

- **Secrets never in git.** All keys live in `.env` and `secrets/` (gitignored), copied to the server over SSH. Bot tokens are kept out of logs.
- **Signed inputs.** Slack button presses are verified with HMAC-SHA256 and a replay window; *Apply* buttons carry random, single-purpose tokens that expire after an hour; ingest needs an API key; `/metrics` needs a bearer token.
- **Personal alerts can't be turned into a spam cannon.** Strict e-mail and webhook validation (Slack and Discord hosts only, so no server-side requests to internal addresses), hysteresis plus a 90 s cooldown per subscriber, test sends limited to 8 an hour, a daily e-mail cap, and an unsubscribe link with a secret key in every e-mail. The browser never sees the session id or the unsubscribe key.
- **Isolation and limits.** Every visitor gets their own twin session (`X-Session`), so judges cannot disturb each other; a token-bucket rate limiter protects the API.
- **Locked-down server.** Only ports 22 (SSH key only), 80 and 443 are open; the database, broker and app are reachable only inside Docker's private network.
- **Graceful degradation.** No Gemini key → deterministic writer. Model busy → lighter model. No database → in-memory. A failing alert channel never blocks the others.
- **Honest numbers.** Discovery is scored against the simulator's hidden truth, every forecast is checked against what really happened (calibration MAE), and every applied fix is compared with a counterfactual replay.

---

## Run it yourself

```bash
python -m venv .venv
.venv/Scripts/activate            # Windows   (Linux/macOS: source .venv/bin/activate)
pip install -r requirements-dev.txt
cp .env.example .env              # optional: add integration keys
uvicorn app.main:app --reload     # open http://localhost:8000
pytest -q                         # 13 tests: engine, models, closed loop, insights, API, alerts
```

Stream a simulated machine into it: `python -m edge.device --rest http://localhost:8000` (or over MQTT with `MQTT_HOST` set).

---

## Deploy it

On an Ubuntu VM with ports 80/443 open in the cloud security list (source port *All*):

```bash
export DUCKDNS_SUBDOMAIN=yourname DUCKDNS_TOKEN=... REPO=https://github.com/Anubhav104401/CausalTwin.git
git clone "$REPO" ~/causaltwin && scp .env secrets/* to the VM   # private files never go through git
bash ~/causaltwin/deploy/setup_vm.sh
```

`setup_vm.sh` installs Docker, opens the VM firewall above Oracle's default reject rule, points DuckDNS at the VM (and refreshes it every 5 minutes), generates database/API/metrics secrets, and starts TimescaleDB, HiveMQ, the app, Caddy (automatic HTTPS) and the edge agent. Updates: `bash ~/causaltwin/deploy/update.sh`.

---

## Limitations and what comes next

- Discovery assumes effects appear with a lag of one or two steps; hidden confounders acting at the same lag can still create spurious edges.
- Interventions are modelled as shifts on the learned equations, so they are only as good as the discovered graph; the neural SCM inherits discovery errors.
- Actuation (*Apply*) is enabled only for simulated sources; a real plant would route it through its control system with operator approval.
- Next: contemporaneous (lag-0) discovery, latent-confounder detection (FCI-style), cost models learned from maintenance logs, and multi-machine fleets sharing a graph prior.

---

*Built for the SpectoV hackathon, December 2026.*
