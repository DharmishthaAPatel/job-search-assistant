"""Thin wrappers around Arcade tool calls with auth-gate logic."""
from __future__ import annotations

import builtins
import re
from typing import Any

from arcadepy import Arcade

from config.settings import settings

_PICKER_URL_RE = re.compile(
    r"https://cloud\.arcade\.dev/api/v1/google/drive_picker\?[^\s)\]\"']+"
)


class TokenExpiredError(RuntimeError):
    """Raised when an Arcade tool call fails because the Google OAuth token is expired or revoked."""


_client: Arcade | None = None


def get_client() -> Arcade:
    global _client
    if _client is None:
        _client = Arcade(api_key=settings.arcade_api_key)
    return _client


TOOL_NAMES = [
    "Gmail.ListEmailsByHeader",
    "Gmail.SendEmail",
    "GoogleCalendar.ListEvents",
    "GoogleCalendar.CreateEvent",
    "GoogleSheets.CreateOrEditSpreadsheet",
]

SHEET_HEADERS = [
    "Company", "Role", "Recruiter", "Recruiter Email",
    "Applied Date", "Interview Date", "Status", "Notes",
]


def verify_and_clear_token(user_id: str) -> bool:
    """Check live token validity and auto-revoke if expired or revoked.

    Returns True if the token is valid, False if expired or revoked.
    authorize() only checks Arcade's DB, not live token validity — a real
    API call is the only way to confirm the token is still accepted by Google.
    Errors unrelated to token validity (e.g. never authorized) are ignored.
    """
    client = get_client()
    try:
        response = client.tools.execute(
            tool_name="Gmail.ListEmailsByHeader",
            input={"date_range": "today", "label": "INBOX", "max_results": 1, "exclude_automated": False},
            user_id=user_id,
        )
    except Exception:
        # SDK-level exception (e.g. 403 tool_authorization_required) means the tool
        # isn't authorized yet — that's not a token expiry, let authorize_all handle it.
        return True
    if response.output and response.output.error:
        msg = response.output.error.message or ""
        if "RefreshError" in msg:
            revoke_google_connections(user_id)
            print("Token revoked — credentials cleared from Arcade automatically.\n")
            return False
    return True


def check_authorization(user_id: str) -> None:
    """Exit early if any tool is unauthorized or the OAuth token is expired."""
    client = get_client()
    unauthorized = []
    for tool_name in TOOL_NAMES:
        auth = client.tools.authorize(tool_name=tool_name, user_id=user_id)
        print(f"  [debug] {tool_name}: status={auth.status!r}")
        if auth.status != "completed":
            unauthorized.append(tool_name)
    if unauthorized:
        print("\nThe following tools are not authorized:")
        for name in unauthorized:
            print(f"  • {name}")
        print("\nRe-run the authorization flow:\n\n    python3 main.py --authorize\n")
        raise SystemExit(1)

    if not verify_and_clear_token(user_id):
        print(
            "\nGoogle OAuth token has expired or was revoked. Re-run the authorization flow:\n"
            "\n    python3 main.py --authorize\n"
        )
        raise SystemExit(1)


def revoke_google_connections(user_id: str) -> int:
    """Delete all stored Google OAuth connections for this user from Arcade.

    Forces Arcade to forget the invalid token so the next authorize_all
    call returns a fresh OAuth URL instead of "already authorized".
    Returns the number of connections deleted.
    """
    client = get_client()
    connections = list(client.admin.user_connections.list(
        provider={"id": "google"},
        user={"id": user_id},
    ))
    for conn in connections:
        conn_id = conn.connection_id or conn.id
        if conn_id:
            client.admin.user_connections.delete(conn_id)
    return len(connections)


def authorize_all(user_id: str) -> None:
    """Single Google OAuth flow covering all tool scopes — one URL, one click."""
    client = get_client()

    pending_tools = []
    all_scopes: set[str] = set()
    for tool_name in TOOL_NAMES:
        auth = client.tools.authorize(tool_name=tool_name, user_id=user_id)
        print(f"  [debug] {tool_name}: status={auth.status!r}")
        if auth.status == "completed":
            print(f"  [auth] {tool_name} — already authorized")
        else:
            pending_tools.append(tool_name)
            tool = client.tools.get(tool_name)
            try:
                scopes = tool.requirements.authorization.oauth2.scopes or []
            except AttributeError:
                scopes = []
            all_scopes.update(scopes)

    if not pending_tools:
        return

    auth = client.auth.start(user_id=user_id, provider="google", scopes=sorted(all_scopes))
    if auth.status != "completed":
        print(f"\nOpen this URL to authorize all Google services at once:\n  {auth.url}\n")
        client.auth.wait_for_completion(auth)

    for tool_name in pending_tools:
        result = client.tools.authorize(tool_name=tool_name, user_id=user_id)
        print(f"  {'✓' if result.status == 'completed' else '✗'} {tool_name}")


def _execute(tool_name: str, tool_input: dict[str, Any], user_id: str, _retried: bool = False) -> Any:
    client = get_client()
    response = client.tools.execute(tool_name=tool_name, input=tool_input, user_id=user_id)
    if response.output and response.output.error:
        msg = response.output.error.message or ""
        match = _PICKER_URL_RE.search(msg)
        if match and not _retried:
            # drive.file scope requires the user to grant access via Drive Picker once.
            print("\n" + "=" * 60)
            print("DRIVE ACCESS REQUIRED")
            print("Open the link below in your browser, select your spreadsheet,")
            print("then press Enter to continue:")
            print(f"\n  {match.group(0)}\n")
            builtins.input("Press Enter after granting Drive access... ")
            return _execute(tool_name, tool_input, user_id, _retried=True)
        if "RefreshError" in msg:
            raise TokenExpiredError()
        print(f"  [tool error] {tool_name}: {msg}")
        return None
    return response.output.value if response.output else None


