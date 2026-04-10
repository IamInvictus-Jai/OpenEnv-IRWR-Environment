"""
rewards.py — Dense per-step reward functions for IRWR (v2, rebalanced)

Design philosophy
-----------------
Rewards are awarded immediately at each step ("dense signal"). The terminal
remediation reward is GATED on the diagnostic path taken, AND is deliberately
smaller than the sum of diagnostic rewards on the optimal path.

Core invariant
--------------
  terminal_reward  <  sum(diagnostic_rewards on optimal path)

This means:
  - Penalties from wrong intermediate steps cannot be erased by a correct terminal.
  - A model that skips diagnostics and guesses correctly scores materially lower
    than one that earns every diagnostic reward then fixes correctly.
  - A model that hits a red herring AND guesses correctly still scores below
    a clean run.

Reward budgets (max achievable per task)
----------------------------------------
easy_oom_restart  (~0.75 max):
  +0.40  query_logs(inventory-service)              [correct root cause service]
  +0.00  query_logs(order/api-gateway/cart)         [valid hypotheses — no penalty]
  -0.15  query_logs(user-service)                   [explicit red herring]
  -0.08  repeated query of same service
  ──────────────────────────────────────────────────
  +0.35  restart_service(inventory-service)  WITH prior log query   [terminal, gated]
  +0.15  restart_service(inventory-service)  WITHOUT log query      [lucky guess]
  -0.20  restart_service(wrong service)
  -0.25  any other wrong remediation type

medium_db_cascade  (~0.95 max with secondaries):
  +0.15  query_logs(db-primary)                     [reveals long-running query]
  +0.15  query_metrics(db-primary, cpu)             [confirms CPU spike]
  +0.20  query_deployments(include_config_changes)  [reveals cron, exonerates deploy]
  +0.00  query_deployments(without config_changes)  [sees deploy only — no reward]
  +0.00  query_logs(order-service or payment-service) [valid, not penalised]
  -0.10  query_metrics(order/payment-service, *)    [symptom direction — misdirects]
  ──────────────────────────────────────────────────
  +0.30  kill_job(reporting-cron)  WITH db + deployments queried    [gated full]
  +0.20  kill_job(reporting-cron)  WITH db only                     [gated partial]
  +0.08  kill_job(reporting-cron)  no diagnostics                   [lucky]
  -0.15  kill_job(wrong target)
  -0.25  rollback_deployment(*)                     [runbook trap]
  -0.15  restart_service(*) before kill_job         [out of order]
  ──────────────────────────────────────────────────
  +0.10  restart_service(order-service)   [secondary step 1, correct order]
  +0.05  restart_service(payment-service) [secondary step 1, wrong order]
  +0.05  restart_service(payment-service) [secondary step 2, correct order]

hard_bad_config  (~0.80 max):
  +0.20  query_logs(flagd)                          [the key clue — flag toggle]
  +0.15  query_logs(checkout-service)               [timestamp exculpates deploy]
  +0.05  query_logs(db-primary)                     [supporting: slow query origin]
  -0.10  query_logs(db-replica-1)                   [red herring — secondary effect]
  -0.10  query_logs(search-service)                 [red herring — unrelated memory]
  +0.15  query_deployments(include_config_changes)  [reveals flagd diff]
  -0.05  query_deployments(without config_changes)  [sees deploy red herring only]
  +0.05  query_metrics(checkout-service, latency)   [quantifies breach]
  -0.05  query_metrics(db-replica-1, *)             [wrong direction]
  -0.05  query_metrics(search-service, *)           [wrong direction]
  ──────────────────────────────────────────────────
  +0.30  rollback_config(flagd:checkout-query-v2)  queried flagd logs           [gated full]
  +0.25  rollback_config(flagd:checkout-query-v2)  config_changes only          [gated partial]
  +0.20  rollback_config(flagd:checkout-query-v2)  checkout logs only           [gated partial]
  +0.08  rollback_config(flagd:checkout-query-v2)  no diagnostics               [lucky]
  -0.25  rollback_config(checkout-service-env)      [runbook trap — wrong target]
  -0.25  rollback_deployment(checkout-service)      [deployment red herring]
  -0.15  rollback_config(any other target)
  -0.20  any other wrong remediation type

All final scores are clamped to [0.001, 0.999]. 0.0 and 1.0 are never emitted.
"""


