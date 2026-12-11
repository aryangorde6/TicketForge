"""Check that a model-supplied source quote really comes from the transcript.

The extraction prompt asks for verbatim quotes, but nothing forces the model to
comply. A quote that can't be found in the transcript is the clearest sign of a
paraphrased or invented action item, so those items are flagged for review.

Matching tolerates the formatting a model changes without changing the words:
case, whitespace and line breaks, punctuation (curly quotes, dashes), and "..."
elisions. Each sentence of the quote must still appear word for word.
"""

from __future__ import annotations

import re

# Sentence ends, line breaks and elisions split a quote into fragments that are
# checked independently, so a quote may skip speaker labels or elide words.
_FRAGMENT_BREAK = re.compile(r"(?:\.\.\.|…|[.!?\n])+")
_NON_WORD = re.compile(r"\W+")


def _words(text: str) -> str:
    return " ".join(_NON_WORD.sub(" ", text.lower()).split())


def quote_in_transcript(quote: str, transcript: str) -> bool:
    """True if every sentence of `quote` appears, as whole words, in `transcript`."""
    haystack = f" {_words(transcript)} "
    fragments = [_words(part) for part in _FRAGMENT_BREAK.split(quote)]
    fragments = [f for f in fragments if f]
    if not fragments:
        return False
    return all(f" {fragment} " in haystack for fragment in fragments)
