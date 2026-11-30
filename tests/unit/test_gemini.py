"""GeminiModel with a stubbed genai client: no network, no API key, no cost."""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest
from google.genai import errors, types

from caseloop.agent.gemini import (
    BudgetExhausted,
    GeminiModel,
    ModelError,
    SpendBudget,
    to_gemini_schema,
)
from caseloop.agent.loop import AgentRun, run_agent
from caseloop.agent.model import ToolSpec, build_model
from caseloop.agent.replay import REDACTED, write_replay
from caseloop.apps.worker.review import tool_specs

# ------------------------------------------------------------------- helpers


def reply(*parts: types.Part, prompt_tokens=100, out_tokens=10, thoughts=5):
    return types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=list(parts)))],
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=prompt_tokens, candidates_token_count=out_tokens,
            thoughts_token_count=thoughts),
    )


def call_part(name, args, gemini_id=None, signature=None):
    return types.Part(function_call=types.FunctionCall(id=gemini_id, name=name, args=args),
                      thought_signature=signature)


class StubClient:
    """Stands in for genai.Client: .aio.models.generate_content returns scripted items."""

    def __init__(self, script):
        self.script = list(script)
        self.requests = []  # (contents snapshot, config) per HTTP request
        stub = self

        class Models:
            async def generate_content(self, *, model, contents, config):
                stub.requests.append((list(contents), config))
                item = stub.script.pop(0)
                if isinstance(item, BaseException):
                    raise item
                return item

        class Aio:
            models = Models()

        self.aio = Aio()


