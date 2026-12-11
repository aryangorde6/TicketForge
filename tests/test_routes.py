"""End-to-end through the FastAPI app: extract -> review -> push, plus the JSON API.

The LLM and Linear are faked at the boundary `app.main` calls into, so these tests
exercise the real routing, session cookie, assignee matching, form parsing and
templates.
"""

from __future__ import annotations

import base64
from types import SimpleNamespace

import groq
import pytest
from fastapi.testclient import TestClient

from app import main, store
from app.config import settings
from app.linear_client import LinearError
from app.models import ActionItem, ExtractionResult, PushResult

TRANSCRIPT = (
    "Marcus: I'll take the OAuth2 migration next sprint.\n"
    "Priya: Someone should refresh the docs eventually."
)


def extraction() -> ExtractionResult:
    return ExtractionResult(
        meeting_summary="Planning sync for the OAuth2 migration.",
        decisions=["Deprecate the v1 auth flow."],
        manual_time_estimate_minutes=6,
        manual_time_reasoning="2 items x ~2 min + 2 min overhead.",
        action_items=[
            ActionItem(
                id="item-oauth",
                title="Migrate auth to OAuth2",
                description="Move login off the legacy session tokens.",
                assignee_hint="marcus",
                priority="high",
                due_date_hint="2026-06-01",
                confidence=0.92,
                source_quote="I'll take the OAuth2 migration next sprint.",
                quote_verified=True,
            ),
            ActionItem(
                id="item-docs",
                title="Update the auth docs",
                description="Someone should refresh the docs eventually.",
                assignee_hint=None,
                priority="low",
                due_date_hint=None,
                confidence=0.6,
                source_quote="Someone should refresh the docs eventually.",
                quote_verified=True,
            ),
        ],
    )


@pytest.fixture
def client():
    return TestClient(main.app)


@pytest.fixture
def pushed(monkeypatch):
    """Records what the push route hands to Linear."""
    calls: list[dict] = []

    def fake_create_issues(items, default_team_id):
        calls.append({"items": items, "team_id": default_team_id})
        return [
            PushResult(
                id=f"issue-{n}",
                identifier=f"PLT-{100 + n}",
                title=item.title,
                url=f"https://linear.app/acme/issue/PLT-{100 + n}",
            )
            for n, item in enumerate(items)
        ]

    monkeypatch.setattr(main, "create_issues", fake_create_issues)
    return calls


