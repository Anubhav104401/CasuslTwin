# CausalTwin: submission for SNH-AI-01

**One line:** a causal digital twin that keeps relearning *why* a system fails, proves which signals are causes and which are only symptoms, finds the smallest change that prevents the failure, applies it, and then checks whether it really worked.

**Live demo:** [causaltwin.duckdns.org/?demo](https://causaltwin.duckdns.org/?demo) (the guided demo starts by itself)
**Code:** [github.com/Anubhav104401/CausalTwin](https://github.com/Anubhav104401/CausalTwin)

## The problem with today's predictive maintenance
A typical model says *"82% chance of failure"*. It cannot say what to change, and when it does rank features, it often ranks **symptoms** (a louder spindle, a hotter motor). Acting on a symptom wastes money and leaves the fault in place.

## What CausalTwin does
| Brief requirement | How it is met |
|---|---|
| Ingest heterogeneous streams | Continuous sensors, setpoints and discrete event logs from a simulator, CSV upload, REST (API key) or MQTT (HiveMQ). |
| Dynamic causal graph | Conditional Granger discovery with bootstrap stability, relearned every 30 steps on a sliding window. New and dropped links are logged, and a time-travel slider replays every graph version. |
| Correlation vs causation | Every variable correlated with failure but with no causal path is flagged as spurious, then proved with a what-if: forcing it down changes nothing, while a correlation-only model predicts a big drop. |
| Simulate interventions | do()-style shift interventions on the learned structural causal model, 2,400 Monte Carlo rollouts per query with common random numbers, 80% intervals. Linear or neural (graph-masked MLP) equations. |
| Recommend the smallest fix | Bisection per lever for the minimum change that meets the target, plus a two-lever optimiser that must beat the best single lever on cost. Levers with no causal path are reported as negligible. |
| Explain | Exact Shapley root cause of the current hazard, causal path for every recommendation, and a Gemini summary grounded only in computed facts (deterministic fallback without a key). |

## Beyond the brief
- **Closed loop:** one click applies a fix to the running system; 15 steps later the twin compares predicted risk, realised risk and a counterfactual replay *without* the fix.
- **Incidents and alerts:** hysteresis-based incidents with Slack, Telegram, email, monday.com, Google Sheets and webhook notifications, each with an *Apply fix* action; a one-click **Fix it** clears the fault, applies the smallest fix, verifies it and resolves the incident.
- **Get alerts yourself:** a glowing *Get alerts on your phone* button lets any visitor route warnings to their own e-mail, Telegram (one-tap link), Slack or Discord, set their own risk threshold, and press *Simulate a failure* to watch the warning arrive.
- **Model zoo on ONNX Runtime:** gradient boosting (higher AUC, 0.88) next to the causal model (0.79) to show that accuracy is not advice; Isolation Forest early warning; neural SCM.
- **Honesty metrics:** discovery precision 1.00 and recall 0.88 against the simulator's hidden ground truth, plus a calibration chart of past forecasts against outcomes.
- **3D / WebXR twin** of the live graph, viewable in AR on a phone.
- **Production shape:** FastAPI, per-visitor isolated twins, rate limiting, Prometheus metrics with a Grafana dashboard, TimescaleDB, Docker Compose with automatic HTTPS, CI with tests on every push.

## How to judge it in three minutes
Press **▶ Guided demo**. Thirteen narrated steps run every action themselves: the graph, the correlation trap, the what-if proof, the smallest fix, applying it, injecting a lubrication fault (a new causal link appears), the incident, AI insights, models, 3D, and integrations.

## Limitations (stated honestly)
- Discovery assumes no hidden confounders and effects that appear within the tested lags.
- Interventions are modelled as shifts on the learned equations; they are as good as the graph.
- The demo data is simulated so that the true graph is known and the twin can be scored against it.
