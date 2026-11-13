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

MODEL_BACKEND = (get("MODEL_BACKEND", "fake") or "fake").lower()
MAX_TOOL_CALLS = int(get("MAX_TOOL_CALLS", "12"))
ATTEMPT_TIMEOUT_S = float(get("ATTEMPT_TIMEOUT_S", "300"))
# Dev-only POST /cases/{id}/review-now (runs a review inside the API). Removed in Phase 3.
DEV_REVIEW_NOW = get("DEV_REVIEW_NOW", "1") == "1"
