"""Shared test setup.

Every external service (Groq, Linear) is faked. The autouse fixtures below make
an unmocked network call fail loudly instead of reaching a real API, and reset the
module-level caches so tests don't leak state into each other.
"""

from __future__ import annotations

import os

# Dummy keys, set before `app` is imported: config reads the environment at import
# time, and a developer's real `.env` must never be used by the test suite.
os.environ["GROQ_API_KEY"] = "test-groq-key"
os.environ["LINEAR_API_KEY"] = "test-linear-key"
os.environ["SESSION_SECRET"] = "test-session-secret"

import pytest  # noqa: E402

from app import extract, linear_client, store  # noqa: E402
from app.models import LinearTeam, LinearUser, LinearWorkspace  # noqa: E402


def _blocked(*_args, **_kwargs):
    raise AssertionError("unmocked network call in a test")


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    monkeypatch.setattr(linear_client.httpx, "post", _blocked)
    monkeypatch.setattr(extract, "Groq", _blocked)
    monkeypatch.setattr(extract, "_client", None)
    monkeypatch.setattr(linear_client, "_workspace_cache", None)
    store._store.clear()
    yield
    store._store.clear()


@pytest.fixture
def marcus() -> LinearUser:
    return LinearUser(
        id="user-marcus", name="Marcus Chen", displayName="marcus", email="marcus@acme.dev"
    )


@pytest.fixture
def priya() -> LinearUser:
    return LinearUser(
        id="user-priya", name="Priya Patel", displayName="priya", email="priya.p@acme.dev"
    )


@pytest.fixture
def workspace(marcus, priya) -> LinearWorkspace:
    return LinearWorkspace(
        teams=[LinearTeam(id="team-platform", name="Platform", key="PLT")],
        users=[marcus, priya],
    )