def api_error(code, status, retry_delay=None):
    cls = errors.ServerError if code >= 500 else errors.ClientError
    error = {"code": code, "message": "stub", "status": status}
    if retry_delay is not None:  # what Google sends with a 429
        error["details"] = [
            {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": []},
            {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": retry_delay},
        ]
    return cls(code, {"error": error})


class EchoTools:
    def __init__(self, specs):
        self.specs, self.calls = specs, []

    async def list_tools(self):
        return self.specs

    async def call(self, name, args):
        self.calls.append((name, args))
        return True, {"tool": name, "echo": args}


SPECS = [ToolSpec("get_case_snapshot", "Snapshot.", {"type": "object", "properties": {}}),
         ToolSpec("record_check", "Record.", {
             "type": "object", "required": ["checklist_item", "result"],
             "properties": {"checklist_item": {"type": "string"},
                            "result": {"enum": ["clear", "not_checked"], "type": "string"}}})]


def model_for(script, **kw):
    client = StubClient(script)
    kw.setdefault("backoff_base_s", 0.0)
    kw.setdefault("rate_limit_backoff_s", 0.0)
    return GeminiModel("gemini-test-flash", client=client, **kw), client


# ------------------------------------------------------------------- schemas


def test_real_tool_schemas_become_plain_json_schema():
    specs = {s.name: s for s in asyncio.run(tool_specs())}
    for spec in specs.values():
        text = json.dumps(to_gemini_schema(spec.input_schema))
        for banned in ('"$ref"', '"$defs"', '"anyOf"', '"title"', '"default"'):
            assert banned not in text, (spec.name, banned)

    finding = to_gemini_schema(specs["stage_finding"].input_schema)
    evidence = finding["properties"]["evidence"]["items"]
    assert evidence["type"] == "object"
    assert set(evidence["required"]) == {"ref", "page", "quote"}
    assert "quote" in evidence["properties"]

    read = to_gemini_schema(specs["read_document"].input_schema)
    assert read["properties"]["page"] == {"type": "integer"}  # anyOf [int, null] -> int
    assert read["required"] == ["ref"]  # page stays optional


def test_recursive_ref_is_rejected():
    schema = {"$defs": {"N": {"type": "object", "properties": {"next": {"$ref": "#/$defs/N"}}}},
              "type": "object", "properties": {"n": {"$ref": "#/$defs/N"}}}
    with pytest.raises(ValueError, match="recursive"):
        to_gemini_schema(schema)


# ----------------------------------------------------------- function calling


def test_full_loop_round_trip():
    model, client = model_for([
        reply(call_part("get_case_snapshot", {}, gemini_id="g-1", signature=b"sig-1")),
        reply(call_part("record_check", {"checklist_item": "address_match", "result": "clear"})),
        reply(types.Part(text="thinking...", thought=True), types.Part(text="All items decided.")),
    ])
    tools = EchoTools(SPECS)
    run = asyncio.run(run_agent(model, tools, system="SYS", task="Review."))

    assert run.final_text == "All items decided."  # thought text is not the answer
    assert [c[0] for c in tools.calls] == ["get_case_snapshot", "record_check"]
    assert run.model_calls == 3
    assert (run.input_tokens, run.output_tokens) == (300, 45)  # output includes thoughts
    assert (model.budget.calls, model.budget.tokens) == (3, 345)

    first_contents, config = client.requests[0]
    assert config.system_instruction == "SYS"
    assert config.automatic_function_calling.disable is True
    assert [d.name for d in config.tools[0].function_declarations] == [s.name for s in SPECS]

    contents, _ = client.requests[1]
    model_turn, answer = contents[1], contents[2]
    assert model_turn.parts[0].thought_signature == b"sig-1"  # sent back unchanged
    resp = answer.parts[0].function_response
    assert (resp.id, resp.name) == ("g-1", "get_case_snapshot")
    assert resp.response == {"result": {"tool": "get_case_snapshot", "echo": {}}}

    contents, _ = client.requests[2]
    assert contents[-1].parts[0].function_response.id is None  # Gemini gave no id


def test_tool_error_goes_back_as_error():
    model, client = model_for([
        reply(call_part("no_such_tool", {})),
        reply(types.Part(text="ok")),
    ])
    asyncio.run(run_agent(model, EchoTools(SPECS), system="S", task="T"))
    resp = client.requests[1][0][-1].parts[0].function_response
    assert "error" in resp.response and "Unknown tool" in resp.response["error"]


def test_blocked_response_is_a_model_error():
    blocked = types.GenerateContentResponse(
        candidates=[], prompt_feedback=types.GenerateContentResponsePromptFeedback(
            block_reason=types.BlockedReason.SAFETY))
    model, _ = model_for([blocked])
    with pytest.raises(ModelError, match="no content"):
        asyncio.run(run_agent(model, EchoTools(SPECS), system="S", task="T"))


# -------------------------------------------------------- retries and budget


@pytest.mark.parametrize("code, status", [(429, "RESOURCE_EXHAUSTED"), (503, "UNAVAILABLE")])
def test_retryable_errors_are_retried(code, status):
    model, client = model_for([api_error(code, status), api_error(code, status),
                               reply(types.Part(text="done"))])
    run = asyncio.run(run_agent(model, EchoTools(SPECS), system="S", task="T"))
    assert run.final_text == "done"
    assert len(client.requests) == 3
    assert model.budget.calls == 3  # every HTTP request counts


@pytest.fixture
def sleeps(monkeypatch):
    """Record the waits instead of sleeping."""
    from caseloop.agent import gemini

    waited = []

    async def fake_sleep(seconds):
        waited.append(seconds)

    monkeypatch.setattr(gemini.asyncio, "sleep", fake_sleep)
    return waited


@pytest.mark.parametrize("hint, low, high", [
    ("7s", 7.0, 8.4),        # Google's suggestion, plus up to 20% jitter
    ("2.5s", 2.5, 3.0),
    ("500s", 60.0, 72.0),    # capped at max_rate_limit_wait_s
])
def test_429_waits_the_delay_google_suggests(sleeps, hint, low, high):
    model, client = model_for([api_error(429, "RESOURCE_EXHAUSTED", hint),
                               reply(types.Part(text="done"))], rate_limit_backoff_s=5.0)
    run = asyncio.run(run_agent(model, EchoTools(SPECS), system="S", task="T"))
    assert run.final_text == "done"
    [waited] = sleeps
    assert low <= waited <= high


def test_429_without_hint_backs_off_from_5s(sleeps):
    model, _ = model_for([api_error(429, "RESOURCE_EXHAUSTED")] * 2 + [reply(types.Part(text="ok"))],
                         rate_limit_backoff_s=5.0)
    asyncio.run(run_agent(model, EchoTools(SPECS), system="S", task="T"))
    assert 5.0 <= sleeps[0] <= 6.0 and 10.0 <= sleeps[1] <= 12.0


def test_retry_delay_hint_parsing():
    from caseloop.agent.gemini import retry_delay_hint

    assert retry_delay_hint(api_error(429, "RESOURCE_EXHAUSTED", "37s")) == 37.0
    assert retry_delay_hint(api_error(429, "RESOURCE_EXHAUSTED")) is None
    assert retry_delay_hint(api_error(429, "RESOURCE_EXHAUSTED", "soon")) is None


def test_retries_give_up_after_max():
    model, client = model_for([api_error(429, "RESOURCE_EXHAUSTED")] * 4, max_retries=3)
    with pytest.raises(ModelError, match="429"):
        asyncio.run(run_agent(model, EchoTools(SPECS), system="S", task="T"))
    assert len(client.requests) == 4  # 1 + 3 retries


def test_client_errors_are_not_retried():
    model, client = model_for([api_error(400, "INVALID_ARGUMENT"), reply(types.Part(text="x"))])
    with pytest.raises(ModelError, match="400"):
        asyncio.run(run_agent(model, EchoTools(SPECS), system="S", task="T"))
    assert len(client.requests) == 1


def test_network_errors_are_retried():
    model, client = model_for([ConnectionError("reset"), reply(types.Part(text="done"))])
    run = asyncio.run(run_agent(model, EchoTools(SPECS), system="S", task="T"))
    assert run.final_text == "done" and len(client.requests) == 2


def test_call_budget_stops_before_sending():
    model, client = model_for([reply(call_part("get_case_snapshot", {}))] * 5,
                              budget=SpendBudget(max_calls=2))
    with pytest.raises(BudgetExhausted):
        asyncio.run(run_agent(model, EchoTools(SPECS), system="S", task="T"))
    assert len(client.requests) == 2


def test_budget_is_shared_across_sessions():
    budget = SpendBudget(max_tokens=200)
    model, client = model_for([reply(types.Part(text="a"), prompt_tokens=150, out_tokens=40,
                                     thoughts=10)] * 3, budget=budget)
    asyncio.run(run_agent(model, EchoTools(SPECS), system="S", task="T"))  # uses 200 tokens
    with pytest.raises(BudgetExhausted, match="token"):
        asyncio.run(run_agent(model, EchoTools(SPECS), system="S", task="T"))
    assert len(client.requests) == 1


def test_build_model_requires_settings(monkeypatch):
    from caseloop.core import config

    monkeypatch.setattr(config, "GEMINI_MODEL", "gemini-test-flash")
    monkeypatch.setattr(config, "GEMINI_API_KEY", None)
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        build_model("gemini")
    monkeypatch.setattr(config, "GEMINI_MODEL", None)
    with pytest.raises(ValueError, match="GEMINI_MODEL"):
        build_model("gemini")
    with pytest.raises(ValueError, match="Unknown"):
        build_model("gpt")


# ---------------------------------------------------------------- replay log


def test_replay_redacts_secrets_and_survives_errors(tmp_path):
    secret = "AIzaSy-THIS-IS-A-FAKE-KEY-123456"
    run = AgentRun(model_calls=1, tool_calls=1, transcript=[
        {"turn": 1, "tool": "read_document", "args": {"ref": "D1"},
         "ok": True, "result": f"page text ... {secret} ..."}])
    path = write_replay(tmp_path, attempt_id=uuid.uuid4(), job_id=uuid.uuid4(),
                        model_id="gemini-test-flash", started_at="2026-11-13T00:00:00+00:00",
                        run=run, error=ModelError(f"boom {secret}"), secrets=[secret, ""])
    text = path.read_text()
    assert secret not in text and REDACTED in text
    lines = [json.loads(line) for line in text.splitlines()]
    assert [r["kind"] for r in lines] == ["header", "step", "summary"]
    assert lines[-1]["status"] == "error" and "ModelError" in lines[-1]["error"]


def test_tests_cannot_reach_real_gemini():
    """The autouse fixture in tests/conftest.py: the API key is hidden from every test."""
    from caseloop.core import config

    assert config.MODEL_BACKEND == "fake" and config.GEMINI_API_KEY is None
    assert config.REPLAY_DIR is None
