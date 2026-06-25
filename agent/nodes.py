"""LangGraph node implementations — one function per graph node."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from langchain_core.messages import HumanMessage, SystemMessage

from agent.state import AgentState, ApplicationEntry, EmailData
from agent import tools
from config.settings import settings


def _strip_html(html: str) -> str:
    text = re.sub(r"<[^>]+>", " ", html)
    return re.sub(r"\s+", " ", text).strip()


_NOREPLY_PATTERNS = ("noreply", "no-reply", "donotreply", "do-not-reply")


def _is_noreply(email_addr: str) -> bool:
    lower = email_addr.lower()
    return any(p in lower for p in _NOREPLY_PATTERNS)


def _parse_event_time(proposed: str) -> datetime | None:
    try:
        return datetime.fromisoformat(proposed.replace("Z", "+00:00"))
    except ValueError:
        return None



@lru_cache(maxsize=1)
def _llm():
    if settings.llm_provider == "anthropic":
        from langchain_anthropic import ChatAnthropic
        return ChatAnthropic(
            model=settings.anthropic_model,
            api_key=settings.anthropic_api_key,
            temperature=0,
        )
    from langchain_openai import ChatOpenAI
    return ChatOpenAI(
        model=settings.openai_model,
        api_key=settings.openai_api_key,
        temperature=0,
    )


# ---------------------------------------------------------------------------
# Node: fetch_emails
# ---------------------------------------------------------------------------

def fetch_emails(state: AgentState) -> dict:
    """Fetch today's inbox emails, skipping already-processed, own, and noreply senders."""
    print("[node] fetch_emails")
    raw = tools.list_emails(user_id=state["user_id"], n=2)
    seen = set(state.get("processed_ids", []))

    emails: list[EmailData] = []
    skipped_seen = skipped_noreply = 0

    for item in raw:
        email_id = item.get("id", "")
        if email_id in seen:
            skipped_seen += 1
            continue
        sender_email = (item.get("email_addresses") or {}).get("from", "").lower()
        if _is_noreply(sender_email):
            skipped_noreply += 1
            continue
        body = item.get("body", "")
        if not body:
            raw_html = item.get("html_body", "")
            body = _strip_html(raw_html) if raw_html else ""
        emails.append(
            EmailData(
                id=email_id,
                subject=item.get("subject", "(no subject)"),
                sender=item.get("from_", ""),
                sender_email=sender_email,
                body=body,
                received_at=item.get("date", item.get("received_at", "")),
            )
        )

    print(f"  fetched {len(emails)} new emails today "
          f"({skipped_seen} already processed, {skipped_noreply} noreply)")
    return {
        "emails": emails,
        "email_index": 0,
        "current_email": emails[0] if emails else None,
    }


# ---------------------------------------------------------------------------
# Node: classify_email
# ---------------------------------------------------------------------------

_CLASSIFY_SYSTEM = """\
You are classifying recruiter/job-search emails into exactly one of four categories:

  new_opportunity     — recruiter intro, job description, or unsolicited outreach
  interview_request   — request to schedule or confirm an interview (any round)
  follow_up_needed    — post-interview thank-you, awaiting decision, or status check
  noise               — spam, unsubscribe, irrelevant newsletter, internal company mail

Respond with a single JSON object with these keys:
  category     : one of the four values above
  company      : best-guess company name (empty string if unknown)
  role         : best-guess job title (empty string if unknown)
  recruiter    : recruiter full name (empty string if unknown)
  event_time   : ISO-8601 datetime string if the email proposes a specific interview
                 time, else empty string
  notes        : one-sentence summary of what the email says

Return ONLY valid JSON, no markdown fences.
"""


def classify_email(state: AgentState) -> dict:
    """LLM node — categorise the current email."""
    print("[node] classify_email")
    email = state["current_email"]
    if email is None:
        return {"email_classification": "noise"}

    llm = _llm()
    email_text = (
        f"Subject: {email['subject']}\n"
        f"From: {email['sender']} <{email['sender_email']}>\n"
        f"Date: {email['received_at']}\n\n"
        f"{email['body'][:2000]}"
    )
    messages = [
        SystemMessage(content=_CLASSIFY_SYSTEM),
        HumanMessage(content=email_text),
    ]
    response = llm.invoke(messages)
    try:
        content = response.content.strip()
        # Strip markdown code fences the LLM sometimes adds despite instructions
        if content.startswith("```"):
            content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.MULTILINE).strip()
        parsed = json.loads(content)
    except (json.JSONDecodeError, ValueError):
        parsed = {"category": "noise", "company": "", "role": "", "recruiter": "",
                  "event_time": "", "notes": ""}

    category = parsed.get("category", "noise")
    print(f"  classified as: {category} | company={parsed.get('company')} | role={parsed.get('role')}")

    return {
        "email_classification": category,
        "proposed_event_time": parsed.get("event_time") or None,
        "messages": [
            HumanMessage(
                content=f"[classify_email] {email['subject']} → {category}: {parsed.get('notes')}"
            )
        ],
        # stash parsed metadata on the email for downstream nodes
        "_classification_meta": parsed,
    }


