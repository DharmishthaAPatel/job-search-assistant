from __future__ import annotations

from typing import Annotated, Any, Literal, Optional
from langgraph.graph.message import add_messages
from typing_extensions import TypedDict


class EmailData(TypedDict):
    id: str
    subject: str
    sender: str
    sender_email: str
    body: str
    received_at: str


class ApplicationEntry(TypedDict):
    company: str
    role: str
    recruiter: str
    recruiter_email: str
    applied_date: Optional[str]
    interview_date: Optional[str]
    status: str
    notes: str


EmailClassification = Literal["new_opportunity", "interview_request", "follow_up_needed", "noise"]


class AgentState(TypedDict):
    messages: Annotated[list, add_messages]

    # email pipeline
    emails: list[EmailData]
    email_index: int                              # which email we're currently processing
    current_email: Optional[EmailData]
    email_classification: Optional[EmailClassification]

    # calendar
    calendar_events: list[dict[str, Any]]
    has_conflict: bool
    proposed_event_time: Optional[str]  # ISO-8601 start time from email
    skip_calendar: bool

    # sheets logging
    application_entries: list[ApplicationEntry]
    sheet_next_row: int  # 1-based index of the next row to write (starts at 2 after header)

    # follow-up draft
    draft_followup: Optional[str]
    skip_draft: bool
    awaiting_approval: bool
    approved_to_send: bool

    # IDs of emails already processed in previous runs — filtered out at fetch time
    processed_ids: list[str]

    # Maps recruiter_email → sheet row number so follow-ups update the existing row
    row_map: dict[str, int]

    # internal — classification metadata from LLM (company, role, recruiter, notes, event_time)
    _classification_meta: dict[str, Any]

    # runtime config (injected at start)
    user_id: str
    spreadsheet_id: str
