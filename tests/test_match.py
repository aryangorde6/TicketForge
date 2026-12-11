"""Fuzzy assignee matching: transcript names -> Linear users."""

from __future__ import annotations

import pytest

from app.match import _levenshtein, match_assignee
from app.models import LinearUser


@pytest.mark.parametrize(
    ("a", "b", "distance"),
    [("kitten", "sitting", 3), ("", "abc", 3), ("abc", "", 3), ("same", "same", 0)],
)
def test_levenshtein(a, b, distance):
    assert _levenshtein(a, b) == distance


def test_first_name_matches_full_name(marcus, priya):
    match = match_assignee("marcus", [priya, marcus])

    assert match is not None
    assert match.user.id == "user-marcus"
    assert match.score == 1.0


def test_matching_ignores_case_and_whitespace(marcus, priya):
    match = match_assignee("  PRIYA ", [marcus, priya])

    assert match is not None
    assert match.user.id == "user-priya"


def test_tolerates_transcription_typos(marcus, priya):
    match = match_assignee("Marcos", [priya, marcus])

    assert match is not None
    assert match.user.id == "user-marcus"
    assert match.score == pytest.approx(5 / 6)


def test_last_name_hits_the_substring_floor(marcus, priya):
    match = match_assignee("Chen", [priya, marcus])

    assert match is not None
    assert match.user.id == "user-marcus"
    assert match.score == pytest.approx(0.85)


def test_exact_first_name_beats_a_longer_name_containing_it():
    sam = LinearUser(id="u-sam", name="Sam Ortiz", displayName="sam", email="sam@acme.dev")
    samantha = LinearUser(
        id="u-samantha", name="Samantha Reyes", displayName="samantha", email="sreyes@acme.dev"
    )

    assert match_assignee("Sam", [samantha, sam]).user.id == "u-sam"
    assert match_assignee("Samantha", [sam, samantha]).user.id == "u-samantha"


def test_matches_on_email_handle():
    user = LinearUser(id="u-1", name="Jordan Lee", displayName="J", email="jlee@acme.dev")

    match = match_assignee("jlee", [user])

    assert match is not None
    assert match.user.id == "u-1"


def test_unrelated_name_is_not_matched(marcus, priya):
    assert match_assignee("Zoltan", [marcus, priya]) is None


@pytest.mark.parametrize("hint", [None, ""])
def test_no_hint_means_no_match(hint, marcus):
    assert match_assignee(hint, [marcus]) is None


def test_no_users_means_no_match():
    assert match_assignee("marcus", []) is None
