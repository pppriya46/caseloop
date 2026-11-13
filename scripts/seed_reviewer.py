"""Create a reviewer and print their login token (shown once, only its hash is stored).

    uv run python scripts/seed_reviewer.py "Your Name"

Paste the token into the Streamlit sidebar, or send it as
"Authorization: Bearer <token>" to the API.
"""

from __future__ import annotations

import argparse

from caseloop.db.session import SessionLocal
from caseloop.domain.services.reviewers import create_reviewer


def main() -> None:
    parser = argparse.ArgumentParser(description="Create a CaseLoop reviewer.")
    parser.add_argument("name", help="the reviewer's display name")
    args = parser.parse_args()
    with SessionLocal() as session:
        reviewer, token = create_reviewer(session, args.name)
    print(f"Created reviewer {reviewer.name!r} ({reviewer.id}).")
    print("Login token (shown only once, keep it private):")
    print(token)


if __name__ == "__main__":
    main()
