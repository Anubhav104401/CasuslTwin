# CausalTwin: AI that discovers *why* a system is failing

> SpectoV hackathon · problem **SNH-AI-01**: a causal digital twin that keeps rebuilding a causal graph of a live system, separates correlation from causation, simulates what-if interventions, and recommends the **smallest** change that prevents the failure.

Most predictive-maintenance models say *"82% failure probability"*. CausalTwin says (illustrative output; live numbers vary with the stream):

> **Reduce Feed rate by 7%** → failure risk 78% → 41% (80% interval 35–47%), acting through *Feed rate → Vibration → Spindle failure*.
> Changing **Conveyor speed** produces **negligible improvement**: it has no causal path to failure.
> **Acoustic emission** correlates with failure (r = 0.49) but is a symptom: forcing it down changes nothing. A correlation-only model would have predicted a 60-point drop.

![pipeline](https://img.shields.io/badge/pipeline-ingest%E2%86%92discover%E2%86%92separate%E2%86%92simulate%E2%86%92recommend%E2%86%92explain-4fd1ff) ![python](https://img.shields.io/badge/python-3.12-blue) ![deps](https://img.shields.io/badge/ML%20deps-numpy%20%2B%20scipy%20only-a78bfa)

## What it does

| Brief requirement | How CausalTwin does it | Where in the UI |
|---|---|---|
| Ingest heterogeneous time-series + events | Continuous sensors, operator setpoints and 0/1 event logs in one stream (WebSocket); any CSV can be uploaded and replayed | Telemetry, Event stream, *Your CSV* |
| Discover causal relationships | **Conditional Granger / PCMCI-style tests** on a lagged design: an edge X→Y survives only if X's past still predicts Y after conditioning on the past of *every other* variable (F-test, logistic Wald test for the failure node) | Dynamic causal graph |
| Separate correlation from causation | Raw correlation with failure vs. risk reduction under an actual intervention; "correlated but no causal path" links are drawn as amber dashed lines | Correlation ≠ causation, graph overlay |
| Simulate what-if interventions | Fitted **structural causal model**; shift intervention `do(X := f(pa(X)) + δ)`; 300 Monte Carlo rollouts with common random numbers, plus 6 bootstrap models for bands | What-if simulator |
| Predict downstream effects | Full failure-probability trajectory over the horizon and the causal path(s) the change propagates through | What-if chart + explanations |
| Recommend the smallest intervention | Bisection per controllable lever for the minimum % change that reaches the target risk cut, ranked by an operating-cost index; flags negligible levers | Smallest fix |
| Confidence / explanation layer | Edge p-values, lag, standardised β, **bootstrap stability** (8 resamples), 80% intervals on every prediction, plain-English path explanations | Edge evidence, bands |
| Dynamic graph | Relearns every 30 steps on a sliding 2,000-step window; injected faults change the true system and the graph visibly adapts (new edges glow) | ⚡ Inject fault |
| Demonstration | Two simulated worlds with **hidden ground truth** (CNC spindle line, checkout microservice), so discovery is scored live: precision 1.00, recall ≈ 0.9 | Precision / recall chips, *Score vs ground truth* |

## Run locally

```bash
python -m venv .venv
.venv/Scripts/activate        # Windows  (Linux/macOS: source .venv/bin/activate)
pip install -r requirements-dev.txt
uvicorn app.main:app --reload
# open http://localhost:8000
pytest -q                     # engine + API tests
```

Or with Docker: `docker build -t causaltwin . && docker run -p 8000:8000 causaltwin`.

## Demo script (3 minutes)

1. **The problem.** Risk gauge shows a high failure probability. The graph shows *why*: which levers feed which internal states into the failure node.
2. **Correlation trap.** *Acoustic emission* is the variable most correlated with failure, yet it is marked **spurious**. In the what-if simulator turn on *Intervene on sensors*, push acoustic emission −30%: the causal twin predicts no change while a correlation-only model predicts a big drop.
3. **Smallest fix.** Press *Simulate ▸* on the best recommendation. The trajectory drops, with its band and the path it acts through. Conveyor speed is listed as negligible.
4. **Dynamic graph.** ⚡ *Inject fault → Lubrication loss*, then ⏩ *+2h* twice: a new edge *Spindle temp → Vibration* appears and glows, the event stream logs "New causal link", and recommendations re-rank.
5. **Trust.** Toggle *Score vs ground truth*: every discovered edge is checked against the hidden simulator equations. Switch to **Checkout Microservice** to show the same engine on cloud infrastructure, or upload your own CSV.

## Architecture

```
app/
  scenarios.py   ground-truth SCMs (never read by the learner, only by the scorer)
  simulator.py   generates telemetry, faults, operator actions
  engine.py      discovery → SCM fit → Monte Carlo do() → bootstrap confidence
  twin.py        live twin: sliding window, relearning, what-if, recommender, explanations
  main.py        FastAPI: REST + one WebSocket broadcast loop
static/          zero-build front end (vanilla JS + SVG), served by FastAPI
deploy/          Caddy (automatic HTTPS), Oracle Cloud VM setup, DuckDNS updater
```

Design choices: numpy + scipy only, so every number is inspectable and the model relearns in about a second on a small ARM VM; no LLM or paid API in the loop, so the demo cannot fail on a quota.

Limitations (stated honestly): discovery assumes effects appear with a lag of 1–2 steps and are close to linear; unobserved confounders that act at the same lag can still produce spurious edges; recommendations search single levers (pairs are a natural extension).

## Deploy (Oracle Cloud + DuckDNS + HTTPS)

On an Ubuntu VM with ports 80/443 open in the VCN security list:

```bash
export DUCKDNS_SUBDOMAIN=yourname DUCKDNS_TOKEN=... REPO=https://github.com/<you>/causaltwin.git
curl -fsSL https://raw.githubusercontent.com/<you>/causaltwin/main/deploy/setup_vm.sh | bash
```

Updates: `bash ~/causaltwin/deploy/update.sh`.
