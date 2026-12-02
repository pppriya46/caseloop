"""Create a reviewer.

    uv run python scripts/seed_reviewer.py "Your Name" --email you@example.com
        asks for a password (typed twice, not shown); then sign in on the web UI

    uv run python scripts/seed_reviewer.py "Your Name"
        no password: only the long-lived token below works (scripts, Streamlit)

A long-lived token is always printed once (only its hash is stored). Paste it into
the Streamlit sidebar, or send it as "Authorization: Bearer <token>" to the API.
"""

from __future__ import annotations

import argparse
import getpass
import sys

from caseloop.db.session import SessionLocal
from caseloop.domain.errors import InvalidInput
from caseloop.domain.services.reviewers import MIN_PASSWORD_LENGTH, create_reviewer


def ask_password() -> str:
    while True:
        first = getpass.getpass(f"Password (at least {MIN_PASSWORD_LENGTH} characters): ")
        if len(first) < MIN_PASSWORD_LENGTH:
            print("Too short, try again.")
            continue
        if getpass.getpass("Same password again: ") == first:
            return first
        print("The two passwords differ, try again.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Create a CaseLoop reviewer.")
    parser.add_argument("name", help="the reviewer's display name")
    parser.add_argument("--email", help="lets the reviewer sign in with email + password")
    args = parser.parse_args()
    password = ask_password() if args.email else None
    try:
        with SessionLocal() as session:
            reviewer, token = create_reviewer(session, args.name, email=args.email,
                                              password=password)
    except InvalidInput as exc:
        sys.exit(f"Not created: {exc}")
    print(f"Created reviewer {reviewer.name!r} ({reviewer.id}).")
    if reviewer.email:
        print(f"Sign in with: {reviewer.email}")
    print("Long-lived token (shown only once, keep it private):")
    print(token)


if __name__ == "__main__":
    main()
