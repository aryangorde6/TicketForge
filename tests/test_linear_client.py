"""Linear GraphQL client: the issue payload we send and how API errors surface."""

from __future__ import annotations

import time

import httpx
import pytest

from app import linear_client
from app.config import settings
from app.linear_client import LinearError, create_issues, get_workspace
from app.models import ReviewItem


class FakeLinear:
    """Replaces `httpx.post`: records each request and replays queued responses."""

    def __init__(self, *responses):
        self._responses = list(responses)
        self.requests: list[dict] = []

    def __call__(self, url, *, headers, json, timeout):
        self.requests.append({"url": url, "headers": headers, "json": json})
        status, body = self._responses.pop(0)
        return httpx.Response(status, json=body, request=httpx.Request("POST", url))

    def issue_input(self, index: int = 0) -> dict:
        return self.requests[index]["json"]["variables"]["input"]


def created(identifier="PLT-101", title="Investigate Stripe payment timeout"):
    issue = {
        "id": f"issue-{identifier}",
        "identifier": identifier,
        "title": title,
        "url": f"https://linear.app/acme/issue/{identifier}",
    }
    return 200, {"data": {"issueCreate": {"success": True, "issue": issue}}}


def review_item(**overrides) -> ReviewItem:
    fields = {
        "id": "item-1",
        "title": "Investigate Stripe payment timeout",
        "description": "Gateway times out intermittently.",
        "assignee_hint": "Aryan",
        "priority": "urgent",
        "due_date_hint": None,
        "confidence": 0.93,
        "source_quote": "I'll dig into the Stripe logs today.",
        "quote_verified": True,
        "assignee_user_id": None,
        "team_id": None,
    }
    fields.update(overrides)
    return ReviewItem(**fields)


@pytest.fixture
def fake_linear(monkeypatch):
    def install(*responses) -> FakeLinear:
        fake = FakeLinear(*responses)
        monkeypatch.setattr(linear_client.httpx, "post", fake)
        return fake

    return install


# --- create_issues ------------------------------------------------------------
def test_create_issue_sends_the_expected_payload(fake_linear):
    fake = fake_linear(created())
    item = review_item(
        assignee_user_id="user-aryan", due_date_hint="2026-05-15", team_id="team-payments"
    )

    [result] = create_issues([item], default_team_id="team-platform")

    request = fake.requests[0]
    assert request["url"] == "https://api.linear.app/graphql"
    assert request["headers"]["Authorization"] == "test-linear-key"
    assert "issueCreate" in request["json"]["query"]
    sent = fake.issue_input()
    assert sent["teamId"] == "team-payments"  # the item's own team wins
    assert sent["title"] == "Investigate Stripe payment timeout"
    assert sent["priority"] == 1
    assert sent["assigneeId"] == "user-aryan"
    assert sent["dueDate"] == "2026-05-15"
    assert result.identifier == "PLT-101"
    assert result.url == "https://linear.app/acme/issue/PLT-101"


@pytest.mark.parametrize(
    ("priority", "linear_priority"), [("urgent", 1), ("high", 2), ("medium", 3), ("low", 4)]
)
def test_priority_maps_to_linear_scale(fake_linear, priority, linear_priority):
    fake = fake_linear(created())

    create_issues([review_item(priority=priority)], default_team_id="team-platform")

    assert fake.issue_input()["priority"] == linear_priority


def test_optional_fields_are_omitted_when_unknown(fake_linear):
    fake = fake_linear(created())

    create_issues([review_item(due_date_hint="by Friday")], default_team_id="team-platform")

    sent = fake.issue_input()
    assert sent["teamId"] == "team-platform"  # falls back to the default team
    assert "assigneeId" not in sent
    assert "dueDate" not in sent  # relative phrases are not sent as dates...
    assert "**Due:** by Friday" in sent["description"]  # ...but are kept in the text


def test_description_carries_source_quote_and_confidence(fake_linear):
    fake = fake_linear(created())
    item = review_item(source_quote="Line one.\nLine two.", confidence=0.876)

    create_issues([item], default_team_id="team-platform")

    description = fake.issue_input()["description"]
    assert description.startswith("Gateway times out intermittently.")
    assert "> Line one.\n> Line two." in description
    assert "confidence 88%" in description
    assert "**Source from transcript:**" in description


def test_unverified_quote_is_not_presented_as_a_transcript_source(fake_linear):
    fake = fake_linear(created())

    create_issues([review_item(quote_verified=False)], default_team_id="team-platform")

    description = fake.issue_input()["description"]
    assert "Source from transcript" not in description
    assert "not found in the transcript" in description


def test_creates_one_issue_per_item(fake_linear):
    fake = fake_linear(created("PLT-1", "First"), created("PLT-2", "Second"))
    items = [review_item(id="a", title="First"), review_item(id="b", title="Second")]

    results = create_issues(items, default_team_id="team-platform")

    assert [r.identifier for r in results] == ["PLT-1", "PLT-2"]
    assert len(fake.requests) == 2


# --- errors -------------------------------------------------------------------
def test_graphql_errors_raise_linear_error(fake_linear):
    fake_linear((200, {"errors": [{"message": "Team not found"}], "data": None}))

    with pytest.raises(LinearError, match="Team not found"):
        create_issues([review_item()], default_team_id="team-missing")


def test_http_errors_are_raised(fake_linear):
    fake_linear((401, {"error": "unauthorized"}))

    with pytest.raises(httpx.HTTPStatusError):
        create_issues([review_item()], default_team_id="team-platform")


def test_missing_api_key_fails_before_any_request(fake_linear, monkeypatch):
    fake = fake_linear()
    monkeypatch.setattr(settings, "LINEAR_API_KEY", None)

    with pytest.raises(LinearError, match="LINEAR_API_KEY is not set"):
        create_issues([review_item()], default_team_id="team-platform")

    assert fake.requests == []


# --- workspace ----------------------------------------------------------------
WORKSPACE_RESPONSE = (
    200,
    {
        "data": {
            "teams": {"nodes": [{"id": "team-platform", "name": "Platform", "key": "PLT"}]},
            "users": {
                "nodes": [
                    {
                        "id": "user-marcus",
                        "name": "Marcus Chen",
                        "displayName": "marcus",
                        "email": "marcus@acme.dev",
                        "active": True,
                    },
                    {
                        "id": "user-gone",
                        "name": "Former Employee",
                        "displayName": "former",
                        "email": "former@acme.dev",
                        "active": False,
                    },
                ]
            },
        }
    },
)


def test_workspace_drops_deactivated_users(fake_linear):
    fake_linear(WORKSPACE_RESPONSE)

    workspace = get_workspace()

    assert [t.key for t in workspace.teams] == ["PLT"]
    assert [u.id for u in workspace.users] == ["user-marcus"]


def test_workspace_is_cached_for_five_minutes(fake_linear):
    fake = fake_linear(WORKSPACE_RESPONSE, WORKSPACE_RESPONSE)

    first = get_workspace()
    assert get_workspace() is first
    assert len(fake.requests) == 1

    # Age the cache past its TTL: the next call goes back to Linear.
    linear_client._workspace_cache = (first, time.time() - 301)
    get_workspace()
    assert len(fake.requests) == 2
