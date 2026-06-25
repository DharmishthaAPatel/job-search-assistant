
from __future__ import annotations

import argparse
import json
import sys
import uuid

from datetime import datetime, timedelta, timezone
from pathlib import Path
from config.settings import settings
from agent import build_graph
from agent import tools
from utils.display import show_draft_and_ask

_STATE_FILE = Path(".agent_state.json")


def _load_state() -> dict:
    if _STATE_FILE.exists():
        try:
            return json.loads(_STATE_FILE.read_text())
        except json.JSONDecodeError:
            _STATE_FILE.unlink()
    return {}


def _save_state(state: dict) -> None:
    _STATE_FILE.write_text(json.dumps(state, indent=2))


def _create_and_save_spreadsheet(user_id: str, persisted: dict) -> str:
    spreadsheet_id = tools.create_spreadsheet(
        user_id=user_id,
        title="Job Search Assistant",
        sheet_name=settings.sheet_name,
    )
    if not spreadsheet_id:
        raise RuntimeError("Failed to create spreadsheet. Check your Sheets authorization.")
    persisted["spreadsheet_id"] = spreadsheet_id
    persisted["sheet_next_row"] = 2  # reset row counter for the new sheet
    _save_state(persisted)
    print(f"Spreadsheet created and saved to {_STATE_FILE}.\n")
    return spreadsheet_id


def _ensure_spreadsheet(user_id: str) -> str:
    """Return a verified spreadsheet ID, creating one automatically if none is configured."""
    if settings.spreadsheet_id:
        if not tools.confirm_sheet_access(user_id, settings.spreadsheet_id):
            raise RuntimeError(
                "Could not access the spreadsheet. Check that SPREADSHEET_ID in .env is correct,\n"
                "then re-run:  python3 main.py --authorize"
            )
        return settings.spreadsheet_id

    persisted = _load_state()
    if "spreadsheet_id" in persisted:
        spreadsheet_id = persisted["spreadsheet_id"]
        if not tools.confirm_sheet_access(user_id, spreadsheet_id):
            print("Saved spreadsheet is no longer accessible — creating a new one...")
            return _create_and_save_spreadsheet(user_id, persisted)
        return spreadsheet_id

    print("No spreadsheet configured — creating one automatically...")
    return _create_and_save_spreadsheet(user_id, persisted)


def run_authorization() -> None:
    print("Starting authorization flow for all Arcade tools...\n")

    # verify_and_clear_token auto-revokes stale credentials if expired/revoked,
    # so authorize_all gets fresh OAuth URLs instead of "already authorized".
    tools.verify_and_clear_token(settings.user_id)
    tools.authorize_all(settings.user_id)

    print("\nConfirming spreadsheet access...")
    _ensure_spreadsheet(settings.user_id)
    print("Spreadsheet access confirmed.")
    print("\nSetup complete. Run  python3 main.py  to start the agent.\n")


def run_agent(create_draft: bool = False, create_calendar: bool = False) -> None:
    tools.check_authorization(settings.user_id)
    persisted = _load_state()
    spreadsheet_id = _ensure_spreadsheet(settings.user_id)
    sheet_next_row = persisted.get("sheet_next_row", 2)
    processed_ids = persisted.get("processed_ids", [])
    row_map = persisted.get("row_map", {})

    graph = build_graph(interrupt_before_send=True)
    thread_id = str(uuid.uuid4())
    config = {"configurable": {"thread_id": thread_id}}

    initial_state = {
        "messages": [],
        "emails": [],
        "email_index": 0,
        "current_email": None,
        "email_classification": None,
        "_classification_meta": {},
        "calendar_events": [],
        "has_conflict": False,
        "proposed_event_time": None,
        "application_entries": [],
        "sheet_next_row": sheet_next_row,
        "processed_ids": processed_ids,
        "row_map": row_map,
        "skip_calendar": not create_calendar,
        "draft_followup": None,
        "skip_draft": not create_draft,
        "awaiting_approval": False,
        "approved_to_send": False,
        "user_id": settings.user_id,
        "spreadsheet_id": spreadsheet_id,
    }

    print("Job Search Assistant starting...\n")

    for step in graph.stream(initial_state, config=config, stream_mode="updates"):
        node_name = next(iter(step))
        print(f"  ✓ {node_name}")

    while True:
        snapshot = graph.get_state(config)
        if not snapshot.next:
            break

        if "send_followup" in snapshot.next:
            state = snapshot.values
            draft = state.get("draft_followup", "")

            if not draft:
                graph.update_state(config, {"approved_to_send": False})
            else:
                email = state.get("current_email", {})
                approved, edited = show_draft_and_ask(
                    email_subject=email.get("subject", ""),
                    to=email.get("sender_email", ""),
                    draft=draft,
                )
                update: dict = {"approved_to_send": approved}
                if edited:
                    update["draft_followup"] = edited
                graph.update_state(config, update)

        for step in graph.stream(None, config=config, stream_mode="updates"):
            node_name = next(iter(step))
            print(f"  ✓ {node_name}")

    final = graph.get_state(config).values
    entries = final.get("application_entries", [])

    persisted = _load_state()
    persisted["sheet_next_row"] = final.get("sheet_next_row", sheet_next_row)
    persisted["processed_ids"] = final.get("processed_ids", processed_ids)
    persisted["row_map"] = final.get("row_map", row_map)
    _save_state(persisted)

    sheet_url = f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit"
    print(f"\nDone. Logged {len(entries)} application(s) to Google Sheets.")
    for e in entries:
        print(f"  • {e['company']} — {e['role']} ({e['status']})")
    print(f"\nSpreadsheet: {sheet_url}")


