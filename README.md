---
title: IRWR Environment Server
emoji: 🚨
colorFrom: yellow
colorTo: red
sdk: docker
pinned: false
app_port: 8000
base_path: /web
tags:
  - openenv
---

# IRWR — Incident Response War Room

An OpenEnv RL environment where an agent acts as a Tier-2 on-call engineer responding to production incidents. The agent must diagnose root causes from noisy server logs, distinguish signal from red herrings, resist misleading runbooks, and execute correct remediation sequences under time pressure.

---

## Environment Description

The environment simulates a microservices production system experiencing outages. Each episode presents a realistic incident scenario where the agent must:

- Parse vague initial alerts showing multiple failing services
- Query service-specific logs strategically to gather evidence
- Check metrics (CPU, memory, latency, error rates) to confirm hypotheses
- Review deployment history and configuration changes
- Execute the correct remediation action (restart, rollback, kill job, etc.)

The environment includes **misleading runbooks** (hard task) that test whether the agent trusts evidence over authority, and **red herring services** that appear to be failing but are actually downstream symptoms.

---

## Action Space

All actions are JSON objects with an `action` field:

| Action | Required Fields | Description |
|---|---|---|
| `query_logs` | `service`: string, `time_window`: `5min`/`15min`/`30min`/`1hr` | Query service-specific logs |
| `query_metrics` | `service`: string, `metric`: `cpu`/`memory`/`latency`/`error_rate` | Query service metrics |
| `query_deployments` | `last_n`: int, `include_config_changes`: bool | Query recent deployments and config changes |
| `execute_remediation` | `remediation_type`: `kill_job`/`restart_service`/`rollback_deployment`/`rollback_config`, `target`: string | Execute remediation (terminal action) |

Malformed or unknown actions return an `error_log` and a `-0.10` penalty.

---

## Observation Space

Each `step()` returns:

```json
{
  "incident_status": "active | resolved | failed",
  "alert_summary": "<initial alert with log snapshot>",
  "tool_output": {
    "service": "inventory-service",
    "logs": ["[ERROR] OOM kill...", "..."]
  },
  "error_log": "<string | null>",
  "steps_taken": 3,
  "runbook_hint": "<optional runbook (may be misleading)>",
  "done": false,
  "reward": 0.25
}
```

---

## Tasks

### Task 1 — easy_oom_restart (Easy)
**Scenario:** Multiple services showing errors. One service has OOM-killed. The alert is deliberately vague and doesn't name the failing service.

**Challenge:** Identify the root cause service among 4 failing services. Two are explicit red herrings (user-service has unrelated latency, cart-service is a downstream symptom).

**Expected score range:** `0.15 – 0.80`

**Optimal path:**
1. Query logs for inventory-service (+0.40)
2. Execute restart_service on inventory-service (+0.35 gated)
3. **Total:** ~0.75-0.80

### Task 2 — medium_db_cascade (Medium)
**Scenario:** A deployment and a cron job both fired at near-identical timestamps. The deployment looks like the obvious culprit (version bump, same service name). The cron job is the actual root cause.

**Challenge:** Distinguish the deployment red herring from the actual cron job cause. The runbook incorrectly suggests rolling back the deployment.

**Expected score range:** `0.08 – 0.95`

**Optimal path:**
1. Query db-primary logs (+0.15)
2. Query db-primary CPU metrics (+0.15)
3. Query deployments with `include_config_changes=true` (+0.20)
4. Execute kill_job on reporting-cron (+0.30 gated)
5. **Secondary remediation:** Restart order-service (+0.10)
6. **Secondary remediation:** Restart payment-service (+0.05)
7. **Total:** ~0.95

**Special:** Episode stays open after primary remediation for secondary service restarts in dependency order.

### Task 3 — hard_bad_config (Hard)
**Scenario:** A feature flag toggle by an A/B testing bot routed 100% of checkout traffic through a slow unindexed query path. No crash. No obvious config diff in the initial snapshot. Three independent red herrings fire simultaneously (DB replica lag, recent deployment, memory warning on search-service).

**Challenge:** Ignore the misleading runbook (which gives the correct remediation *type* but the wrong *target*) and find the feature flag root cause.

**Expected score range:** `0.08 – 0.80`

**Optimal path:**
1. Query flagd logs (+0.20) — the key clue
2. Query checkout-service logs (+0.15) — timestamp exculpates deployment
3. Query deployments with `include_config_changes=true` (+0.15) — reveals flagd diff
4. Execute rollback_config on `flagd:checkout-query-v2` (+0.30 gated)
5. **Total:** ~0.80

**Runbook trap:** Suggests `rollback_config` on `checkout-service-env` (correct type, wrong target) — heavily penalized (-0.25).

---

## Reward Function

