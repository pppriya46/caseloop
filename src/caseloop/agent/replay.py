"""Replay logs: one JSON Lines file per review attempt, for debugging and prompt tuning.

    replay/<attempt_id>.jsonl
      {"kind": "header", attempt_id, job_id, model_id, started_at}
      {"kind": "step", turn, tool, args, ok, result}   (or {"kind": "step", turn, text})
      {"kind": "summary", status, model_calls, tool_calls, input_tokens, output_tokens,
       final_text, error, finished_at}

Secrets are never written: any configured secret value (GEMINI_API_KEY,
ATTEMPT_TOKEN_SECRET, ...) that appears anywhere in a line is replaced with
"[REDACTED]" before the line is written. The model never sees these values,
so this is a second line of defence, not the first.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path

from caseloop.agent.loop import AgentRun

REDACTED = "[REDACTED]"


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _redact(line: str, secrets: Iterable[str]) -> str:
    for secret in secrets:
        if secret and len(secret) >= 8:  # don't blank out short, common strings
            line = line.replace(secret, REDACTED)
    return line


def write_replay(
    directory: str | Path,
    *,
    attempt_id: uuid.UUID,
    job_id: uuid.UUID,
    model_id: str,
    started_at: str,
    run: AgentRun,
    error: BaseException | None = None,
    secrets: Iterable[str] = (),
) -> Path:
    secrets = [s for s in secrets if s]
    path = Path(directory) / f"{attempt_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    records = [
        {"kind": "header", "attempt_id": str(attempt_id), "job_id": str(job_id),
         "model_id": model_id, "started_at": started_at},
        *({"kind": "step", **step} for step in run.transcript),
        {"kind": "summary", "status": "error" if error else str(run.status),
         "model_calls": run.model_calls, "tool_calls": run.tool_calls,
         "input_tokens": run.input_tokens, "output_tokens": run.output_tokens,
         "final_text": run.final_text,
         "error": f"{type(error).__name__}: {error}" if error else None,
         "finished_at": _now()},
    ]
    with path.open("w", encoding="utf-8") as f:
        for rec in records:
            f.write(_redact(json.dumps(rec, default=str, ensure_ascii=False), secrets) + "\n")
    return path
