# TicketForge

[![tests](https://github.com/aryangorde6/TicketForge/actions/workflows/tests.yml/badge.svg)](https://github.com/aryangorde6/TicketForge/actions/workflows/tests.yml)

Convert meeting transcripts into properly-structured Linear tickets in seconds.

Built with **Python end to end** — a [FastAPI](https://fastapi.tiangolo.com/)
backend and server-rendered [Jinja2](https://jinja.palletsprojects.com/) frontend.
No TypeScript, no Node.

## What it does

Engineering managers spend 4–6 hours per week converting meeting notes into tickets.
For a 20-person team, that's $130K/year in lost capacity. TicketForge fixes this:

1. **Paste or record** a meeting transcript
2. **AI extracts** action items with confidence scores, source quotes, and assignee matches
3. **Review and edit** in a clean human-in-the-loop UI
4. **Push to Linear**

## Differentiators

- **Confidence scoring** — every extraction comes with a 0–1 score so humans review what needs review, not everything
- **Source quotes** — every ticket carries the transcript line it came from, and each quote is checked against the transcript: one the model can't back up is flagged for review instead of being passed off as a source
- **Smart assignee matching** — Levenshtein + first-name boost matches "marcus" to "Marcus Chen", and still catches transcription typos like "Marcos" (83% similarity)
- **Voice → tickets** — record a meeting and Whisper transcribes it in seconds

## Stack

- **FastAPI** + **Jinja2** (server-rendered HTML) + plain CSS / vanilla JS
- **Pydantic** for structured-output validation with retry
- **Groq** (Llama 3.3 70B + Whisper Large V3 Turbo) for extraction and transcription
- **Linear** via its GraphQL API (`httpx`)

## Local setup

Python 3.11+ recommended (developed on 3.14).

```bash
# 1. Virtual environment
python3 -m venv .venv
source .venv/bin/activate
# If `python -m venv` can't bootstrap pip on your system (Debian/Ubuntu):
#   python3 -m venv .venv --without-pip
#   curl -sS https://bootstrap.pypa.io/get-pip.py | .venv/bin/python

# 2. Dependencies
pip install -r requirements.txt

# 3. Environment
cp .env.example .env
#   fill in GROQ_API_KEY (required for extract/transcribe)
#   and LINEAR_API_KEY (required to push)

# 4. Run
python run.py                    # http://127.0.0.1:8000
# or: uvicorn app.main:app --reload
```

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

The suite runs offline: Groq and Linear are faked at the network boundary, and an
unmocked call fails the test instead of reaching a real API. It covers:

- **Extraction** (`tests/test_extract.py`): code-fence / prose clean-up, Pydantic
  schema rejection (bad enums, out-of-range confidence, missing source quotes),
  and the retry: exactly one retry with a stricter prompt, then a hard failure
- **Quote check** (`tests/test_quotes.py`): quotes survive reformatting (case,
  punctuation, speaker labels, elisions) but paraphrased or invented ones are caught
- **Assignee matching** (`tests/test_match.py`): first-name, typo, last-name and
  email-handle matches, ranking between similar names, the 0.55 cut-off
- **Linear client** (`tests/test_linear_client.py`): the `issueCreate` payload
  (priority mapping, ISO vs relative due dates, quoted source in the description),
  GraphQL and HTTP errors, inactive-user filtering, the 5-minute workspace cache
- **Routes** (`tests/test_routes.py`): extract → review → push through FastAPI,
  signed-cookie sessions, reviewer edits reaching Linear, failure paths, and the
  Whisper transcription endpoint

CI runs the suite on Python 3.11 and 3.13 for every push and pull request.

## Environment variables

| Variable           | Required        | Purpose                                 |
| ------------------ | --------------- | --------------------------------------- |
| `GROQ_API_KEY`     | yes             | Extraction + transcription              |
| `LINEAR_API_KEY`   | to push tickets | Fetch workspace, create issues          |
| `EXTRACT_MODEL`    | no              | default `llama-3.3-70b-versatile`       |
| `TRANSCRIBE_MODEL` | no              | default `whisper-large-v3-turbo`        |
| `SESSION_SECRET`   | prod            | signs the extract→review session cookie |

## Project layout

```
app/         FastAPI app, routes, extraction, quote check, matching, Linear client, models
templates/   Jinja2 pages (index, extract, review, success)
static/      CSS + vanilla JS
public/      favicon / OG assets
tests/       pytest suite (offline; Groq + Linear faked)
run.py       dev entrypoint
```

## Roadmap

Core pipeline (extract → review → push to Linear + transcription) is implemented.
Not yet ported: GitHub / Notion destinations, the Slack bot, the stalled-commitments
tracker, and the MCP server.

## License

MIT