# ---------------------------------------------------------------------------
# Node: check_calendar
# ---------------------------------------------------------------------------

def check_calendar(state: AgentState) -> dict:
    """Query Google Calendar around the proposed interview time."""
    print("[node] check_calendar")
    proposed = state.get("proposed_event_time")
    if not proposed:
        # No specific time proposed; assume no conflict so we can draft a request
        return {"has_conflict": False, "calendar_events": []}

    start_dt = _parse_event_time(proposed)
    if not start_dt:
        return {"has_conflict": False, "calendar_events": []}

    window_start = (start_dt - timedelta(hours=1)).isoformat()
    window_end = (start_dt + timedelta(hours=3)).isoformat()

    events = tools.list_calendar_events(
        user_id=state["user_id"],
        time_min=window_start,
        time_max=window_end,
    )
    # Only count events that have a real start datetime — skip all-day events,
    # phantom sync entries, and private placeholders (start={} or start.date only).
    real_events = [e for e in events if e.get("start", {}).get("dateTime")]
    has_conflict = bool(real_events)
    print(f"  conflict={has_conflict}, events_in_window={len(real_events)}/{len(events)}, window={window_start} → {window_end}")
    for e in real_events:
        print(f"    • {e.get('summary', '(no title)')} | {e.get('start', {}).get('dateTime')}")
    return {"has_conflict": has_conflict, "calendar_events": real_events}


# ---------------------------------------------------------------------------
# Node: create_event
# ---------------------------------------------------------------------------

def create_event(state: AgentState) -> dict:
    """Book the confirmed interview on Google Calendar."""
    print("[node] create_event")
    if state.get("skip_calendar"):
        print("  skipped (use --calendar to enable)")
        return {}

    email = state["current_email"]
    meta = state.get("_classification_meta", {})
    proposed = state.get("proposed_event_time", "")

    if not proposed:
        print("  no proposed time — skipping event creation")
        return {}

    start_dt = _parse_event_time(proposed)
    if not start_dt:
        return {}

    end_dt = start_dt + timedelta(hours=1)
    company = meta.get("company", "Unknown Company")
    role = meta.get("role", "Unknown Role")

    event = tools.create_calendar_event(
        user_id=state["user_id"],
        summary=f"Interview – {role} at {company}",
        start=start_dt.isoformat(),
        end=end_dt.isoformat(),
        description=f"Recruiter: {email['sender']} <{email['sender_email']}>\n\n{meta.get('notes', '')}",
    )
    print(f"  created event: {event}")
    return {
        "messages": [
            HumanMessage(content=f"[create_event] Interview booked at {proposed} for {role} @ {company}")
        ]
    }


# ---------------------------------------------------------------------------
# Node: log_to_sheet
# ---------------------------------------------------------------------------

def log_to_sheet(state: AgentState) -> dict:
    """Write a structured row to the Google Sheets tracker and attach notes."""
    print("[node] log_to_sheet")
    email = state["current_email"]
    meta = state.get("_classification_meta", {})
    category = state.get("email_classification", "")

    status_map = {
        "new_opportunity": "Applied",
        "interview_request": "Interviewing",
        "follow_up_needed": "Follow-up sent",
    }

    entry = ApplicationEntry(
        company=meta.get("company", "Unknown"),
        role=meta.get("role", "Unknown"),
        recruiter=meta.get("recruiter") or email["sender"],
        recruiter_email=email["sender_email"],
        applied_date=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        interview_date=state.get("proposed_event_time", "") or "",
        status=status_map.get(category, "Unknown"),
        notes=meta.get("notes", ""),
    )

    row_map: dict[str, int] = dict(state.get("row_map", {}))
    recruiter_email = entry["recruiter_email"]
    existing_row = row_map.get(recruiter_email)

    if existing_row:
        # Known recruiter — update status / notes / interview date in place
        result = tools.update_sheet_row(
            user_id=state["user_id"],
            spreadsheet_id=state["spreadsheet_id"],
            row=existing_row,
            interview_date=entry["interview_date"],
            status=entry["status"],
            notes=entry["notes"],
        )
        print(f"  updated: {entry['company']} / {entry['role']} / {entry['status']} (row {existing_row})")
        next_row = state.get("sheet_next_row", 2)
    else:
        # New recruiter — write full row and record its position
        current_row = state.get("sheet_next_row", 2)
        full_row = [
            entry["company"], entry["role"], entry["recruiter"], entry["recruiter_email"],
            entry["applied_date"], entry["interview_date"], entry["status"], entry["notes"],
        ]
        result = tools.write_sheet_row(
            user_id=state["user_id"],
            spreadsheet_id=state["spreadsheet_id"],
            values=full_row,
            row=current_row,
        )
        if result is not None:
            print(f"  logged: {entry['company']} / {entry['role']} / {entry['status']} (row {current_row})")
            row_map[recruiter_email] = current_row
        else:
            print(f"  sheet write failed for {entry['company']} / {entry['role']} — see error above")
        next_row = current_row + (1 if result is not None else 0)

    entries = list(state.get("application_entries", []))
    entries.append(entry)
    return {"application_entries": entries, "sheet_next_row": next_row, "row_map": row_map}


