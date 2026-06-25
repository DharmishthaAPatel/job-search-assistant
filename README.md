# Job Search Assistant

An agentic job search assistant that monitors your Gmail for recruiter emails, classifies them, optionally books interviews on Google Calendar, tracks every opportunity in Google Sheets, and optionally drafts follow-up emails — pausing for your approval before sending anything.

## What it does

The agent runs as a single pipeline triggered on demand:

1. **Fetches** today's 2 most recent inbox emails from Gmail (filtered server-side by date and label)
2. **Classifies** each email into one of four categories via an LLM:
   - `new_opportunity` — recruiter intro or job description
   - `interview_request` — a request to schedule any interview round
   - `follow_up_needed` — status check, thank-you, or awaiting decision
   - `noise` — newsletters, spam, internal mail
3. **Books interviews** *(opt-in: `--calendar`)* — for `interview_request` emails with a proposed time, checks Google Calendar for conflicts. If clear, creates the event.
4. **Logs to Google Sheets** — every non-noise email gets a structured row: company, role, recruiter, status, interview date. Known recruiters are updated in place; new ones get a new row.
5. **Drafts follow-ups** *(opt-in: `--draft`)* — writes a context-aware reply (conflict reschedule, status check, or general follow-up).
6. **Human-in-the-loop** — shows you the draft and waits for `y / n / e(dit)` before sending.

### Graph

```
START → fetch_emails → classify_email
                            │
              ┌─────────────┼──────────────┐
              ▼             ▼              ▼
        check_calendar  log_to_sheet   advance_email
              │             │
        ┌─────┴─────┐       └──► draft_followup
        ▼           ▼                   │
   create_event  draft_followup    ✋ send_followup
        │                               │
        └──► log_to_sheet          advance_email
                  │
            advance_email ──────────────────► END
```

`send_followup` is an interrupt node — the graph pauses, shows the draft, and only resumes after you approve or skip.

## Setup

### Prerequisites

- Python 3.11+
- An [Arcade](https://arcade.dev) account and API key
- An Anthropic **or** OpenAI API key
- A Google account (Gmail + Calendar + Sheets)

### Install

```bash
git clone https://github.com/DharmishthaAPatel/job-search-assistant.git
cd job-search-assistant
python3 -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip3 install -r requirements.txt
cp .env.example .env
```

### Configure `.env`

```env
ARCADE_API_KEY=your_arcade_api_key

# LLM — choose one
LLM_PROVIDER=anthropic
ANTHROPIC_API_KEY=your_anthropic_api_key
ANTHROPIC_MODEL=claude-sonnet-4-6

# or
# LLM_PROVIDER=openai
# OPENAI_API_KEY=your_openai_api_key
# OPENAI_MODEL=gpt-4o

# Google Sheets — leave blank, agent creates one automatically
SPREADSHEET_ID=

# Your Google account email
USER_ID=you@gmail.com
```

> **Optional: set `SPREADSHEET_ID`** — if left blank, the agent creates its own spreadsheet on first run and saves the ID to `.agent_state.json`. If you want to use an existing sheet, set `SPREADSHEET_ID` to its ID — note that Arcade's `drive.file` scope can only access sheets the agent itself created, so manually-created sheets will prompt you with a Drive Picker.

### Authorize Google access (first run only)

```bash
python3 main.py --authorize
```

This opens **a single Google OAuth URL** covering all required scopes (Gmail, Calendar, Sheets) at once. Complete the consent flow in your browser, then return to the terminal. Arcade caches the token — you only need to do this once.

If `SPREADSHEET_ID` is not set, a new spreadsheet is created and its ID is saved to `.agent_state.json` during this step. If `SPREADSHEET_ID` is already set, you will be prompted with a Drive Picker to grant access to that sheet.

### Token expiry and re-authorization

If your Google token expires or you revoke access from [myaccount.google.com/permissions](https://myaccount.google.com/permissions), the agent detects it before starting and exits cleanly:

```
Google OAuth token has expired or was revoked. Re-run the authorization flow:

    python3 main.py --authorize
```

Re-running `--authorize` clears the stale token from Arcade and opens a fresh OAuth URL automatically — no manual cleanup needed.

## Running the agent

### Basic run — classify and log to Sheets only

```bash
python3 main.py
```

### With calendar event creation

```bash
python3 main.py --calendar
```

Creates a Google Calendar event when an `interview_request` email contains a proposed interview time.

### With follow-up draft emails

```bash
python3 main.py --draft
```

After logging each email, the agent drafts a follow-up reply and pauses for your approval:

```
──────────────────────────────────────────────────────────────
  DRAFT FOLLOW-UP — awaiting your approval
──────────────────────────────────────────────────────────────
  To     : alice@example.com
  Re     : Re: Senior ML Engineer opportunity
──────────────────────────────────────────────────────────────
Hi Alice, thank you for reaching out ...

Send this email? [y/n/e(dit)]:
```

- `y` — send as-is
- `n` — skip (email is not sent)
- `e` — open an inline editor, paste your version, confirm

### All features enabled

```bash
python3 main.py --calendar --draft
```

### Send test emails

Sends two real emails to your own inbox to exercise the full pipeline without waiting for real recruiter emails:

```bash
python3 main.py --test
```

Then immediately run:

```bash
python3 main.py --calendar --draft
```

The first email simulates a new opportunity, the second simulates an interview request with a specific datetime.

## Flags reference

| Flag | Default | Description |
|---|---|---|
| `--authorize` | — | Run OAuth consent flow for all Google services, then exit |
| `--calendar` | off | Create Google Calendar events for interview requests |
| `--draft` | off | Generate and review follow-up draft emails |
| `--test` | — | Send two synthetic emails to your inbox, then exit |

## State persistence

Between runs, the agent saves state to `.agent_state.json`:

| Field | Purpose |
|---|---|
| `spreadsheet_id` | ID of the agent-created Google Sheet |
| `sheet_next_row` | Next row to write (avoids overwriting existing rows) |
| `processed_ids` | Gmail message IDs already handled (skipped on re-run) |
| `row_map` | Maps recruiter email → sheet row for in-place updates |

Delete `.agent_state.json` to start fresh (a new spreadsheet will be created).

## External resources

| Resource | Role |
|---|---|
| [Arcade](https://arcade.dev) | Gmail, Google Calendar, and Google Sheets tool integrations with OAuth handling. All Google API calls go through Arcade. |
| [LangGraph](https://github.com/langchain-ai/langgraph) | State machine framework for the agent loop. Manages checkpointing and the human-in-the-loop interrupt. |
| [Claude Sonnet 4.6](https://anthropic.com) | LLM for email classification and follow-up draft generation. Configurable to OpenAI GPT-4o via `LLM_PROVIDER=openai`. |

## Feature suggestions for Arcade

**Token validity check**

`client.tools.authorize()` currently returns `status: "completed"` even when the underlying Google token has expired or been revoked. It would be nice to have a way to distinguish whether a token is still valid or expired, without needing to make a live API call to find out. Currently the only signal is a `RefreshError` surfaced in a tool execution response.

**Token lifecycle webhooks**

There is no way to know when a user's token expires or gets revoked without polling. If Arcade could POST to a registered webhook URL on token lifecycle events, `token.expired`, `token.revoked`, `token.refreshed`, apps could react immediately, re-auth, pause scheduled jobs, or flag the user in their own system. Without it, the only detection path is a failed tool call, which means something already broke before the app knew about it.

