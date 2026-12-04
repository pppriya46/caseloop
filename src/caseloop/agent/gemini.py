"""GeminiModel: the real LLM behind the ModelClient interface (agent/model.py).

One ModelSession = one review. Each send() is one generate_content request with
the whole conversation so far; Gemini answers with function calls or text.
Automatic function calling is off: the bounded loop (agent/loop.py) runs the
tools, so every limit and timeout stays in one place.

What this module adds on top of the raw API:
- Tool schemas: MCP publishes Pydantic JSON Schemas ($defs/$ref, titles,
  anyOf [X, null]). to_gemini_schema() turns them into the plain subset that
  function declarations accept.
- Retries: 429 and 5xx errors (and network errors) are retried with
  exponential backoff and jitter. For 429 (rate limit) the delay Google
  suggests (RetryInfo.retryDelay) is used when present, capped at
  max_rate_limit_wait_s; without a hint the backoff starts at 5 s.
  Anything else (400, 403, ...) raises at once. Every single HTTP request
  has its own timeout (request_timeout_s).
- Budget guard: a SpendBudget shared by every session of this GeminiModel
  counts requests and tokens. Past MAX_MODEL_CALLS_PER_RUN or
  MAX_MODEL_TOKENS_PER_RUN it raises BudgetExhausted *before* sending, so a
  runaway eval or worker cannot spend more than the cap. "Run" = this process.

The model's reply content is appended to the history exactly as received, so
thought signatures (Gemini 3 thinking models) go back unchanged.
The API key is only handed to genai.Client; it is never logged or stored here.
"""

from __future__ import annotations

import asyncio
import copy
import itertools
import random
import threading
from dataclasses import dataclass
from typing import Any

from caseloop.agent.model import ModelError, ModelTurn, ToolCall, ToolResult, ToolSpec
from caseloop.core.log import get_logger

log = get_logger("caseloop.gemini")

RETRY_CODES = {429, 500, 502, 503, 504}


def _network_errors() -> tuple[type[BaseException], ...]:
    errs: list[type[BaseException]] = [ConnectionError, TimeoutError, OSError]
    for mod in ("httpx", "httpx2"):  # genai uses either, depending on version
        try:
            errs.append(__import__(mod).TransportError)
        except (ImportError, AttributeError):
            pass
    return tuple(errs)


NETWORK_ERRORS = _network_errors()


def retry_delay_hint(exc: Any) -> float | None:
    """Seconds from a 429's google.rpc.RetryInfo ("retryDelay": "37s"), if Google sent one."""
    details = getattr(exc, "details", None)
    error = details.get("error", details) if isinstance(details, dict) else {}
    for d in (error.get("details") or []) if isinstance(error, dict) else []:
        delay = d.get("retryDelay") if isinstance(d, dict) else None
        if isinstance(delay, str) and delay.endswith("s"):
            try:
                return float(delay[:-1])
            except ValueError:
                return None
    return None


class BudgetExhausted(ModelError):
    """The process-wide call or token cap is reached. No request was sent."""


# -------------------------------------------------------------------- budget


@dataclass
class SpendBudget:
    max_calls: int | None = None
    max_tokens: int | None = None
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0

    def __post_init__(self) -> None:
        self._lock = threading.Lock()  # safe if reviews ever run in several threads

    @property
    def tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def reserve_call(self) -> None:
        with self._lock:
            if self.max_calls is not None and self.calls >= self.max_calls:
                raise BudgetExhausted(f"model call budget reached ({self.calls}/{self.max_calls})")
            if self.max_tokens is not None and self.tokens >= self.max_tokens:
                raise BudgetExhausted(f"model token budget reached ({self.tokens}/{self.max_tokens})")
            self.calls += 1

    def add_tokens(self, input_tokens: int, output_tokens: int) -> None:
        with self._lock:
            self.input_tokens += input_tokens
            self.output_tokens += output_tokens


# ------------------------------------------------------------------- schemas