# ---------------------------------------------------------------------------
# Node: draft_followup
# ---------------------------------------------------------------------------

_FOLLOWUP_SYSTEM = """\
You are helping a job candidate write professional follow-up emails to recruiters.
Write a concise, warm, and specific email body (no subject line) given the context below.
Keep it under 150 words. Do not include placeholder text — write the final version.
"""


def draft_followup(state: AgentState) -> dict:
    """Generate a context-aware follow-up email and pause for human approval."""
    print("[node] draft_followup")
    if state.get("skip_draft"):
        print("  skipped (use --draft to enable)")
        return {"draft_followup": None, "awaiting_approval": False, "approved_to_send": False}

    email = state["current_email"]
    meta = state.get("_classification_meta", {})
    has_conflict = state.get("has_conflict", False)
    category = state.get("email_classification", "")

    if has_conflict and category == "interview_request":
        prompt = (
            f"I received an interview request from {email['sender']} at "
            f"{meta.get('company', 'the company')} for the {meta.get('role', 'role')} position. "
            f"The proposed time ({state.get('proposed_event_time', 'the proposed slot')}) "
            f"conflicts with another commitment. Draft a polite reply asking for an alternative time."
        )
    else:
        prompt = (
            f"I need to send a follow-up to {email['sender']} at {meta.get('company', 'the company')} "
            f"regarding the {meta.get('role', 'role')} position. "
            f"Context: {meta.get('notes', email['subject'])}. "
            f"Draft a professional follow-up email."
        )

    llm = _llm()
    messages = [
        SystemMessage(content=_FOLLOWUP_SYSTEM),
        HumanMessage(content=prompt),
    ]
    response = llm.invoke(messages)
    draft = response.content.strip()
    print(f"  draft ready ({len(draft)} chars) — awaiting human approval")

    return {
        "draft_followup": draft,
        "awaiting_approval": True,
        "approved_to_send": False,
    }


# ---------------------------------------------------------------------------
# Node: send_followup  (only runs after human approval)
# ---------------------------------------------------------------------------

def send_followup(state: AgentState) -> dict:
    """Send the approved draft via Gmail."""
    print("[node] send_followup")
    if not state.get("approved_to_send"):
        print("  not approved — skipping send")
        return {"awaiting_approval": False}

    email = state["current_email"]
    subject = f"Re: {email['subject']}"

    result = tools.send_email(
        user_id=state["user_id"],
        to=email["sender_email"],
        subject=subject,
        body=state["draft_followup"] or "",
    )
    print(f"  email sent: {result}")
    return {
        "awaiting_approval": False,
        "approved_to_send": False,
        "messages": [
            HumanMessage(content=f"[send_followup] Follow-up sent to {email['sender_email']}")
        ],
    }


# ---------------------------------------------------------------------------
# Node: advance_email — move to next email in queue
# ---------------------------------------------------------------------------

def advance_email(state: AgentState) -> dict:
    """Mark the current email as processed, then step to the next one."""
    current = state.get("current_email")
    processed = list(state.get("processed_ids", []))
    if current and current["id"] and current["id"] not in processed:
        processed.append(current["id"])

    index = state.get("email_index", 0) + 1
    emails = state.get("emails", [])
    next_email = emails[index] if index < len(emails) else None
    print(f"[node] advance_email → index {index}, remaining={len(emails) - index}")
    return {
        "email_index": index,
        "current_email": next_email,
        "processed_ids": processed,
        "email_classification": None,
        "proposed_event_time": None,
        "has_conflict": False,
        "skip_calendar": state.get("skip_calendar", True),
        "draft_followup": None,
        # skip_draft is a run-level flag set from --draft; preserve it across emails
        "skip_draft": state.get("skip_draft", True),
        "awaiting_approval": False,
        "approved_to_send": False,
        "_classification_meta": {},
    }
