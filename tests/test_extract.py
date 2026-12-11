"""LLM extraction: JSON clean-up, Pydantic validation, and the single retry."""

from __future__ import annotations

import json
import uuid
from datetime import date
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app import extract
from app.config import settings
from app.models import ExtractionRaw

TRANSCRIPT = (
    "Aryan: The payment gateway timeout is still happening. "
    "I'll dig into the Stripe logs and have a fix by end of week."
)


def make_item(**overrides) -> dict:
    item = {
        "title": "Investigate Stripe payment timeout",
        "description": "Gateway times out intermittently and blocks the launch.",
        "assignee_hint": "Aryan",
        "priority": "urgent",
        "due_date_hint": "by Friday",
        "confidence": 0.93,
        "source_quote": "I'll dig into the Stripe logs and have a fix by end of week.",
    }
    item.update(overrides)
    return item


def make_extraction(action_items=None, **overrides) -> dict:
    data = {
        "meeting_summary": "Standup about the payment gateway timeout.",
        "decisions": ["The timeout fix blocks the launch."],
        "action_items": [make_item()] if action_items is None else action_items,
        "manual_time_estimate_minutes": 4.6,
        "manual_time_reasoning": "1 item x ~3 min + 2 min overhead.",
    }
    data.update(overrides)
    return data


class FakeGroq:
    """Stands in for the Groq client: replays queued responses and records each call."""

    def __init__(self, responses):
        self._responses = list(responses)
        self.calls: list[dict] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        content = self._responses.pop(0)
        message = SimpleNamespace(content=content)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    def user_message(self, call_index: int) -> str:
        return self.calls[call_index]["messages"][1]["content"]


@pytest.fixture
def fake_groq(monkeypatch):
    def install(*responses: str) -> FakeGroq:
        fake = FakeGroq(responses)
        monkeypatch.setattr(extract, "_get_client", lambda: fake)
        return fake

    return install


# --- JSON clean-up ------------------------------------------------------------
@pytest.mark.parametrize(
    "raw",
    [
        '{"a": 1}',
        '```json\n{"a": 1}\n```',
        '```\n{"a": 1}\n```',
        'Here is the JSON you asked for:\n{"a": 1}\nHope that helps!',
        '   {"a": 1}   ',
    ],
)
def test_strip_code_fences_recovers_the_json_object(raw):
    assert json.loads(extract._strip_code_fences(raw)) == {"a": 1}


# --- happy path ---------------------------------------------------------------
def test_valid_response_is_parsed_on_the_first_call(fake_groq):
    fake = fake_groq(json.dumps(make_extraction()))

    result = extract.extract_action_items(TRANSCRIPT)

    assert len(fake.calls) == 1
    assert result.meeting_summary == "Standup about the payment gateway timeout."
    assert result.decisions == ["The timeout fix blocks the launch."]
    assert result.manual_time_estimate_minutes == 5  # 4.6 rounded to whole minutes
    [item] = result.action_items
    assert item.title == "Investigate Stripe payment timeout"
    assert item.priority == "urgent"
    assert item.confidence == 0.93
    assert item.source_quote in TRANSCRIPT
    assert item.quote_verified is True
    uuid.UUID(item.id)  # every item gets a fresh id


def test_quote_missing_from_the_transcript_is_flagged(fake_groq):
    invented = make_item(
        title="Rewrite the billing service",
        source_quote="Aryan: I'll also rewrite the billing service.",
        confidence=0.95,
    )
    fake_groq(json.dumps(make_extraction(action_items=[make_item(), invented])))

    real, made_up = extract.extract_action_items(TRANSCRIPT).action_items

    assert real.quote_verified is True
    assert made_up.quote_verified is False
    assert made_up.confidence == 0.95  # the model's score is kept; the flag is separate


def test_request_uses_json_mode_and_includes_the_transcript(fake_groq):
    fake = fake_groq(json.dumps(make_extraction()))

    extract.extract_action_items(TRANSCRIPT)

    call = fake.calls[0]
    assert call["model"] == settings.EXTRACT_MODEL
    assert call["response_format"] == {"type": "json_object"}
    assert call["messages"][0]["role"] == "system"
    assert date.today().isoformat() in call["messages"][0]["content"]
    assert TRANSCRIPT in fake.user_message(0)


def test_each_item_gets_a_unique_id(fake_groq):
    items = [make_item(title=f"Task {n}") for n in range(3)]
    fake_groq(json.dumps(make_extraction(action_items=items)))

    result = extract.extract_action_items(TRANSCRIPT)

    assert len({item.id for item in result.action_items}) == 3


def test_transcript_with_no_action_items_is_valid(fake_groq):
    fake_groq(json.dumps(make_extraction(action_items=[], decisions=[])))

    result = extract.extract_action_items(TRANSCRIPT)

    assert result.action_items == []


# --- retry --------------------------------------------------------------------
def test_schema_violation_triggers_exactly_one_retry(fake_groq):
    bad = make_extraction(action_items=[make_item(priority="critical")])
    fake = fake_groq(json.dumps(bad), json.dumps(make_extraction()))

    result = extract.extract_action_items(TRANSCRIPT)

    assert len(fake.calls) == 2
    retry_message = fake.user_message(1)
    assert retry_message.startswith("Your previous response failed schema validation")
    assert TRANSCRIPT in retry_message
    assert result.action_items[0].priority == "urgent"


def test_malformed_json_triggers_a_retry(fake_groq):
    fake = fake_groq("Sure! The action items are: fix Stripe.", json.dumps(make_extraction()))

    result = extract.extract_action_items(TRANSCRIPT)

    assert len(fake.calls) == 2
    assert len(result.action_items) == 1


def test_gives_up_after_the_retry_also_fails(fake_groq):
    bad = json.dumps(make_extraction(action_items=[make_item(confidence=1.7)]))
    fake = fake_groq(bad, bad)

    with pytest.raises(RuntimeError, match="failed after retry"):
        extract.extract_action_items(TRANSCRIPT)

    assert len(fake.calls) == 2  # no third attempt


def test_missing_api_key_fails_before_any_request(monkeypatch):
    monkeypatch.setattr(settings, "GROQ_API_KEY", None)

    with pytest.raises(RuntimeError, match="GROQ_API_KEY is not set"):
        extract.extract_action_items(TRANSCRIPT)


# --- schema -------------------------------------------------------------------
@pytest.mark.parametrize(
    "bad_fields",
    [
        {"priority": "critical"},
        {"priority": "High"},
        {"confidence": 1.5},
        {"confidence": -0.1},
        {"title": ""},
        {"source_quote": ""},
    ],
    ids=lambda fields: ",".join(f"{k}={v!r}" for k, v in fields.items()),
)
def test_schema_rejects_invalid_action_items(bad_fields):
    data = make_extraction(action_items=[make_item(**bad_fields)])

    with pytest.raises(ValidationError):
        ExtractionRaw.model_validate(data)


def test_schema_rejects_missing_source_quote():
    item = make_item()
    del item["source_quote"]

    with pytest.raises(ValidationError):
        ExtractionRaw.model_validate(make_extraction(action_items=[item]))


@pytest.mark.parametrize("minutes", [-1, 241])
def test_schema_rejects_implausible_time_estimates(minutes):
    with pytest.raises(ValidationError):
        ExtractionRaw.model_validate(make_extraction(manual_time_estimate_minutes=minutes))
