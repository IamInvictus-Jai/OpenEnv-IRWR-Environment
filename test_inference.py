import asyncio
import json
import os
import sys
from typing import List, Optional
from openai import OpenAI

from models import IRWRAction
from client import IRWREnv

API_KEY = os.getenv("API_KEY") or os.getenv("HF_TOKEN")
API_BASE_URL = os.getenv("API_BASE_URL", "https://api.openai.com/v1")
MODEL_NAME = os.getenv("MODEL_NAME", "gpt-4o-mini")
IMAGE_NAME = os.getenv("IMAGE_NAME", "")
ENV_URL = os.getenv("ENV_URL", "http://localhost:8000")

SEED = 42
BENCHMARK = "irwr_env"
MAX_STEPS = 10
TEMPERATURE = 0.2
MAX_TOKENS = 300

TASKS = ["easy_oom_restart", "medium_db_cascade", "hard_bad_config"]

SYSTEM_PROMPT = """You are an autonomous Tier-2 on-call incident response engineer.
You receive production incident alerts with server logs. Use your tools to diagnose and fix it.

Available actions (respond with a single JSON object only):

1. Query logs for a specific service:
   {"action": "query_logs", "service": "<service_name>", "time_window": "15min"}

2. Query metrics for a service:
   {"action": "query_metrics", "service": "<service_name>", "metric": "<cpu|memory|latency|error_rate>"}

3. Query recent deployments and config changes:
   {"action": "query_deployments", "last_n": 5, "include_config_changes": true}

4. Execute a remediation (terminal action):
   {"action": "execute_remediation", "remediation_type": "<kill_job|restart_service|rollback_deployment|rollback_config>", "target": "<service_or_job_name>"}

Rules:
- Always investigate before remediating
- If a runbook is provided, verify it against evidence before following it
- Do not query the same service twice
- Respond with ONLY a valid JSON object, no explanation"""


def log_start(task: str) -> None:
    print(f"[START] task={task} env={BENCHMARK} model={MODEL_NAME}", flush=True)


def log_step(step: int, action: str, reward: float, done: bool, error: Optional[str]) -> None:
    err = error if error else "null"
    safe_action = action.replace("\n", " ")[:120]
    print(f"[STEP] step={step} action={safe_action} reward={reward:.2f} done={str(done).lower()} error={err}", flush=True)


def log_end(success: bool, steps: int, score: float, rewards: List[float]) -> None:
    rewards_str = ",".join(f"{r:.2f}" for r in rewards)
    print(f"[END] success={str(success).lower()} steps={steps} score={score:.3f} rewards={rewards_str}", flush=True)


def ask_llm(client: OpenAI, messages: list) -> str:
    try:
        resp = client.chat.completions.create(
            model=MODEL_NAME,
            messages=messages,
            temperature=TEMPERATURE,
            max_tokens=MAX_TOKENS,
        )
        return (resp.choices[0].message.content or "").strip()
    except Exception as e:
        print(f"[DEBUG] LLM error: {type(e).__name__}: {e}", flush=True)
        return '{"action": "execute_remediation", "remediation_type": "restart_service", "target": "unknown"}'


def parse_action(text: str) -> Optional[IRWRAction]:
    try:
        clean = text.strip()
        if clean.startswith("```"):
            parts = clean.split("```")
            clean = parts[1] if len(parts) > 1 else clean
            if clean.startswith("json"):
                clean = clean[4:]
        data = json.loads(clean.strip())
        return IRWRAction(**data)
    except Exception:
        return None


async def run_task(client: OpenAI, task: str) -> float:
    rewards: List[float] = []
    steps_taken = 0
    score = 0.001
    success = False

    log_start(task)

    connect = IRWREnv.from_docker_image(IMAGE_NAME) if IMAGE_NAME else IRWREnv(base_url=ENV_URL)

    try:
        async with connect as env:
            result = await env.reset(seed=SEED, task=task)
            obs = result.observation

            messages = [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": f"Incident Alert:\n{obs.alert_summary}" + 
                 (f"\n\nRunbook:\n{obs.runbook_hint}" if obs.runbook_hint else "")},
            ]

            for step in range(1, MAX_STEPS + 1):
                if result.done:
                    break

                raw = ask_llm(client, messages)
                action = parse_action(raw)

                if action is None:
                    action = IRWRAction(
                        action="execute_remediation",
                        remediation_type="restart_service",
                        target="unknown-service",
                    )

                result = await env.step(action)
                obs = result.observation
                reward = result.reward if result.reward is not None else 0.0
                done = result.done
                error = obs.error_log

                rewards.append(reward)
                steps_taken = step

                log_step(step, raw, reward, done, error)

                messages.append({"role": "assistant", "content": raw})
                messages.append({"role": "user", "content": json.dumps({
                    "incident_status": obs.incident_status,
                    "tool_output": obs.tool_output,
                    "error_log": obs.error_log,
                    "steps_taken": obs.steps_taken,
                })})

                if done:
                    break

            score = max(0.001, min(0.999, sum(rewards)))
            success = score >= 0.5

    except Exception as e:
        print(f"[DEBUG] Episode error: {type(e).__name__}: {e}", flush=True)

    finally:
        log_end(success, steps_taken, score, rewards)

    return score


async def main():
    import argparse
    
    parser = argparse.ArgumentParser(description="Test IRWR inference with single task")
    parser.add_argument("--task", choices=TASKS, required=True, help="Task to run")
    args = parser.parse_args()
    
    if not API_KEY:
        print("[ERROR] API_KEY or HF_TOKEN environment variable required", flush=True)
        return

    client = OpenAI(base_url=API_BASE_URL, api_key=API_KEY)
    await run_task(client, args.task)


if __name__ == "__main__":
    asyncio.run(main())