@pytest.fixture
def extracted(client, monkeypatch, workspace):
    """Runs a successful POST /extract and returns the stored hand-off payload."""
    monkeypatch.setattr(main, "extract_action_items", lambda transcript: extraction())
    monkeypatch.setattr(main, "get_workspace", lambda: workspace)

    response = client.post("/extract", data={"transcript": TRANSCRIPT}, follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/review"
    [(payload, _ts)] = store._store.values()
    return payload


def review_form(payload, **overrides) -> dict:
    """The form the review page submits, one value per item for each field."""
    form = {
        "id": [it.id for it in payload.items],
        "title": [it.title for it in payload.items],
        "assignee": [it.assignee_user_id or "" for it in payload.items],
        "priority": [it.priority for it in payload.items],
        "due": [it.due_date_hint or "" for it in payload.items],
        "description": [it.description for it in payload.items],
        "source_quote": [it.source_quote for it in payload.items],
        "confidence": [str(it.confidence) for it in payload.items],
        "destination": "linear",
    }
    form.update(overrides)
    return form


# --- pages --------------------------------------------------------------------
@pytest.mark.parametrize("path", ["/", "/extract", "/review"])
def test_pages_render(client, path):
    assert client.get(path).status_code == 200


def test_sample_transcript_is_prefilled(client):
    response = client.get("/extract?sample=1")

    assert "payment gateway timeout" in response.text


# --- extract ------------------------------------------------------------------
def test_empty_transcript_is_rejected(client):
    response = client.post("/extract", data={"transcript": "   "})

    assert response.status_code == 400
    assert "Paste a transcript first." in response.text


def test_oversized_transcript_is_rejected(client, monkeypatch):
    monkeypatch.setattr(main, "extract_action_items", pytest.fail)

    response = client.post("/extract", data={"transcript": "x" * (main.MAX_TRANSCRIPT_CHARS + 1)})

    assert response.status_code == 400
    assert "transcript too long" in response.text


def test_extraction_failure_is_shown_to_the_user(client, monkeypatch):
    def boom(transcript):
        raise RuntimeError("Groq extraction failed after retry.")

    monkeypatch.setattr(main, "extract_action_items", boom)

    response = client.post("/extract", data={"transcript": TRANSCRIPT})

    assert response.status_code == 500
    assert "Groq extraction failed after retry." in response.text


def test_extract_matches_assignees_and_sets_the_team(extracted):
    oauth, docs = extracted.items

    assert oauth.assignee_user_id == "user-marcus"  # "marcus" -> Marcus Chen
    assert oauth.match_score == 1.0
    assert docs.assignee_user_id is None
    assert {it.team_id for it in extracted.items} == {"team-platform"}
    assert extracted.default_team_id == "team-platform"
    assert extracted.transcript == TRANSCRIPT


def test_review_page_shows_the_extraction(client, extracted):
    page = client.get("/review").text

    assert "Planning sync for the OAuth2 migration." in page
    assert "Migrate auth to OAuth2" in page
    assert "Update the auth docs" in page
    assert "Deprecate the v1 auth flow." in page


def test_review_page_flags_quotes_missing_from_the_transcript(client, monkeypatch, workspace):
    result = extraction()
    invented = result.action_items[0].model_copy(
        update={"id": "item-billing", "title": "Rewrite billing", "quote_verified": False}
    )
    result.action_items = [result.action_items[0], invented]
    monkeypatch.setattr(main, "extract_action_items", lambda transcript: result)
    monkeypatch.setattr(main, "get_workspace", lambda: workspace)

    page = client.post("/extract", data={"transcript": TRANSCRIPT}).text

    assert page.count("Quote not found in transcript") == 1
    assert "1 needs review" in page  # high confidence, but the quote can't be backed up


def test_extract_still_works_when_linear_is_unreachable(client, monkeypatch):
    def linear_down():
        raise LinearError("Linear API error: unreachable")

    monkeypatch.setattr(main, "extract_action_items", lambda transcript: extraction())
    monkeypatch.setattr(main, "get_workspace", linear_down)

    response = client.post("/extract", data={"transcript": TRANSCRIPT}, follow_redirects=False)

    assert response.status_code == 303
    [(payload, _ts)] = store._store.values()
    assert payload.teams == []
    assert all(it.assignee_user_id is None for it in payload.items)


def test_unsigned_session_cookie_is_ignored(client, extracted):
    [token] = store._store  # a real token, but without the server's signature
    client.cookies.clear()
    client.cookies.set(main.COOKIE_NAME, token)

    page = client.get("/review").text

    assert "Migrate auth to OAuth2" not in page


# --- push ---------------------------------------------------------------------
def test_push_sends_the_reviewed_items_to_linear(client, extracted, pushed):
    form = review_form(extracted, title=["Migrate auth to OAuth2 (edited)", "Update the auth docs"])

    response = client.post("/push", data=form)

    assert response.status_code == 200
    [call] = pushed
    assert call["team_id"] == "team-platform"
    oauth, docs = call["items"]
    assert oauth.title == "Migrate auth to OAuth2 (edited)"  # reviewer edits are kept
    assert oauth.assignee_user_id == "user-marcus"
    assert oauth.priority == "high"
    assert oauth.due_date_hint == "2026-06-01"
    assert oauth.confidence == 0.92
    assert docs.assignee_user_id is None
    assert docs.due_date_hint is None
    assert "PLT-100" in response.text and "PLT-101" in response.text


def test_push_rechecks_quotes_against_the_transcript(client, extracted, pushed):
    form = review_form(
        extracted,
        source_quote=["I'll take the OAuth2 migration next sprint.", "Priya: I'll rewrite billing."],
    )

    client.post("/push", data=form)

    oauth, docs = pushed[0]["items"]
    assert oauth.quote_verified is True
    assert docs.quote_verified is False  # the hidden field was edited; it's not trusted


def test_push_clears_the_session(client, extracted, pushed):
    client.post("/push", data=review_form(extracted))

    assert store._store == {}
    response = client.post("/push", data=review_form(extracted), follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/extract"


def test_unknown_priority_falls_back_to_medium(client, extracted, pushed):
    client.post("/push", data=review_form(extracted, priority=["p0", "low"]))

    assert [it.priority for it in pushed[0]["items"]] == ["medium", "low"]


def test_unconfigured_destination_is_refused(client, extracted, pushed):
    response = client.post("/push", data=review_form(extracted, destination="github"))

    assert response.status_code == 400
    assert "github is not configured yet." in response.text
    assert pushed == []


def test_linear_failure_keeps_the_review_open(client, extracted, monkeypatch):
    def linear_rejects(items, default_team_id):
        raise LinearError("Linear API error: Team not found")

    monkeypatch.setattr(main, "create_issues", linear_rejects)

    response = client.post("/push", data=review_form(extracted))

    assert response.status_code == 500
    assert "Team not found" in response.text
    assert len(store._store) == 1  # the user can fix and retry


def test_push_without_a_session_redirects_to_extract(client, pushed):
    response = client.post("/push", data={"id": ["x"]}, follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/extract"
    assert pushed == []


# --- JSON API -----------------------------------------------------------------
def test_config_reports_which_destinations_are_wired(client, monkeypatch):
    assert client.get("/api/config").json() == {
        "destinations": {"linear": True, "github": False, "notion": False}
    }

    monkeypatch.setattr(settings, "LINEAR_API_KEY", None)
    assert client.get("/api/config").json()["destinations"]["linear"] is False


def test_transcribe_requires_audio(client):
    response = client.post("/api/transcribe", json={})

    assert response.status_code == 400
    assert response.json() == {"error": "Audio data required"}


def test_transcribe_requires_a_groq_key(client, monkeypatch):
    monkeypatch.setattr(settings, "GROQ_API_KEY", None)

    response = client.post("/api/transcribe", json={"audio": "AAAA"})

    assert response.status_code == 500
    assert response.json() == {"error": "GROQ_API_KEY not set"}


def test_transcribe_sends_audio_to_whisper(client, monkeypatch):
    requests: list[dict] = []

    class FakeGroq:
        def __init__(self, api_key):
            self.audio = SimpleNamespace(transcriptions=SimpleNamespace(create=self._create))

        def _create(self, **kwargs):
            requests.append(kwargs)
            return SimpleNamespace(text="Marcus will take the OAuth2 migration.", duration=3.2)

    monkeypatch.setattr(groq, "Groq", FakeGroq)
    audio = b"\x1aE\xdf\xa3 fake webm bytes"

    response = client.post(
        "/api/transcribe",
        json={"audio": base64.b64encode(audio).decode(), "mimeType": "audio/webm;codecs=opus"},
    )

    assert response.status_code == 200
    assert response.json() == {"text": "Marcus will take the OAuth2 migration.", "duration": 3.2}
    [sent] = requests
    assert sent["file"] == ("recording.webm", audio)
    assert sent["model"] == settings.TRANSCRIBE_MODEL