def run_test() -> None:
    tools.check_authorization(settings.user_id)

    """Send two real emails to your Gmail inbox to exercise the full agent pipeline.

    Email 1 — new opportunity from a fake recruiter
    Email 2 (sent 3s later) — interview scheduling with a specific datetime
    Run  python3 main.py  afterwards to process them.
    """
    user = settings.user_id
    now = datetime.now(timezone.utc)
    interview_time = (now + timedelta(days=3)).replace(hour=18, minute=0, second=0, microsecond=0)

    emails = [
        {
            "subject": "[TEST] Exciting opportunity — Senior AI Engineer at ArcadeLabs",
            "body": (
                "Hi Dharmishtha,\n\n"
                "I came across your profile and think you'd be a fantastic fit for our "
                "Senior AI Engineer role at ArcadeLabs. We're building the next generation "
                "of agentic tooling and are looking for someone with your background in LLMs "
                "and tool-use.\n\n"
                "Would you be open to a quick 20-min intro call this week?\n\n"
                "Best,\n"
                "Jordan Lee\n"
                "Technical Recruiter, ArcadeLabs"
            ),
        },
        {
            "subject": "[TEST] Re: Senior AI Engineer at ArcadeLabs — schedule your interview",
            "body": (
                f"Hi Dharmishtha,\n\n"
                f"Great connecting! Our engineering team would love to interview you.\n\n"
                f"I'd like to propose: {interview_time.strftime('%A, %B %d, %Y at 2:00 PM UTC')}.\n"
                f"Exact ISO time: {interview_time.isoformat()}\n\n"
                f"Please reply to confirm and I'll send a calendar invite.\n\n"
                f"Best,\n"
                f"Jordan Lee\n"
                f"Technical Recruiter, ArcadeLabs"
            ),
        },
    ]

    print("Sending test emails to your Gmail inbox...\n")
    for i, email in enumerate(emails, 1):
        result = tools.send_email(
            user_id=user,
            to=user,
            subject=email["subject"],
            body=email["body"],
        )
        status = "sent" if result else "failed"
        print(f"  [{i}/2] {email['subject'][:60]}... → {status}")

    print("\nDone. Wait a few seconds, then run:  python3 main.py")


def main() -> None:
    parser = argparse.ArgumentParser(description="Job Search Assistant Agent")
    parser.add_argument(
        "--authorize",
        action="store_true",
        help="Run the OAuth consent flow for all Google services, then exit.",
    )
    parser.add_argument(
        "--test",
        action="store_true",
        help="Run with synthetic emails to verify the full pipeline without reading Gmail.",
    )
    parser.add_argument(
        "--draft",
        action="store_true",
        help="Generate and review follow-up draft emails (skipped by default).",
    )
    parser.add_argument(
        "--calendar",
        action="store_true",
        help="Create Google Calendar events for interview requests (skipped by default).",
    )
    args = parser.parse_args()

    try:
        if args.authorize:
            run_authorization()
            sys.exit(0)

        if args.test:
            run_test()
            sys.exit(0)

        run_agent(create_draft=args.draft, create_calendar=args.calendar)
    except tools.TokenExpiredError:
        print("\nGoogle OAuth tokens have expired or been revoked.")
        print("Re-run the authorization flow to refresh them:\n")
        print("    python3 main.py --authorize\n")
        sys.exit(1)


if __name__ == "__main__":
    main()
