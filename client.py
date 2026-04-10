from typing import Dict
from openenv.core import EnvClient
from openenv.core.client_types import StepResult
from models import IRWRAction, IRWRObservation, IRWRState


class IRWREnv(EnvClient[IRWRAction, IRWRObservation, IRWRState]):
    
    def _step_payload(self, action: IRWRAction) -> Dict:
        return action.model_dump(exclude_none=True)

    def _parse_result(self, payload: Dict) -> StepResult[IRWRObservation]:
        obs_data = payload.get("observation", {})
        observation = IRWRObservation(**obs_data)
        
        return StepResult(
            observation=observation,
            reward=payload.get("reward"),
            done=payload.get("done", False),
        )

    def _parse_state(self, payload: Dict) -> IRWRState:
        return IRWRState(**payload)