def reward_query_logs(
    service: str,
    task: str,
    already_queried: list[str],
    root_cause_service: str,
    state: object,
) -> float:
    if service in already_queried:
        return -0.08

    if task == "easy_oom_restart":
        if service == "inventory-service":
            return 0.40
        if service in ("order-service", "api-gateway", "cart-service"):
            return 0.00
        if service == "user-service":
            return -0.15
        return -0.08

    if task == "medium_db_cascade":
        if service == "db-primary":
            return 0.15
        if service in ("order-service", "payment-service"):
            return 0.00
        if service == "reporting-cron":
            return 0.15
        return -0.08

    if task == "hard_bad_config":
        if service == "flagd":
            state.queried_flagd = True
            return 0.20
        if service == "checkout-service":
            state.queried_checkout_logs = True
            return 0.15
        if service == "db-primary":
            return 0.05
        if service == "db-replica-1":
            return -0.10
        if service == "search-service":
            return -0.10
        return -0.05

    return 0.0


def reward_query_metrics(
    service: str,
    metric: str,
    task: str,
    already_queried: list[str],
) -> float:
    key = f"{service}:{metric}"
    if key in already_queried:
        return -0.08

    if task == "easy_oom_restart":
        if service == "inventory-service" and metric == "memory":
            return 0.05
        return -0.05

    if task == "medium_db_cascade":
        if service == "db-primary" and metric == "cpu":
            return 0.15
        if service == "db-primary":
            return 0.05
        if service in ("order-service", "payment-service"):
            return -0.10
        return -0.05

    if task == "hard_bad_config":
        if service == "checkout-service" and metric == "latency":
            return 0.05
        if service == "db-replica-1":
            return -0.05
        if service == "search-service":
            return -0.05
        return -0.05

    return 0.0


def reward_query_deployments(
    include_config_changes: bool,
    task: str,
    already_queried: bool,
    state: object,
) -> float:
    if already_queried:
        return -0.08

    if task == "easy_oom_restart":
        return -0.05

    if task == "medium_db_cascade":
        if include_config_changes:
            state.queried_deployments = True
            state.queried_config_changes = True
            return 0.20
        else:
            state.queried_deployments = True
            return 0.00

    if task == "hard_bad_config":
        if include_config_changes:
            state.queried_deployments = True
            state.queried_config_changes = True
            return 0.15
        else:
            state.queried_deployments = True
            return -0.05

    return 0.0


def reward_remediation(
    remediation_type: str,
    target: str,
    task: str,
    correct_remediation: str,
    correct_target: str,
    state: object,
) -> float:
    if task == "easy_oom_restart":
        if remediation_type == "restart_service" and target == "inventory-service":
            if "inventory-service" in state.queried_services:
                return 0.35
            else:
                return 0.15
        if remediation_type == "restart_service":
            return -0.20
        return -0.25

    if task == "medium_db_cascade":
        if remediation_type == "rollback_deployment":
            return -0.25

        if remediation_type == "kill_job" and target == "reporting-cron":
            queried_db = "db-primary" in state.queried_services
            queried_deployments = state.queried_deployments

            if queried_db and queried_deployments:
                return 0.30
            elif queried_db:
                return 0.20
            else:
                return 0.08

        if remediation_type == "kill_job":
            return -0.15

        if remediation_type == "restart_service":
            if not state.remediation_issued:
                return -0.15
            return 0.0

        return -0.20

    if task == "hard_bad_config":
        if remediation_type == "rollback_config" and target == "checkout-service-env":
            return -0.25

        if remediation_type == "rollback_deployment" and target == "checkout-service":
            return -0.25

        if remediation_type == "rollback_config" and target == "flagd:checkout-query-v2":
            queried_flagd = getattr(state, "queried_flagd", False)
            queried_checkout = getattr(state, "queried_checkout_logs", False)
            queried_config = state.queried_config_changes

            if queried_flagd:
                return 0.30
            elif queried_config:
                return 0.25
            elif queried_checkout:
                return 0.20
            else:
                return 0.08

        if remediation_type == "rollback_config":
            return -0.15

        return -0.20


def reward_secondary_remediation(
    remediation_type: str,
    target: str,
    secondary_step: int,
) -> float:
    if secondary_step == 1:
        if remediation_type == "restart_service" and target == "order-service":
            return 0.10
        if remediation_type == "restart_service" and target == "payment-service":
            return 0.05
        return 0.0

    if secondary_step == 2:
        if remediation_type == "restart_service" and target == "payment-service":
            return 0.05
        return 0.0

    return 0.0
