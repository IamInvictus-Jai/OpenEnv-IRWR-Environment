from openenv.core.env_server.types import Action, Observation, State
from pydantic import Field
from typing import Literal, Optional, Any


class IRWRAction(Action):
    action: Literal[
        "query_logs",
        "query_metrics",
        "query_deployments",
        "execute_remediation"
    ]

    service: Optional[str] = None
    time_window: Optional[Literal["5min", "15min", "30min", "1hr"]] = None
    metric: Optional[Literal["cpu", "memory", "latency", "error_rate"]] = None
    last_n: Optional[int] = None
    include_config_changes: Optional[bool] = False
    remediation_type: Optional[Literal[
        "kill_job",
        "restart_service",
        "scale_deployment",
        "rollback_deployment",
        "rollback_config"
    ]] = None
    target: Optional[str] = None


class IRWRObservation(Observation):
    incident_status: Literal["active", "resolved", "failed"] = "active"
    alert_summary: Optional[str] = None
    tool_output: Optional[dict[str, Any]] = None
    error_log: Optional[str] = None
    steps_taken: int = 0
    runbook_hint: Optional[str] = None


class IRWRState(State):
    task_name: str = ""
    incident_id: str = ""
    root_cause_service: str = ""
    root_cause_type: str = ""
    correct_remediation: str = ""
    correct_target: str = ""
    queried_services: list[str] = Field(default_factory=list)
    queried_metrics: list[str] = Field(default_factory=list)
    queried_deployments: bool = False
    queried_config_changes: bool = False
    remediation_issued: bool = False
    cumulative_reward: float = 0.0
