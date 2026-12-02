"""Set a new password for a reviewer (administrator reset).

    uv run python scripts/set_password.py priya@example.com

Asks for the new password twice (not shown). The reviewer then signs in with it.
"""

from __future__ import annotations

import argparse
import sys

from caseloop.db.session import SessionLocal
from caseloop.domain.errors import DomainError
from caseloop.domain.services.reviewers import set_password

sys.path.insert(0, __file__.rsplit("/", 1)[0])
from seed_reviewer import ask_password  # noqa: E402  (same prompt as when creating a reviewer)


def main() -> None:
    parser = argparse.ArgumentParser(description="Set a new password for a CaseLoop reviewer.")
    parser.add_argument("email", help="the reviewer's sign-in email")
    args = parser.parse_args()
    password = ask_password()
    try:
        with SessionLocal() as session:
            reviewer = set_password(session, args.email, password)
    except DomainError as exc:
        sys.exit(f"Not changed: {exc}")
    print(f"New password set for {reviewer.name} ({reviewer.email}).")


if __name__ == "__main__":
    main()
