"""CLI display helpers for the human-in-the-loop approval flow."""
from __future__ import annotations


def show_draft_and_ask(email_subject: str, to: str, draft: str) -> tuple[bool, str | None]:
    """Print the draft follow-up and return (approved, edited_body).

    Returns:
        (True,  None)   — approved as-is
        (True,  edited) — approved after inline edit
        (False, None)   — rejected
    """
    separator = "─" * 60
    print(f"\n{separator}")
    print("  DRAFT FOLLOW-UP — awaiting your approval")
    print(separator)
    print(f"  To     : {to}")
    print(f"  Re     : {email_subject}")
    print(separator)
    print(draft)
    print(separator)

    while True:
        answer = input("\nSend this email? [y/n/e(dit)]: ").strip().lower()
        if answer == "y":
            return True, None
        if answer == "n":
            print("  Skipped — email will NOT be sent.")
            return False, None
        if answer == "e":
            print("  Paste your edited body below. Enter a blank line then 'END' to finish:")
            lines: list[str] = []
            while True:
                line = input()
                if line.strip() == "END":
                    break
                lines.append(line)
            edited = "\n".join(lines)
            print("\n  Edited draft:")
            print(separator)
            print(edited)
            print(separator)
            if input("Send this edited version? [y/n]: ").strip().lower() == "y":
                return True, edited
            return False, None
