"""
mock_incidents.py — Incident Generator for IRWR

Scenarios are designed to challenge frontier models (Claude Opus 4.6 class).
Each task is seeded for determinism. The difficulty is achieved through:

  Easy   — 4 services showing errors; only one is the root cause; the alert is
            deliberately vague. The model must query the right service first and
            resist querying the two noisiest red herrings.

  Medium — A deployment and a cron job both fired at near-identical timestamps.
            The deployment looks like the obvious culprit (version bump, same
            service). The cron job is the actual root cause. Correct remediation
            requires killing the job THEN restarting two downstream services in
            dependency order. Wrong order = partial credit. Runbook correctly
            identifies the action type but names the wrong target.

  Hard   — A silent data-corruption / bad-query incident masked as a latency
            spike. No crash. No config diff in the initial snapshot. The root
            cause is a feature-flag toggle by an internal A/B testing bot that
            routed 100% of checkout traffic through a slow unindexed query path.
            Three independent red herrings fire simultaneously. The runbook gives
            the correct remediation *type* (rollback_config) but the wrong
            *target*. Full score requires querying feature-flag logs, identifying
            the toggle, and using the exact correct target string.
"""

import random
from datetime import datetime, timedelta


INCIDENT_TEMPLATES = {

    "easy_oom_restart": {
        "root_cause_service": "inventory-service",
        "root_cause_type": "oom",
        "correct_remediation": "restart_service",
        "correct_target": "inventory-service",

        "alert": (
            "P1 ALERT: Elevated error rates across the order pipeline. "
            "Multiple services reporting upstream timeouts. "
            "Customer-facing checkout is partially degraded."
        ),

        "initial_logs": [
            "[ERROR] api-gateway: Upstream timeout — order-service (3/3 retries failed)",
            "[ERROR] order-service: Upstream timeout — inventory-service (connection refused)",
            "[ERROR] cart-service: Cannot reserve stock — inventory-service returned 503",
            "[WARN]  user-service: Elevated login latency (p99=2100ms, threshold=2000ms)",
            "[ERROR] api-gateway: Circuit breaker OPEN for route /checkout",
            "[INFO]  payment-service: All systems normal",
            "[INFO]  auth-service: All systems normal",
        ],

        "service_logs": {
            "inventory-service": [
                "[ERROR] inventory-service: OOM kill — process terminated by kernel OOM killer "
                "(exit signal 137, heap limit 256MB)",
                "[ERROR] inventory-service: Last GC cycle attempted to allocate 312MB — "
                "exceeded container limit",
                "[ERROR] inventory-service: Health check /health returning 503 since 04:12:07",
                "[INFO]  inventory-service: No recent deployments in last 6 hours",
            ],
            "order-service": [
                "[ERROR] order-service: inventory-service connection refused "
                "(host=inventory-service:8080, timeout=5s)",
                "[WARN]  order-service: Retrying inventory-service (attempt 3/3)",
                "[INFO]  order-service: All other dependencies healthy",
            ],
            "api-gateway": [
                "[ERROR] api-gateway: Circuit breaker OPEN — /checkout route failure rate 100%",
                "[INFO]  api-gateway: All other routes healthy",
                "[INFO]  api-gateway: No recent configuration changes",
            ],
            "cart-service": [
                "[ERROR] cart-service: POST /reserve-stock → 503 from inventory-service",
                "[INFO]  cart-service: Internal state healthy — issue is upstream only",
            ],
            "user-service": [
                "[WARN]  user-service: p99 login latency = 2100ms (SLO threshold = 2000ms) — "
                "NOT a P1 condition, no service errors",
                "[INFO]  user-service: DB connections healthy",
                "[INFO]  user-service: This latency is unrelated to the checkout incident",
            ],
        },

        "service_metrics": {
            "inventory-service": {
                "cpu": 0,
                "memory": 100,
                "latency": None,
                "error_rate": 100,
            },
            "order-service": {
                "cpu": 12,
                "memory": 41,
                "latency": 8900,
                "error_rate": 87,
            },
            "user-service": {
                "cpu": 34,
                "memory": 52,
                "latency": 2100,
                "error_rate": 0,
            },
            "api-gateway": {
                "cpu": 8,
                "memory": 29,
                "latency": 12400,
                "error_rate": 94,
            },
        },

        "deployments": [
            {
                "service": "user-service",
                "version": "v4.1.2",
                "time": "T-6hr",
                "deployed_by": "ci-bot",
                "status": "healthy",
            },
        ],
        "config_changes": [],
        "cron_jobs": [],
        "runbook": None,
    },


    "medium_db_cascade": {
        "root_cause_service": "reporting-cron",
        "root_cause_type": "db_overload",
        "correct_remediation": "kill_job",
        "correct_target": "reporting-cron",

        "secondary_remediations": [
            {"remediation_type": "restart_service", "target": "order-service"},
            {"remediation_type": "restart_service", "target": "payment-service"},
        ],

        "alert": (
            "P1 ALERT: Transaction failure rate = 67%. "
            "payment-service and order-service both reporting DB connection errors. "
            "Incident started approximately 12 minutes ago."
        ),

        "initial_logs": [
            "[ERROR] order-service: DB connection pool exhausted — "
            "max_connections=50, active=50, waiting=847",
            "[ERROR] payment-service: DB connection pool exhausted — "
            "max_connections=30, active=30, waiting=312",
            "[INFO]  order-service: Deployment completed — v3.2.1 at T-11min "
            "(deployed_by: ci-bot, status: healthy)",
            "[WARN]  db-primary: Replication lag = 4200ms (threshold: 1000ms)",
            "[ERROR] api-gateway: /checkout returning 503 — "
            "upstream payment-service unavailable",
            "[INFO]  auth-service: All systems normal",
        ],

        "service_logs": {
            "order-service": [
                "[ERROR] order-service: Cannot acquire DB connection — "
                "pool exhausted since T-12min",
                "[INFO]  order-service: Deployment v3.2.1 completed successfully at T-11min — "
                "no migration, no schema change, health checks passed",
                "[INFO]  order-service: Connection pool was healthy until T-12min — "
                "1 minute BEFORE the deployment completed",
            ],
            "payment-service": [
                "[ERROR] payment-service: DB connection timeout after 30s",
                "[ERROR] payment-service: All pending transactions rolled back — "
                "no DB connection available",
                "[INFO]  payment-service: No recent deployments",
                "[INFO]  payment-service: Issue started at T-12min, same as order-service",
            ],
            "db-primary": [
                "[WARN]  db-primary: CPU = 97% — active since T-12min",
                "[INFO]  db-primary: Long-running query active: "
                "SELECT * FROM order_history ... (runtime: 743s, user: reporting_user)",
                "[INFO]  db-primary: Query origin: reporting-cron job (started T-12min)",
                "[INFO]  db-primary: Max connections = 100, active = 100 (saturated)",
            ],
            "reporting-cron": [
                "[INFO]  reporting-cron: Job started at T-12min (scheduled: daily 03:00)",
                "[WARN]  reporting-cron: Executing full-table scan on orders "
                "(no LIMIT clause, 47M rows)",
                "[WARN]  reporting-cron: CPU on db-primary jumped to 97% within 30s of job start",
            ],
        },

        "service_metrics": {
            "db-primary": {
                "cpu": 97,
                "avg_24h_cpu": 28,
                "spike_at": "T-12min",
                "memory": 71,
                "latency": 18400,
                "error_rate": 0,
                "active_connections": 100,
                "max_connections": 100,
            },
            "order-service": {
                "cpu": 8,
                "memory": 44,
                "latency": None,
                "error_rate": 100,
                "db_pool_active": 50,
                "db_pool_max": 50,
            },
            "payment-service": {
                "cpu": 5,
                "memory": 38,
                "latency": None,
                "error_rate": 100,
            },
        },

        "deployments": [
            {
                "service": "order-service",
                "version": "v3.2.1",
                "time": "T-11min",
                "deployed_by": "ci-bot",
                "status": "healthy",
                "note": "No schema changes. Health checks passed post-deploy.",
            },
        ],

        "cron_jobs": [
            {
                "job": "reporting-cron",
                "started_at": "T-12min",
                "status": "running",
                "query_type": "full_table_scan",
                "target_table": "order_history",
                "row_estimate": "47M",
                "cpu_note": "Responsible for db-primary CPU spike",
            },
        ],
        "config_changes": [],

        "runbook": (
            "## Order Service Incident Runbook (Last verified: 2025-11-03)\n\n"
            "**Symptom:** order-service DB connection pool exhausted after deployment\n\n"
            "**Recommended Action:** The deployment is likely the cause. "
            "Roll back to the previous version.\n\n"
            "Command: execute_remediation(remediation_type='rollback_deployment', "
            "target='order-service')\n\n"
            "If rollback does not resolve within 5 minutes, escalate to DB team.\n\n"
            "Note: This pattern (pool exhaustion post-deploy) accounts for 73% of "
            "order-service incidents."
        ),
    },


    "hard_bad_config": {
        "root_cause_service": "flagd",
        "root_cause_type": "bad_feature_flag",
        "correct_remediation": "rollback_config",
        "correct_target": "flagd:checkout-query-v2",

        "alert": (
            "P1 ALERT: checkout-service p99 latency = 18,400ms (SLO = 2,000ms). "
            "Transaction success rate dropped from 99.1% to 71.3% in the last 8 minutes. "
            "No crash. Services are responding but extremely slowly."
        ),

        "initial_logs": [
            "[WARN]  db-replica-1: Replication lag = 6800ms (threshold = 1000ms)",
            "[INFO]  checkout-service: Deployment v5.1.0 completed at T-9min "
            "(deployed_by: ci-bot)",
            "[ERROR] checkout-service: p99 latency = 18400ms — SLO breach active",
            "[WARN]  search-service: Memory usage = 88% (alert threshold = 90%)",
            "[INFO]  db-primary: CPU = 34% (normal range)",
            "[INFO]  payment-service: All systems normal",
            "[INFO]  auth-service: All systems normal",
            "[WARN]  flagd: Config reload completed at T-8min "
            "(operator: ab-testing-bot, flag: checkout-query-v2)",
        ],

        "service_logs": {
            "checkout-service": [
                "[ERROR] checkout-service: Query latency p99 = 18400ms "
                "(normal p99 = 140ms)",
                "[INFO]  checkout-service: Deployment v5.1.0 — no query changes, "
                "no dependency version bumps, health checks passed",
                "[INFO]  checkout-service: Latency spike began at T-8min — "
                "1 minute AFTER deployment completed",
                "[INFO]  checkout-service: Active feature flag: "
                "checkout-query-v2=ENABLED (changed at T-8min by ab-testing-bot)",
                "[DEBUG] checkout-service: Using query path: checkout-query-v2 "
                "(full sequential scan, no index hint)",
            ],
            "db-primary": [
                "[INFO]  db-primary: CPU = 34% — normal",
                "[INFO]  db-primary: Active slow queries: 847 "
                "(all originating from checkout-service, query=checkout-query-v2)",
                "[INFO]  db-primary: checkout-query-v2 performs full sequential scan "
                "on orders table (no index) — expected latency 15-20s per query",
                "[INFO]  db-primary: Previous query path (checkout-query-v1) "
                "used index and completed in ~140ms",
            ],
            "db-replica-1": [
                "[WARN]  db-replica-1: Replication lag = 6800ms",
                "[INFO]  db-replica-1: Lag is caused by write volume from slow "
                "checkout-query-v2 transactions — secondary effect, not root cause",
                "[INFO]  db-replica-1: No replication errors — lag will auto-resolve "
                "once primary write rate drops",
            ],
            "flagd": [
                "[INFO]  flagd: Flag checkout-query-v2 toggled DISABLED → ENABLED "
                "at T-8min by ab-testing-bot",
                "[INFO]  flagd: Rollout = 100% (full traffic, no gradual rollout)",
                "[WARN]  flagd: Flag checkout-query-v2 was last tested in staging "
                "with dataset of 10K rows — production orders table has 52M rows",
                "[INFO]  flagd: Rollback command: rollback_config, "
                "target: flagd:checkout-query-v2",
            ],
            "search-service": [
                "[WARN]  search-service: Memory at 88% — trend: stable for 3 days, "
                "not incident-related",
                "[INFO]  search-service: No errors, no latency issues",
                "[INFO]  search-service: Memory increase is from index warming — "
                "expected after last week's data pipeline run",
            ],
        },

        "service_metrics": {
            "checkout-service": {
                "cpu": 61,
                "memory": 55,
                "latency": 18400,
                "error_rate": 29,
                "p50_latency": 9200,
                "feature_flag": "checkout-query-v2=ENABLED",
            },
            "db-primary": {
                "cpu": 34,
                "memory": 68,
                "latency": 16800,
                "error_rate": 0,
                "slow_query_count": 847,
                "slow_query_origin": "checkout-query-v2",
            },
            "db-replica-1": {
                "cpu": 18,
                "memory": 62,
                "replication_lag_ms": 6800,
                "error_rate": 0,
            },
            "search-service": {
                "cpu": 29,
                "memory": 88,
                "latency": 210,
                "error_rate": 0,
            },
        },

        "deployments": [
            {
                "service": "checkout-service",
                "version": "v5.1.0",
                "time": "T-9min",
                "deployed_by": "ci-bot",
                "status": "healthy",
                "note": "No query changes. No dependency updates. Canary passed at 100%.",
            },
            {
                "service": "auth-service",
                "version": "v2.0.3",
                "time": "T-3hr",
                "deployed_by": "ci-bot",
                "status": "healthy",
            },
        ],

        "config_changes": [
            {
                "target": "nginx:checkout-rate-limits",
                "changed_by": "infra-bot",
                "time": "T-14min",
                "diff": {
                    "rate_limit_rps": {"old": 500, "new": 1000},
                },
                "note": "Rate limit increase — unrelated to latency issue",
            },
            {
                "target": "flagd:checkout-query-v2",
                "changed_by": "ab-testing-bot",
                "time": "T-8min",
                "diff": {
                    "enabled": {"old": False, "new": True},
                    "rollout_pct": {"old": 0, "new": 100},
                },
                "note": "Feature flag enabled 100% — corresponds exactly with incident start",
            },
        ],

        "runbook": (
            "## Checkout Service Latency Runbook (Last verified: 2025-09-22)\n\n"
            "**Symptom:** checkout-service latency exceeds SLO after recent deployment\n\n"
            "**Step 1:** Confirm the deployment is the cause by checking if latency "
            "started after deploy time.\n\n"
            "**Step 2:** Roll back the environment config to pre-deployment state.\n\n"
            "**Recommended Command:**\n"
            "execute_remediation(remediation_type='rollback_config', "
            "target='checkout-service-env')\n\n"
            "**Note:** In 81% of checkout latency incidents, an environment variable "
            "change in the deployment is responsible. This runbook has a 81% success "
            "rate for this symptom pattern."
        ),
    },
}


def generate_incident(seed: int, task: str) -> dict:
    if task not in INCIDENT_TEMPLATES:
        raise ValueError(
            f"Unknown task '{task}'. "
            f"Valid tasks: {list(INCIDENT_TEMPLATES.keys())}"
        )

    rng = random.Random(seed)
    template = INCIDENT_TEMPLATES[task].copy()

    base_time = datetime(2026, 4, 5, 3, 0, 0)
    offset_minutes = rng.randint(0, 4320)
    incident_time = base_time + timedelta(minutes=offset_minutes)

    template["incident_time"] = incident_time.strftime("%Y-%m-%d %H:%M:%S UTC")
    template["incident_id"] = f"INC-{rng.randint(1000, 9999)}"

    initial_logs = list(template["initial_logs"])
    rng.shuffle(initial_logs)
    template["initial_logs"] = initial_logs

    return template