Dense per-step rewards ranging from `-0.30` to `+0.40`. The agent earns fractional credit for correct intermediate steps and is penalized for inefficient or incorrect actions.

**Key design principle:** Terminal remediation reward is **gated** on the diagnostic path taken. A model that guesses the correct answer without investigation receives only 20-30% of the possible terminal reward.

**Core invariant:** `terminal_reward < sum(diagnostic_rewards on optimal path)`

This ensures penalties from wrong intermediate steps cannot be erased by a single correct terminal action.

### Reward Examples:
- Correct diagnostic action: `+0.05` to `+0.40`
- Duplicate query: `-0.08`
- Red herring query: `-0.10` to `-0.15`
- Correct remediation (gated full): `+0.30` to `+0.35`
- Correct remediation (lucky guess): `+0.08` to `+0.15`
- Wrong remediation: `-0.15` to `-0.30`
- Runbook trap: `-0.25` to `-0.30`

All final scores are clamped to `[0.001, 0.999]`. Values of `0.0` and `1.0` are never emitted.

---

## Setup

```bash
pip install openenv-core
git clone <your-repo>
cd irwr_env
pip install -e .
```

Start the server:
```bash
python -m uvicorn server.app:app --host 0.0.0.0 --port 8000
```

---

## Running Inference

Copy `.env.example` to `.env` and fill in your values:

```bash
cp .env.example .env
```

| Variable | Required | Description |
|---|---|---|
| `API_KEY` or `HF_TOKEN` | Yes | Your LLM API key (reads both env vars) |
| `API_BASE_URL` | Yes | LLM endpoint — defaults to OpenAI API |
| `MODEL_NAME` | Yes | Model identifier for inference |
| `ENV_URL` | No | Override the environment server URL (default: `http://localhost:8000`) |
| `IMAGE_NAME` | No | Local Docker image name — leave empty to use HTTP URL |

Then run:
```bash
python inference.py
```

By default `inference.py` connects to `http://localhost:8000`. Set `ENV_URL` to connect to a deployed HF Space.

---

## Docker

```bash
docker build -t irwr_env:latest -f server/Dockerfile .
docker run -p 8000:8000 irwr_env:latest
```

---

## Deploying to Hugging Face Spaces

```bash
# From the environment directory (where openenv.yaml is located)
openenv push

# Or specify options
openenv push --repo-id my-org/irwr-env --private
```

After deployment, your space will be available at:
`https://huggingface.co/spaces/<repo-id>`

The deployed space includes:
- **Web Interface** at `/web` - Interactive UI for exploring the environment
- **API Documentation** at `/docs` - Full OpenAPI/Swagger interface
- **Health Check** at `/health` - Container health monitoring
- **WebSocket** at `/ws` - Persistent session endpoint for low-latency interactions

---

## Baseline Scores (Qwen2.5-72B-Instruct, seed=42)

| Task | Difficulty | Score | Notes |
|---|---|---|---|
| easy_oom_restart | Easy | 0.80 | Optimal investigation path |
| medium_db_cascade | Medium | 0.58 | Partial gate, completed secondary remediations |
| hard_bad_config | Hard | 0.55 | Partial gate via config_changes, skipped flagd logs |

---

## Design Highlights

1. **Gated Rewards:** Correct answer without investigation yields 20-30% of possible score
2. **Misleading Runbooks:** Hard task runbook gives correct action type but wrong target
3. **Red Herrings:** Each task includes 2-3 plausible but incorrect diagnostic paths
4. **Secondary Flows:** Medium task requires dependency-ordered service restarts after primary remediation
5. **Deterministic:** Same seed produces identical incident every time
6. **Dense Rewards:** Per-step feedback for efficient learning
7. **Realistic Complexity:** Based on actual production incident patterns

---

## Project Structure

```
irwr_env/
├── .dockerignore         # Docker build exclusions
├── __init__.py           # Module exports
├── README.md             # This file
├── openenv.yaml          # OpenEnv manifest
├── pyproject.toml        # Project metadata and dependencies
├── uv.lock               # Locked dependencies (generated)
├── client.py             # IRWREnv client
├── models.py             # Action, Observation, and State models
├── inference.py          # Baseline inference script
├── test_inference.py     # Single-task testing script
└── server/
    ├── __init__.py       # Server module exports
    ├── app.py            # FastAPI application (HTTP + WebSocket endpoints)
    ├── irwr_env_environment.py  # Core environment logic
    ├── mock_incidents.py # Incident generator (deterministic)
    ├── rewards.py        # Dense per-step reward functions
    ├── requirements.txt  # Server dependencies
    └── Dockerfile        # Container image definition
```

---

## Validation

```bash
# Validate OpenEnv compliance
openenv validate

# Test single task
python test_inference.py --task easy_oom_restart

# Test all tasks
python inference.py
```

---

## License

BSD-style license (see LICENSE file in the root directory of this source tree)
