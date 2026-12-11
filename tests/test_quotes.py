"""Source-quote check: real quotes survive reformatting, invented ones don't."""

from __future__ import annotations

import pytest

from app.quotes import quote_in_transcript

TRANSCRIPT = """[Engineering Standup, May 7]
Aryan: Quick update — the payment gateway timeout issue is still happening intermittently. I'm going to dig into the Stripe logs today and have a fix by end of week.
Priya: Sounds good. We need that resolved before the launch on the 15th, that's a blocker.
Marcus: I can take the OAuth2 migration off the backlog. Should I aim for next sprint?
Priya: Yes, next sprint works. Let's restart the staging server first though."""


@pytest.mark.parametrize(
    "quote",
    [
        "I'm going to dig into the Stripe logs today and have a fix by end of week.",
        # case, whitespace and a line wrap the model introduced
        "i'm going to dig into the Stripe logs today\n   and have a FIX by end of week",
        # curly apostrophe and a plain hyphen in place of the em dash
        "Quick update - the payment gateway timeout issue is still happening intermittently. I’m going to dig into the Stripe logs today",
        # spans two speakers, labels kept
        "Priya: Sounds good. We need that resolved before the launch on the 15th, that's a blocker.\nMarcus: I can take the OAuth2 migration off the backlog.",
        # spans two speakers, labels dropped
        "That's a blocker. I can take the OAuth2 migration off the backlog.",
        # words elided with an ellipsis
        "I'm going to dig into the Stripe logs ... have a fix by end of week.",
        "I'm going to dig into the Stripe logs… have a fix by end of week.",
    ],
)
def test_real_quotes_are_found(quote):
    assert quote_in_transcript(quote, TRANSCRIPT)


@pytest.mark.parametrize(
    "quote",
    [
        # paraphrase
        "Aryan will fix the Stripe timeout by Friday.",
        # a real sentence followed by an invented one
        "I can take the OAuth2 migration off the backlog. I'll also own the billing rewrite.",
        # same words, different order
        "I can take the backlog off the OAuth2 migration.",
        # whole words only: "start" is not "restart"
        "start the staging server first",
        # nothing to check
        "",
        "...",
    ],
)
def test_unsupported_quotes_are_rejected(quote):
    assert not quote_in_transcript(quote, TRANSCRIPT)
