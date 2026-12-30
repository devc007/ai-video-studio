"""All settings come from environment variables. Secrets have no default value."""
import os


def required(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        raise RuntimeError(f"Environment variable {name} is not set")
    return value


def integer(name: str, default: int) -> int:
    return int(os.environ.get(name) or default)


APP_VERSION = os.environ.get("APP_VERSION") or "dev"

# Credits
SIGNUP_CREDITS = integer("SIGNUP_CREDITS", 10)
JOB_COST = integer("JOB_COST", 1)

# Job handling
QUEUE_NAME = "generation"
MAX_ATTEMPTS = integer("MAX_ATTEMPTS", 3)            # paid provider calls for one job
MAX_RECOVERIES = integer("MAX_RECOVERIES", 3)        # worker crashes for one job
RETRY_DELAY_SECONDS = integer("RETRY_DELAY_SECONDS", 10)
HEARTBEAT_SECONDS = integer("HEARTBEAT_SECONDS", 5)
STALE_SECONDS = integer("STALE_SECONDS", 30)         # no heartbeat for this time = abandoned
RECONCILE_SECONDS = integer("RECONCILE_SECONDS", 10)
ENQUEUE_GRACE_SECONDS = integer("ENQUEUE_GRACE_SECONDS", 10)
RQ_JOB_TIMEOUT = integer("RQ_JOB_TIMEOUT", 600)

# Simulated provider (fictional price)
SIM_MIN_SECONDS = integer("SIM_MIN_SECONDS", 30)
SIM_MAX_SECONDS = integer("SIM_MAX_SECONDS", 90)
SIM_FAILURE_PERCENT = integer("SIM_FAILURE_PERCENT", 0)
SIM_COST_PAISE = integer("SIM_COST_PAISE", 4000)
SIM_TEST_PROMPTS = os.environ.get("SIM_TEST_PROMPTS", "false").lower() == "true"

# One password check needs 64 MB of memory. More than 4 in parallel are not faster on 12 CPU threads.
HASH_PARALLEL = integer("HASH_PARALLEL", 4)
HASH_WAIT_SECONDS = integer("HASH_WAIT_SECONDS", 10)

# Abuse controls
SIGNUP_POW_BITS = integer("SIGNUP_POW_BITS", 14)       # 14 bits = about 16 000 hashes for one sign-up
LOGIN_FAILURES_MAX = integer("LOGIN_FAILURES_MAX", 10) # for one account in 15 minutes
TEMPLATES_PER_HOUR = integer("TEMPLATES_PER_HOUR", 72) # for one user, 0 = no limit

VIDEO_DIR = os.environ.get("VIDEO_DIR") or "/videos"
DB_POOL_MAX = integer("DB_POOL_MAX", 5)
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "false").lower() == "true"
SESSION_HOURS = integer("SESSION_HOURS", 8)
