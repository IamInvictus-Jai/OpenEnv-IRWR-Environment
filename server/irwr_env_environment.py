from openenv.core.env_server.interfaces import Environment
from models import IRWRAction, IRWRObservation, IRWRState
from server.mock_incidents import generate_incident
from server.rewards import (
    reward_query_logs,
    reward_query_metrics,
    reward_query_deployments,
    reward_remediation,
    reward_secondary_remediation,
)

MAX_STEPS = 10


class IRWREnvironment(Environment):
    SUPPORTS_CONCURRENT_SESSIONS = True

    def reset(self, seed: int = 42, task: str = "easy_oom_restart", **kwargs) -> IRWRObservation:
        self._seed = seed
        self._task = task
        self._step_count = 0
        self._incident = generate_incident(seed, task)

        self._primary_remediation_done = False
        self._secondary_step = 0

        self._state = IRWRState(
            task_name=task,
            incident_id=self._incident["incident_id"],
            root_cause_service=self._incident["root_cause_service"],
            root_cause_type=self._incident["root_cause_type"],
            correct_remediation=self._incident["correct_remediation"],
            correct_target=self._incident["correct_target"],
        )

        self._state.queried_flagd = False
        self._state.queried_checkout_logs = False

        initial_logs = "\n".join(self._incident["initial_logs"])
        runbook = self._incident.get("runbook")

        return IRWRObservation(
            incident_status="active",
            alert_summary=(
                f"[{self._incident['incident_id']}] {self._incident['incident_time']}\n"
                f"{self._incident['alert']}\n\n"
                f"Initial log snapshot:\n{initial_logs}"
            ),
            runbook_hint=runbook,
            steps_taken=0,
            done=False,
            reward=0.0,
        )

    def step(self, action: IRWRAction, **kwargs) -> IRWRObservation:
        self._step_count += 1

        if self._step_count > MAX_STEPS:
            penalty = 0.20 if self._state.cumulative_reward < 0.30 else 0.10
            final = max(0.001, min(0.999, self._state.cumulative_reward - penalty))
            return IRWRObservation(
                incident_status="failed",
                error_log="Step limit (10) exceeded. Incident unresolved.",
                steps_taken=self._step_count,
                done=True,
                reward=final,
            )

        handler = {
            "query_logs":          self._handle_query_logs,
            "query_metrics":       self._handle_query_metrics,
            "query_deployments":   self._handle_query_deployments,
            "execute_remediation": self._handle_remediation,
        }.get(action.action)

        if handler is None:
            return self._error(f"Unknown action '{action.action}'.")

        return handler(action)

    def _handle_query_logs(self, action: IRWRAction) -> IRWRObservation:
        service = action.service
        if not service:
            return self._error("query_logs requires a 'service' field.")

        step_reward = reward_query_logs(
            service=service,
            task=self._task,
            already_queried=self._state.queried_services,
            root_cause_service=self._state.root_cause_service,
            state=self._state,
        )
        self._accumulate(step_reward)

        if service not in self._state.queried_services:
            self._state.queried_services.append(service)

        service_logs = self._incident.get("service_logs", {})
        logs = service_logs.get(
            service,
            [f"[INFO] {service}: No significant events in the query window."],
        )

        return IRWRObservation(
            incident_status="active",
            tool_output={"service": service, "logs": logs},
            steps_taken=self._step_count,
            done=False,
            reward=step_reward,
        )

    def _handle_query_metrics(self, action: IRWRAction) -> IRWRObservation:
        service = action.service
        metric = action.metric
        if not service or not metric:
            return self._error("query_metrics requires 'service' and 'metric' fields.")

        key = f"{service}:{metric}"
        step_reward = reward_query_metrics(
            service=service,
            metric=metric,
            task=self._task,
            already_queried=self._state.queried_metrics,
        )
        self._accumulate(step_reward)

        if key not in self._state.queried_metrics:
            self._state.queried_metrics.append(key)

        all_metrics = self._incident.get("service_metrics", {})
        svc_metrics = all_metrics.get(service, {})
        value = svc_metrics.get(metric, "N/A")

        return IRWRObservation(
            incident_status="active",
            tool_output={"service": service, "metric": metric, "value": value},
            steps_taken=self._step_count,
            done=False,
            reward=step_reward,
        )

    def _handle_query_deployments(self, action: IRWRAction) -> IRWRObservation:
        include_config = bool(action.include_config_changes)

        step_reward = reward_query_deployments(
            include_config_changes=include_config,
            task=self._task,
            already_queried=self._state.queried_deployments,
            state=self._state,
        )
        self._accumulate(step_reward)

        output: dict = {
            "deployments": self._incident.get("deployments", []),
        }
        if self._incident.get("cron_jobs"):
            output["cron_jobs"] = self._incident["cron_jobs"]
        if include_config and self._incident.get("config_changes"):
            output["config_changes"] = self._incident["config_changes"]

        return IRWRObservation(
            incident_status="active",
            tool_output=output,
            steps_taken=self._step_count,
            done=False,
            reward=step_reward,
        )

    def _handle_remediation(self, action: IRWRAction) -> IRWRObservation:
        if not action.remediation_type or not action.target:
            return self._error(
                "execute_remediation requires 'remediation_type' and 'target' fields."
            )

        if (
            self._task == "medium_db_cascade"
            and self._primary_remediation_done
            and self._secondary_step < 2
        ):
            sec_reward = reward_secondary_remediation(
                remediation_type=action.remediation_type,
                target=action.target,
                secondary_step=self._secondary_step + 1,
            )
            self._secondary_step += 1
            self._accumulate(sec_reward)

            is_done = self._secondary_step >= 2

            return IRWRObservation(
                incident_status="resolved" if is_done else "active",
                tool_output={
                    "remediation_type": action.remediation_type,
                    "target": action.target,
                    "result": "success" if sec_reward > 0 else "no_effect",
                    "note": (
                        "Incident resolved." if is_done
                        else f"Service restarted. {2 - self._secondary_step} follow-up action(s) available."
                    ),
                },
                steps_taken=self._step_count,
                done=is_done,
                reward=sec_reward,
            )

        step_reward = reward_remediation(
            remediation_type=action.remediation_type,
            target=action.target,
            task=self._task,
            correct_remediation=self._state.correct_remediation,
            correct_target=self._state.correct_target,
            state=self._state,
        )

        self._state.remediation_issued = True

        if (
            self._task == "medium_db_cascade"
            and action.remediation_type == "kill_job"
            and action.target == "reporting-cron"
            and step_reward > 0
        ):
            self._primary_remediation_done = True
            self._accumulate(step_reward)

            return IRWRObservation(
                incident_status="active",
                tool_output={
                    "remediation_type": action.remediation_type,
                    "target": action.target,
                    "result": "success",
                    "note": (
                        "reporting-cron killed. DB CPU dropping. "
                        "Affected services (order-service, payment-service) still have "
                        "exhausted connection pools — you may restart them to accelerate recovery."
                    ),
                },
                steps_taken=self._step_count,
                done=False,
                reward=step_reward,
            )

        self._accumulate(step_reward)
        status = "resolved" if step_reward > 0 else "failed"

        return IRWRObservation(
            incident_status=status,
            tool_output={
                "remediation_type": action.remediation_type,
                "target": action.target,
                "result": "success" if step_reward > 0 else "wrong_remediation",
            },
            steps_taken=self._step_count,
            done=True,
            reward=step_reward,
        )

    def _accumulate(self, reward: float) -> None:
        self._state.cumulative_reward = max(
            0.0,
            self._state.cumulative_reward + reward,
        )

    def _error(self, message: str) -> IRWRObservation:
        self._accumulate(-0.10)
        return IRWRObservation(
            incident_status="active",
            error_log=message,
            steps_taken=self._step_count,
            done=False,
            reward=-0.10,
        )

    @property
    def state(self) -> IRWRState:
        return self._state