_DROP_KEYS = {"title", "$defs", "definitions", "default", "$schema", "additionalProperties"}


def to_gemini_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Inline $refs, drop titles/defaults, and turn anyOf [X, null] into X.

    Optional arguments stay optional because they are not in "required".
    """
    defs = {**schema.get("definitions", {}), **schema.get("$defs", {})}

    def resolve(node: Any, seen: frozenset[str]) -> Any:
        if isinstance(node, list):
            return [resolve(n, seen) for n in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            name = node["$ref"].rsplit("/", 1)[-1]
            if name in seen:
                raise ValueError(f"recursive schema reference {name!r} is not supported")
            return resolve(copy.deepcopy(defs[name]), seen | {name})
        for key in ("anyOf", "oneOf"):
            if key in node:
                options = [o for o in node[key] if o.get("type") != "null"]
                if len(options) == 1:
                    merged = {k: v for k, v in node.items() if k != key}
                    merged.update(options[0])
                    return resolve(merged, seen)
        return {k: resolve(v, seen) for k, v in node.items() if k not in _DROP_KEYS}

    out = resolve(schema, frozenset())
    out.setdefault("type", "object")
    out.setdefault("properties", {})
    return out


# --------------------------------------------------------------------- model


class GeminiModel:
    """ModelClient for Gemini. `client` is a google.genai.Client (or a test stub)."""

    def __init__(
        self,
        model_id: str,
        *,
        client: Any = None,
        api_key: str | None = None,
        budget: SpendBudget | None = None,
        temperature: float | None = None,
        base_url: str | None = None,  # failure tests: a dead address (config.GEMINI_BASE_URL)
        max_retries: int = 3,
        backoff_base_s: float = 1.0,
        backoff_max_s: float = 16.0,
        rate_limit_backoff_s: float = 5.0,
        max_rate_limit_wait_s: float = 60.0,
        request_timeout_s: float = 60.0,
    ):
        if not model_id:
            raise ValueError("GEMINI_MODEL is not set: pin an exact Flash model ID in .env")
        if client is None:
            if not api_key:
                raise ValueError("GEMINI_API_KEY is not set")
            from google import genai
            from google.genai import types

            # A fresh client per session: its async HTTP pool belongs to one event
            # loop, and the evaluation and tests run reviews in separate asyncio.run() calls.
            options = types.HttpOptions(timeout=int(request_timeout_s * 1000), base_url=base_url)
            self._new_client = lambda: genai.Client(api_key=api_key, http_options=options)
        else:
            self._new_client = lambda: client
        self.model_id = model_id
        self.budget = budget or SpendBudget()
        self.temperature = temperature
        self.max_retries = max_retries
        self.backoff_base_s = backoff_base_s
        self.backoff_max_s = backoff_max_s
        self.rate_limit_backoff_s = rate_limit_backoff_s
        self.max_rate_limit_wait_s = max_rate_limit_wait_s

    def start(self, system: str, task: str, tools: list[ToolSpec]) -> GeminiSession:
        return GeminiSession(self, system, task, tools)

    async def complete(self, system: str, prompt: str) -> str:
        """One text-only request without tools (the draft-message button). Not used by reviews."""
        from google.genai import types

        config = types.GenerateContentConfig(system_instruction=system,
                                             temperature=self.temperature)
        contents = [types.Content(role="user", parts=[types.Part(text=prompt)])]
        resp = await self.generate(self._new_client(), contents, config)
        usage = resp.usage_metadata
        if usage:
            self.budget.add_tokens(usage.prompt_token_count or 0,
                                   (usage.candidates_token_count or 0)
                                   + (usage.thoughts_token_count or 0))
        parts = resp.candidates[0].content.parts if resp.candidates and \
            resp.candidates[0].content else []
        text = "".join(p.text for p in parts or [] if p.text and not p.thought).strip()
        if not text:
            raise ModelError("Gemini returned no text")
        return text

    async def generate(self, client: Any, contents: list, config: Any) -> Any:
        """One logical request, with retries. Every HTTP request counts against the budget."""
        from google.genai import errors

        for attempt in itertools.count():
            self.budget.reserve_call()
            try:
                return await client.aio.models.generate_content(
                    model=self.model_id, contents=contents, config=config)
            except errors.APIError as exc:
                retryable = exc.code in RETRY_CODES
                if not retryable or attempt >= self.max_retries:
                    raise ModelError(f"Gemini error {exc.code} {exc.status or ''}".strip()) from exc
                reason = str(exc.code)
                if exc.code == 429:
                    hint = retry_delay_hint(exc)
                    delay = hint if hint is not None else self.rate_limit_backoff_s * 2 ** attempt
                    delay = min(self.max_rate_limit_wait_s, delay) * random.uniform(1.0, 1.2)
                    log.warning("gemini_retry", reason=reason, wait_s=round(delay, 1), attempt=attempt + 1)
                    await asyncio.sleep(delay)
                    continue
            except NETWORK_ERRORS as exc:  # network-level failures
                if attempt >= self.max_retries:
                    raise ModelError(f"Gemini unreachable: {type(exc).__name__}") from exc
                reason = type(exc).__name__
            delay = min(self.backoff_max_s, self.backoff_base_s * 2 ** attempt)
            log.warning("gemini_retry", reason=reason, wait_s=round(delay, 1), attempt=attempt + 1)
            await asyncio.sleep(delay * random.uniform(0.5, 1.0))
        raise AssertionError("unreachable")


class GeminiSession:
    def __init__(self, model: GeminiModel, system: str, task: str, tools: list[ToolSpec]):
        from google.genai import types

        self._model = model
        self._client = model._new_client()
        self._types = types
        self._contents: list = [types.Content(role="user", parts=[types.Part(text=task)])]
        self._config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=model.temperature,
            tools=[types.Tool(function_declarations=[
                types.FunctionDeclaration(name=t.name, description=t.description,
                                          parameters_json_schema=to_gemini_schema(t.input_schema))
                for t in tools
            ])],
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        self._ids = itertools.count(1)
        self._gemini_ids: dict[str, str | None] = {}  # our call id -> Gemini's (may be None)

    async def send(self, results: list[ToolResult]) -> ModelTurn:
        types = self._types
        if results:
            self._contents.append(types.Content(role="user", parts=[
                types.Part(function_response=types.FunctionResponse(
                    id=self._gemini_ids.get(r.call_id), name=r.name,
                    response={"result": r.content} if r.ok else {"error": r.content}))
                for r in results
            ]))

        resp = await self._model.generate(self._client, self._contents, self._config)

        usage = resp.usage_metadata
        input_tokens = (usage.prompt_token_count or 0) if usage else 0
        output_tokens = ((usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0)
                         if usage else 0)
        self._model.budget.add_tokens(input_tokens, output_tokens)

        if not resp.candidates or resp.candidates[0].content is None:
            feedback = getattr(resp, "prompt_feedback", None)
            reason = getattr(feedback, "block_reason", None) if feedback else None
            finish = resp.candidates[0].finish_reason if resp.candidates else None
            raise ModelError(f"Gemini returned no content (block_reason={reason}, "
                             f"finish_reason={finish})")

        content = resp.candidates[0].content
        self._contents.append(content)  # unchanged: keeps thought signatures

        calls: list[ToolCall] = []
        texts: list[str] = []
        for part in content.parts or []:
            if part.function_call is not None:
                call_id = f"c{next(self._ids)}"
                self._gemini_ids[call_id] = part.function_call.id
                calls.append(ToolCall(call_id, part.function_call.name or "",
                                      dict(part.function_call.args or {})))
            elif part.text and not part.thought:
                texts.append(part.text)

        return ModelTurn(tool_calls=calls, text="".join(texts).strip() or None,
                         input_tokens=input_tokens, output_tokens=output_tokens)
