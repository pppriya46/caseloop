"""FakeModel: a deterministic, rule-based stand-in for the LLM.

It talks to the tools exactly like a real model would (one tool call per turn,
reading the JSON results), so everything around the model - MCP, the loop, the
staging rules, publish - is exercised for free and repeatably.

How it reviews: it reads every readable document the checks need, looks for
labelled lines ("Mailing address: ...", "Date of birth: ...") and compares the
value with the form, ignoring harmless differences (letter case, St./Street,
date formats, dashes in ID numbers, a missing middle name). It also serves as
the rule-based baseline for the accuracy evaluation.

FixedLatencyFakeModel adds a fixed delay per turn, to imitate model latency in
the load tests without paying for real calls.
"""

from __future__ import annotations

import asyncio
import itertools
import re
from collections.abc import Generator
from datetime import date, datetime

from caseloop.agent.model import ModelTurn, ToolCall, ToolResult, ToolSpec

LABELS = {
    "full_name": ["full name", "name", "account holder", "account name", "customer name"],
    "date_of_birth": ["date of birth", "birth date", "dob"],
    "address": ["mailing address", "residential address", "service address", "address"],
    "id_number": ["license number", "licence number", "id number", "document number"],
}

ABBREVIATIONS = {
    "st": "street", "ave": "avenue", "av": "avenue", "rd": "road", "blvd": "boulevard",
    "dr": "drive", "ln": "lane", "ct": "court", "pl": "place", "apt": "apartment",
    "ste": "suite", "n": "north", "s": "south", "e": "east", "w": "west",
}

DATE_FORMATS = ["%Y-%m-%d", "%m/%d/%Y", "%m-%d-%Y", "%B %d, %Y", "%b %d, %Y", "%d %B %Y"]

TASKS = {
    "address": "Ask the applicant to confirm their current residential address and to send a "
               "proof-of-address document that matches it.",
    "full_name": "Ask the applicant to explain the name difference (for example a legal name "
                 "change) and to send a supporting document.",
    "date_of_birth": "Ask the applicant to confirm their date of birth; the form and the photo ID "
                     "disagree.",
    "id_number": "Ask the applicant to confirm their ID number; the form and the photo ID disagree.",
}


# ------------------------------------------------------------ value matching


def labelled_value(field: str, line: str) -> str | None:
    for label in LABELS.get(field, []):
        m = re.match(rf"^\s*{re.escape(label)}\s*:\s*(.+?)\s*$", line, re.IGNORECASE)
        if m:
            return m.group(1)
    return None


def _parse_date(value: str) -> date | None:
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(value.strip(), fmt).date()
        except ValueError:
            continue
    return None


def _address_tokens(value: str) -> list[str]:
    v = re.sub(r"\b(\d{5})-\d{4}\b", r"\1", value.lower())  # ZIP+4 -> ZIP
    v = v.replace("#", " apt ")
    return [ABBREVIATIONS.get(t, t) for t in re.findall(r"[a-z0-9]+", v)]


def same_value(field: str, expected: str, found: str) -> bool:
    if field == "full_name":
        a, b = re.findall(r"[a-z]+", expected.lower()), re.findall(r"[a-z]+", found.lower())
        return bool(a and b) and (a[0], a[-1]) == (b[0], b[-1])  # middle names may differ
    if field == "date_of_birth":
        da, db = _parse_date(expected), _parse_date(found)
        if da and db:
            return da == db
    if field == "address":
        return _address_tokens(expected) == _address_tokens(found)
    if field == "id_number":
        return re.sub(r"[\s-]", "", expected).upper() == re.sub(r"[\s-]", "", found).upper()
    return " ".join(expected.lower().split()) == " ".join(found.lower().split())


# -------------------------------------------------------------- the policy

Policy = Generator[tuple[str, dict], ToolResult, str]


def review_policy() -> Policy:
    """Yields (tool, args); receives each ToolResult; returns the final text."""
    snap = (yield ("get_case_snapshot", {})).content
    form = snap["application_fields"]
    docs = {d["ref"]: d for d in snap["documents"]}
    items = snap["items_to_check"]
    needed = {t for item in items for t in item["compare_doc_types"]}

    pages: dict[str, list[dict]] = {}
    for ref, d in docs.items():
        if d["readable"] and d["doc_type"] in needed:
            result = yield ("read_document", {"ref": ref})
            if result.ok:
                pages[ref] = result.content["pages"]

    for item in items:
        field, item_id = item["field"], item["checklist_item"]
        expected = str(form.get(field) or "")
        mismatches, found_any = [], False
        for ref, doc_pages in pages.items():
            if docs[ref]["doc_type"] not in item["compare_doc_types"]:
                continue
            for page in doc_pages:
                for line in page["text"].splitlines():
                    value = labelled_value(field, line)
                    if value is None:
                        continue
                    found_any = True
                    if not same_value(field, expected, value):
                        mismatches.append((ref, page["page"], line.strip(), value))

        if mismatches:
            where = "; the ".join(f"{docs[r]['doc_type'].replace('_', ' ')} says '{v}'"
                                  for r, _, _, v in mismatches)
            result = yield ("stage_finding", {
                "checklist_item": item_id,
                "summary": f"The form says '{expected}', but the {where}.",
                "evidence": [{"ref": r, "page": p, "quote": q} for r, p, q, _ in mismatches[:5]],
            })
            if result.ok:
                yield ("propose_task", {"checklist_item": item_id,
                                        "text": TASKS.get(field, "Ask the applicant to clarify.")})
        elif found_any:
            yield ("record_check", {"checklist_item": item_id, "result": "clear",
                                    "note": "Matches the documents."})
        else:
            yield ("record_check", {"checklist_item": item_id, "result": "not_checked",
                                    "note": f"Could not find the {field} on the documents."})
    return "Review complete."


class _FakeSession:
    def __init__(self, latency_s: float):
        self._policy = review_policy()
        self._ids = itertools.count(1)
        self._latency_s = latency_s
        self._started = False

    async def send(self, results: list[ToolResult]) -> ModelTurn:
        if self._latency_s:
            await asyncio.sleep(self._latency_s)
        try:
            if not self._started:
                self._started = True
                name, args = next(self._policy)
            else:
                name, args = self._policy.send(results[0])
        except StopIteration as done:
            return ModelTurn(text=done.value)
        return ModelTurn(tool_calls=[ToolCall(id=f"call_{next(self._ids)}", name=name, args=args)])


class FakeModel:
    model_id = "fake-rules-v1"

    def __init__(self, latency_s: float = 0.0):
        self.latency_s = latency_s

    def start(self, system: str, task: str, tools: list[ToolSpec]) -> _FakeSession:
        return _FakeSession(self.latency_s)


class FixedLatencyFakeModel(FakeModel):
    """FakeModel with a fixed delay per turn (default 1 s), for load tests."""

    def __init__(self, latency_s: float = 1.0):
        super().__init__(latency_s)
        self.model_id = f"fake-rules-v1+{latency_s:g}s"
