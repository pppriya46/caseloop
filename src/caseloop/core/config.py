"""Settings loaded from environment variables, with an optional local .env file.

Real environment variables always win over .env, so Docker and the VM can
override anything. Secrets are never logged by this module.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]  # src/caseloop/core/config.py -> repo root
_COMMENT = re.compile(r"\s+#.*$")  # "value   # comment" -> "value"


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = _COMMENT.sub("", value).strip()
        os.environ.setdefault(key.strip(), value)


_load_dotenv(ROOT / ".env")


def get(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    return value if value not in (None, "") else default


DATABASE_URL = get(
    "DATABASE_URL", "postgresql+psycopg://caseloop:change-me@localhost:5432/caseloop"
)

# Signs the per-attempt token the worker sends to the MCP tools. Set a long
# random value in .env for any shared or cloud deployment.
ATTEMPT_TOKEN_SECRET = get("ATTEMPT_TOKEN_SECRET", "dev-only-insecure-secret")
# Reviewer sign-in sessions (email + password) last this long. Their signing key
# is derived from ATTEMPT_TOKEN_SECRET, so there is no second secret to manage.
SESSION_HOURS = float(get("SESSION_HOURS", "12"))

MODEL_BACKEND = (get("MODEL_BACKEND", "fake") or "fake").lower()
MAX_TOOL_CALLS = int(get("MAX_TOOL_CALLS", "12"))

# Gemini (MODEL_BACKEND=gemini). The key is only passed to the genai client.
GEMINI_API_KEY = get("GEMINI_API_KEY")
GEMINI_MODEL = get("GEMINI_MODEL")
_temp = get("GEMINI_TEMPERATURE")
GEMINI_TEMPERATURE = float(_temp) if _temp is not None else None  # None = model default
# Budget guard for one process (one API/worker lifetime, or one eval run):
# past either cap, model calls fail instead of spending more.
MAX_MODEL_CALLS_PER_RUN = int(get("MAX_MODEL_CALLS_PER_RUN", "200"))
MAX_MODEL_TOKENS_PER_RUN = int(get("MAX_MODEL_TOKENS_PER_RUN", "2000000"))
REPLAY_DIR = get("REPLAY_DIR", str(ROOT / "replay"))  # "" or "off" disables replay logs
if REPLAY_DIR in ("off", "none"):
    REPLAY_DIR = None
ATTEMPT_TIMEOUT_S = float(get("ATTEMPT_TIMEOUT_S", "300"))
# Queue, relay and worker (Phase 3).
RABBITMQ_URL = get("RABBITMQ_URL", "amqp://caseloop:change-me@localhost:5672/")
MCP_URL = get("MCP_URL", "http://localhost:8000/mcp/")  # where workers reach the tools
# Host headers the MCP endpoint accepts (DNS-rebinding protection); "api" is the
# Docker service name workers use. Add the VM's internal name here if it differs.
MCP_ALLOWED_HOSTS = [h.strip() for h in (get(
    "MCP_ALLOWED_HOSTS", "127.0.0.1:*,localhost:*,[::1]:*,api:*") or "").split(",") if h.strip()]
RELAY_POLL_S = float(get("RELAY_POLL_S", "0.5"))
LOG_LEVEL = get("LOG_LEVEL", "INFO")

# Failure tests only (Phase 4, core/crash.py and experiments/failures/). Leave unset.
CRASH_AT = get("CRASH_AT")  # after_commit_before_ack | mid_review | relay_after_publish
FAKE_LATENCY_S = float(get("FAKE_LATENCY_S", "0"))  # fake model: delay per turn
GEMINI_BASE_URL = get("GEMINI_BASE_URL")  # send Gemini requests elsewhere (e.g. a dead address)