def list_emails(user_id: str, n: int = 2) -> list[dict]:
    result = _execute(
        "Gmail.ListEmailsByHeader",
        tool_input={"date_range": "today", "label": "INBOX", "max_results": n, "exclude_automated": False},
        user_id=user_id,
    )
    if isinstance(result, list):
        return result
    if isinstance(result, dict):
        return result.get("emails", [])
    return []


def send_email(user_id: str, to: str, subject: str, body: str) -> dict | None:
    return _execute(
        "Gmail.SendEmail",
        tool_input={"recipient": to, "subject": subject, "body": body},
        user_id=user_id,
    )


def list_calendar_events(user_id: str, time_min: str, time_max: str) -> list[dict]:
    result = _execute(
        "GoogleCalendar.ListEvents",
        tool_input={"min_end_datetime": time_min, "max_start_datetime": time_max},
        user_id=user_id,
    )
    if isinstance(result, list):
        return result
    if isinstance(result, dict):
        return [result]
    return []


def _write_cells(
    user_id: str,
    spreadsheet_id: str,
    row: int,
    col: int,
    values: list[str],
) -> dict | None:
    cells = [{"userEnteredValue": {"stringValue": str(v)}} for v in values]
    return _execute(
        "GoogleSheets.CreateOrEditSpreadsheet",
        tool_input={
            "spreadsheet_id": spreadsheet_id,
            "requests": [
                {
                    "updateCells": {
                        "start": {"sheetId": 0, "rowIndex": row - 1, "columnIndex": col},
                        "rows": [{"values": cells}],
                    }
                }
            ],
        },
        user_id=user_id,
    )


def create_calendar_event(
    user_id: str,
    summary: str,
    start: str,
    end: str,
    description: str = "",
) -> dict | None:
    return _execute(
        "GoogleCalendar.CreateEvent",
        tool_input={"summary": summary, "start_datetime": start, "end_datetime": end, "description": description},
        user_id=user_id,
    )


def create_spreadsheet(user_id: str, title: str, sheet_name: str) -> str:
    header_cells = [
        {
            "userEnteredValue": {"stringValue": h},
            "userEnteredFormat": {"textFormat": {"bold": True}},
        }
        for h in SHEET_HEADERS
    ]
    result = _execute(
        "GoogleSheets.CreateOrEditSpreadsheet",
        tool_input={
            "title": title,
            "requests": [
                {
                    "updateSheetProperties": {
                        "properties": {"sheetId": 0, "title": sheet_name},
                        "fields": "title",
                    }
                },
                {
                    "updateSheetProperties": {
                        "properties": {
                            "sheetId": 0,
                            "gridProperties": {"frozenRowCount": 1},
                        },
                        "fields": "gridProperties.frozenRowCount",
                    }
                },
                {
                    "updateCells": {
                        "start": {"sheetId": 0, "rowIndex": 0, "columnIndex": 0},
                        "rows": [{"values": header_cells}],
                    }
                },
                {
                    "autoResizeDimensions": {
                        "dimensions": {
                            "sheetId": 0,
                            "dimension": "COLUMNS",
                            "startIndex": 0,
                            "endIndex": len(SHEET_HEADERS),
                        }
                    }
                },
            ],
        },
        user_id=user_id,
    )
    if isinstance(result, dict):
        sid = result.get("spreadsheet_id") or result.get("spreadsheetId", "")
        url = result.get("spreadsheet_url") or result.get("spreadsheetUrl", "")
        print(f"  Created spreadsheet: {url or sid}")
        return sid
    return ""


def confirm_sheet_access(user_id: str, spreadsheet_id: str, _retried: bool = False) -> bool:
    """Check spreadsheet accessibility, prompting Drive Picker if access hasn't been granted."""
    result = _execute(
        "GoogleSheets.CheckSpreadsheetAccess",
        tool_input={"spreadsheets": [spreadsheet_id]},
        user_id=user_id,
    )
    if not isinstance(result, dict):
        return False
    if result.get("all_accessible"):
        return True
    if _retried:
        return False
    grant = result.get("grant") or {}
    picker_url = grant.get("url") or grant.get("picker_url") or ""
    if picker_url:
        print("\n" + "=" * 60)
        print("DRIVE ACCESS REQUIRED")
        print("Open the link below in your browser, select your spreadsheet,")
        print("then press Enter to continue:")
        print(f"\n  {picker_url}\n")
        builtins.input("Press Enter after granting Drive access... ")
        return confirm_sheet_access(user_id, spreadsheet_id, _retried=True)
    return False


def update_sheet_row(
    user_id: str,
    spreadsheet_id: str,
    row: int,
    interview_date: str,
    status: str,
    notes: str,
) -> dict | None:
    return _write_cells(user_id, spreadsheet_id, row, 5, [interview_date, status, notes])


def write_sheet_row(
    user_id: str,
    spreadsheet_id: str,
    values: list[str],
    row: int = 2,
) -> dict | None:
    return _write_cells(user_id, spreadsheet_id, row, 0, values)
