"""AnswerKeyModel: replays the answer key through the real tools. For checking the pipeline only.

It is not a reviewer. Before each review the scorer hands it the expected step from
answer_key.json; it then stages exactly those findings (with the key's quotes) and
records every other item as clear, through the same tools, staging rules and publish
step the real model uses. If a run with it is not 100% exact, the generator, the
answer keys, the quote check or the scorer disagree somewhere - which is what it is for.

Used with: uv run python experiments/accuracy/score.py --split stress --model replay
"""

from __future__ import annotations

import itertools
from collections.abc import Generator

from caseloop.agent.model import ModelTurn, ToolCall, ToolResult, ToolSpec

Policy = Generator[tuple[str, dict], ToolResult, str]


def replay_policy(expected: dict) -> Policy:
    snap = (yield ("get_case_snapshot", {})).content
    refs = {d["filename"]: d["ref"] for d in snap["documents"]}
    issues = {i["checklist_item"]: i for i in expected["open_issues"]}
    for item in snap["items_to_check"]:
        item_id = item["checklist_item"]
        if expected["checks"].get(item_id) == "issue":
            found = issues[item_id]
            result = yield ("stage_finding", {
                "checklist_item": item_id, "summary": found["summary"],
                "evidence": [{"ref": refs[e["file"]], "page": e["page"], "quote": e["quote"]}
                             for e in found["evidence"]],
            })
            if not result.ok:
                return f"stage_finding failed for {item_id}: {result.content}"
        else:
            yield ("record_check", {"checklist_item": item_id, "result": "clear"})
    return "Replayed the answer key."


class _Session:
    def __init__(self, expected: dict):
        self._policy = replay_policy(expected)
        self._ids = itertools.count(1)
        self._started = False

    async def send(self, results: list[ToolResult]) -> ModelTurn:
        try:
            if not self._started:
                self._started = True
                name, args = next(self._policy)
            else:
                name, args = self._policy.send(results[0])
        except StopIteration as done:
            return ModelTurn(text=done.value)
        return ModelTurn(tool_calls=[ToolCall(id=f"call_{next(self._ids)}", name=name, args=args)])


class AnswerKeyModel:
    model_id = "answer-key-replay"

    def __init__(self) -> None:
        self._expected: dict | None = None

    def expect(self, step: dict) -> None:
        """The expected step (from answer_key.json) for the next review."""
        self._expected = step

    def start(self, system: str, task: str, tools: list[ToolSpec]) -> _Session:
        if self._expected is None:
            raise RuntimeError("AnswerKeyModel.expect() must be called before each review")
        session, self._expected = _Session(self._expected), None
        return session
