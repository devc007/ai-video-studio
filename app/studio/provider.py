"""Simulated video provider. It makes no video and costs no money.

The provider job ID contains the start time, duration, and result. Thus the "provider"
remembers the job even if our worker crashes, as a real external service would.
"""
import random
import time
from dataclasses import dataclass

from . import config

NAME = "simulated"


@dataclass
class Result:
    done: bool
    ok: bool = False
    retryable: bool = False
    error: str | None = None
    cost_paise: int = 0


def submit(prompt: str, internal_prompt: str, attempt_no: int) -> str:
    # A real provider gets internal_prompt + prompt. The simulation uses only the test words.
    outcome = "ok"
    if random.randrange(100) < config.SIM_FAILURE_PERCENT:
        outcome = "retry"
    if config.SIM_TEST_PROMPTS:
        if "[fail]" in prompt:
            outcome = "retry"
        elif "[invalid]" in prompt:
            outcome = "reject"
        elif "[flaky]" in prompt:
            outcome = "retry" if attempt_no == 1 else "ok"
    duration = random.randint(config.SIM_MIN_SECONDS, config.SIM_MAX_SECONDS)
    return f"sim_{int(time.time())}_{duration}_{outcome}_{random.randrange(16**8):08x}"


def poll(provider_job_id: str) -> Result:
    _, started, duration, outcome, _ = provider_job_id.split("_")
    if time.time() < int(started) + int(duration):
        return Result(done=False)
    if outcome == "ok":
        return Result(done=True, ok=True, cost_paise=config.SIM_COST_PAISE)
    if outcome == "reject":
        return Result(done=True, error="The provider rejected the prompt")
    return Result(done=True, retryable=True, error="Temporary provider error")
