"""The fake model's matching rules and the agent loop's limits."""

from __future__ import annotations

import asyncio

import pytest

from caseloop.agent.fake import labelled_value, same_value
from caseloop.agent.loop import RunStatus, run_agent
from caseloop.agent.model import ModelTurn, ToolCall, ToolSpec

# ------------------------------------------------------------ fake matching


@pytest.mark.parametrize("field, form, doc, same", [
    ("address", "1420 Pearl Street, Boulder, CO 80302", "1420 PEARL ST., BOULDER, CO 80302-1234", True),
    ("address", "12 Elm Ave Apt 4", "12 Elm Avenue #4", True),
    ("address", "1420 Pearl Street, Boulder, CO 80302", "2250 Blake St, Denver, CO 80205", False),
    ("address", "1420 Pearl Street, Boulder, CO 80302", "1402 Pearl Street, Boulder, CO 80302", False),
    ("date_of_birth", "1990-03-07", "03/07/1990", True),
    ("date_of_birth", "1990-03-07", "March 7, 1990", True),
    ("date_of_birth", "1990-03-07", "07/03/1990", False),
    ("full_name", "Maya Rose Ortiz", "MAYA R ORTIZ", True),
    ("full_name", "Maya Rose Ortiz", "Maya Ortiz", True),
    ("full_name", "Maya Rose Ortiz", "Mia Ortiz", False),
    ("id_number", "123456789", "123-456-789", True),
    ("id_number", "123456789", "123-456-780", False),
])
def test_same_value(field, form, doc, same):
    assert same_value(field, form, doc) is same


def test_labelled_value():
    assert labelled_value("address", "Mailing address: 2250 Blake St") == "2250 Blake St"
    assert labelled_value("full_name", "Account holder:  Maya Ortiz ") == "Maya Ortiz"
    assert labelled_value("address", "Account number: ****4821") is None


# --------------------------------------------------------------------- loop


class ScriptedModel:
    """Calls the given tools in order, one per turn, then stops."""

    model_id = "scripted"

    def __init__(self, calls, delay_s=0.0):
        self.calls, self.delay_s, self.seen = list(calls), delay_s, []

    def start(self, system, task, tools):
        model = self

        class Session:
            async def send(self, results):
                model.seen.extend(results)
                await asyncio.sleep(model.delay_s)
                if not model.calls:
                    return ModelTurn(text="done", input_tokens=10, output_tokens=2)
                name, args = model.calls.pop(0)
                return ModelTurn([ToolCall(f"c{len(model.seen)}", name, args)], input_tokens=10)

        return Session()


class EchoTools:
    def __init__(self, slow=()):
        self.slow, self.called = set(slow), []

    async def list_tools(self):
        return [ToolSpec(n, "", {"type": "object"}) for n in ("ping", "slow")]

    async def call(self, name, args):
        self.called.append(name)
        if name in self.slow:
            await asyncio.sleep(1)
        return True, {"pong": args}


def run(model, tools, **kw):
    return asyncio.run(run_agent(model, tools, system="s", task="t", **kw))


def test_loop_completes_and_counts():
    r = run(ScriptedModel([("ping", {"a": 1}), ("ping", {})]), EchoTools())
    assert (r.status, r.model_calls, r.tool_calls) == (RunStatus.COMPLETED, 3, 2)
    assert (r.input_tokens, r.output_tokens, r.final_text) == (30, 2, "done")


def test_tool_budget_stops_the_run():
    tools = EchoTools()
    r = run(ScriptedModel([("ping", {})] * 20), tools, max_tool_calls=12)
    assert r.status == RunStatus.BUDGET_EXCEEDED and r.tool_calls == 12 and len(tools.called) == 12


def test_unknown_tool_and_bad_args_go_back_to_the_model():
    model = ScriptedModel([("approve_task", {}), ("ping", "not-a-dict")])
    tools = EchoTools()
    r = run(model, tools)
    assert r.status == RunStatus.COMPLETED and tools.called == []
    assert [x.ok for x in model.seen] == [False, False]
    assert "Unknown tool 'approve_task'" in model.seen[0].content


def test_slow_tool_times_out_but_the_run_continues():
    model = ScriptedModel([("slow", {}), ("ping", {})])
    r = run(model, EchoTools(slow={"slow"}), tool_timeout_s=0.05)
    assert r.status == RunStatus.COMPLETED
    assert not model.seen[0].ok and "timed out" in model.seen[0].content and model.seen[1].ok


def test_slow_model_is_an_error():
    from caseloop.agent.model import ModelError

    with pytest.raises(ModelError, match="timed out"):
        run(ScriptedModel([("ping", {})], delay_s=1), EchoTools(), model_timeout_s=0.05)
