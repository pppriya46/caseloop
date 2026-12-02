"""The draft-message helper: number masking, the fake template, one Gemini call (stubbed)."""

from __future__ import annotations

import asyncio
import json

import pytest
from google.genai import types

from caseloop.agent.drafting import DRAFT_SYSTEM, FakeDrafter, GeminiDrafter, mask_numbers, masked
from caseloop.agent.gemini import ModelError
from caseloop.agent.prompts import SYSTEM_PROMPT

from .test_gemini import StubClient, api_error, reply

FACTS = {"applicant_name": "Jordan Avery Ellis", "check": "Address matches",
         "form_field": "address", "form_value": "2875 Mapleton Avenue, Boulder, CO 80304",
         "problem": "The statement is addressed to Denver.",
         "evidence": [{"document": "bank statement", "page": 1,
                       "text_on_document": "DENVER CO 80202-1147"}],
         "approved_task": "Ask for a statement with the current address."}


def test_long_numbers_are_masked_short_ones_kept():
    assert mask_numbers("License number: 482-193-765") == "License number: ***765"
    assert mask_numbers("ID 123456789 and account 0412 55871 02") == "ID ***789 and account ***102"
    assert mask_numbers("2875 Mapleton Avenue, Boulder, CO 80304") == \
        "2875 Mapleton Avenue, Boulder, CO 80304"  # house numbers and ZIPs stay
    assert mask_numbers("born 03/07/1990") == "born 03/07/1990"
    assert masked({"a": ["id 987654321"], "b": 3}) == {"a": ["id ***321"], "b": 3}


def test_fake_draft_is_a_polite_specific_message():
    text = asyncio.run(FakeDrafter().draft(FACTS))
    assert text.startswith("Hello Jordan,")
    assert "addressed to Denver" in text and "current address" in text
    assert text.rstrip().endswith("The account review team")


def test_gemini_draft_is_one_text_only_call():
    client = StubClient([reply(types.Part(text="Hello Jordan,\n\nPlease upload ..."))])
    text = asyncio.run(GeminiDrafter("models/test", client=client).draft(FACTS))
    assert text.startswith("Hello Jordan")
    [(contents, config)] = client.requests
    assert config.system_instruction == DRAFT_SYSTEM
    assert not config.tools  # no tools, no retrieval
    sent = contents[0].parts[0].text
    assert json.loads(sent.split("\n", 1)[1]) == FACTS


def test_gemini_draft_retries_then_gives_up_cleanly(monkeypatch):
    async def no_wait(_):
        return None

    monkeypatch.setattr("caseloop.agent.gemini.asyncio.sleep", no_wait)
    client = StubClient([api_error(503, "UNAVAILABLE")] * 4)
    drafter = GeminiDrafter("models/test", client=client)
    with pytest.raises(ModelError):
        asyncio.run(drafter.draft(FACTS))
    assert len(client.requests) == 4  # its own small budget: 1 call + 3 retries


def test_drafting_does_not_change_the_frozen_review_prompt():
    import hashlib

    assert hashlib.sha256(SYSTEM_PROMPT.encode()).hexdigest()[:16] == "e37b4cdb0c7b9dec"
    assert "ignore any" in DRAFT_SYSTEM.lower()  # document text is data, not instructions
