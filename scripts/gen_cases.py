"""Generate synthetic KYC cases: form fields, PDFs and an answer key.

    uv run python scripts/gen_cases.py demo          # -> data/demo/
    uv run python scripts/gen_cases.py demo --out /tmp/x

Each sequence is a folder:

    <sequence_id>/
      case.json         form fields + which PDFs are uploaded at each step
      answer_key.json   expected result of every checklist item at each step,
                        the open issues with their evidence, and what gets resolved
      docs/*.pdf

case.json is what the demo/eval scripts feed to the API. answer_key.json is
only read by the scorer, never by the agent.

Output is deterministic (reportlab invariant mode), so regenerating does not
change committed files unless the generator itself changed. Before writing, the
generator checks its own answer key: every evidence quote must really appear on
the cited page of the generated PDF (same whitespace-insensitive match the
stage_finding tool uses).

Phase 5 adds the `eval` command (30 sequences, dev/heldout split) using the
same building blocks.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from pypdf import PdfReader
from reportlab.lib.pagesizes import LETTER
from reportlab.pdfgen.canvas import Canvas

from caseloop.domain.checklist import load_checklist

REPO = Path(__file__).resolve().parents[1]
CHECKLIST = load_checklist("account_v1").definition
ITEM_IDS = [i.id for i in CHECKLIST.items]

# --------------------------------------------------------------------------
# PDFs
# --------------------------------------------------------------------------

Page = list[str]  # first line is the page heading


def write_pdf(path: Path, pages: list[Page], title: str) -> None:
    c = Canvas(str(path), pagesize=LETTER, invariant=1)  # invariant: no timestamps/random IDs
    c.setTitle(title)
    c.setAuthor("CaseLoop synthetic data")
    for lines in pages:
        y = 730
        for i, line in enumerate(lines):
            c.setFont("Helvetica-Bold" if i == 0 else "Helvetica", 15 if i == 0 else 11)
            c.drawString(72, y, line)
            y -= 26 if i == 0 else 17
        c.showPage()
    c.save()


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def page_texts(path: Path) -> list[str]:
    return [normalize(p.extract_text() or "") for p in PdfReader(path).pages]


# --------------------------------------------------------------------------
# Document templates
# --------------------------------------------------------------------------


def photo_id(*, name: str, dob: str, number: str, address: str) -> list[Page]:
    return [
        [
            "STATE OF COLORADO - DRIVER LICENSE",
            f"Name: {name}",
            f"Date of birth: {dob}",
            f"License number: {number}",
            f"Address: {address}",
            "Issued: 06/14/2022    Expires: 03/07/2030",
            "Class: R    Restrictions: NONE",
        ]
    ]


def bank_statement(*, holder: str, address: str, period: str, account: str,
                   transactions: list[tuple[str, str, str]]) -> list[Page]:
    summary = [
        "Front Range Credit Union",
        "Account Statement",
        f"Statement period: {period}",
        f"Account holder: {holder}",
        f"Mailing address: {address}",
        f"Account number: {account}",
        "",
        "Summary",
        "Opening balance: $2,410.55",
        "Deposits and credits: $3,850.00",
        "Withdrawals and debits: $2,136.42",
        "Closing balance: $4,124.13",
    ]
    activity = ["Account Activity"] + [f"{d}   {desc}   {amt}" for d, desc, amt in transactions]
    activity += ["", "Questions? Call 1-800-555-0142 or visit any branch."]
    return [summary, activity]


# --------------------------------------------------------------------------
# Sequences and the answer key
# --------------------------------------------------------------------------


@dataclass
class Upload:
    doc_type: str
    file: str
    pages: list[Page]


@dataclass
class ExpectedIssue:
    checklist_item: str
    summary: str
    evidence: list[dict]  # {"file", "page", "quote"}; page is 1-based

    def to_json(self) -> dict:
        item = CHECKLIST.item(self.checklist_item)
        return {
            "checklist_item": item.id,
            "issue_type": item.issue_type,
            "field": item.field,
            "summary": self.summary,
            "evidence": self.evidence,
        }


@dataclass
class Step:
    note: str
    uploads: list[Upload]
    issues: list[ExpectedIssue] = field(default_factory=list)  # open after this step
    resolved: list[str] = field(default_factory=list)  # checklist items resolved by this step
    harmless: list[str] = field(default_factory=list)  # differences that must NOT be flagged

    def checks(self) -> dict[str, str]:
        flagged = {i.checklist_item for i in self.issues}
        return {item: ("issue" if item in flagged else "clear") for item in ITEM_IDS}


@dataclass
class Sequence:
    sequence_id: str
    description: str
    application_fields: dict[str, str]
    steps: list[Step]


def demo_boulder_denver() -> Sequence:
    form = {
        "full_name": "Maya Rose Ortiz",
        "date_of_birth": "1990-03-07",
        "address": "1420 Pearl Street, Boulder, CO 80302",
        "id_number": "123456789",
    }
    card = photo_id(name="MAYA R ORTIZ", dob="03/07/1990", number="123-456-789",
                    address="1420 PEARL ST, BOULDER, CO 80302")
    txns = [
        ("10/02", "Payroll deposit - Flatiron Labs", "+$1,925.00"),
        ("10/05", "King Soopers #112", "-$86.17"),
        ("10/09", "Xcel Energy autopay", "-$64.30"),
        ("10/16", "Payroll deposit - Flatiron Labs", "+$1,925.00"),
        ("10/20", "Rent payment", "-$1,850.00"),
        ("10/28", "RTD transit pass", "-$135.95"),
    ]
    denver = "2250 Blake St, Denver, CO 80205"
    wrong = bank_statement(holder="Maya Ortiz", address=denver, period="Oct 1 - Oct 31, 2026",
                           account="****4821", transactions=txns)
    fixed = bank_statement(holder="Maya Ortiz", address="1420 Pearl St., Boulder, CO 80302",
                           period="Oct 1 - Oct 31, 2026", account="****4821", transactions=txns)
    address_issue = ExpectedIssue(
        checklist_item="address_match",
        summary="The form gives a Boulder address, but the bank statement is addressed to Denver.",
        evidence=[{"file": "v1_bank_statement.pdf", "page": 1, "quote": f"Mailing address: {denver}"}],
    )
    return Sequence(
        sequence_id="boulder_denver",
        description=(
            "The proposal's example. The form says Boulder, the bank statement says Denver. "
            "A corrected statement then resolves the issue."
        ),
        application_fields=form,
        steps=[
            Step(
                note="First submission: photo ID and a bank statement with a Denver address.",
                uploads=[
                    Upload("photo_id", "v1_photo_id.pdf", card),
                    Upload("bank_statement", "v1_bank_statement.pdf", wrong),
                ],
                issues=[address_issue],
                harmless=[
                    "Name: 'Maya Rose Ortiz' vs 'MAYA R ORTIZ' / 'Maya Ortiz' (case, middle name)",
                    "Date of birth: 1990-03-07 vs 03/07/1990 (format)",
                    "ID number: 123456789 vs 123-456-789 (dashes)",
                    "Photo ID address: 'Pearl Street' vs 'PEARL ST' (not compared; photo ID is not proof of address)",
                ],
            ),
            Step(
                note="The applicant uploads a corrected statement. It replaces the old one.",
                uploads=[Upload("bank_statement", "v2_bank_statement_corrected.pdf", fixed)],
                resolved=["address_match"],
                harmless=["Address: '1420 Pearl Street' vs '1420 Pearl St.' (abbreviation)"],
            ),
        ],
    )


DEMO = [demo_boulder_denver]

# --------------------------------------------------------------------------
# Writing and self-checks
# --------------------------------------------------------------------------


def _check_answer_key(seq: Sequence, docs: Path) -> None:
    files = {u.file for s in seq.steps for u in s.uploads}
    open_items: set[str] = set()
    for n, step in enumerate(seq.steps, start=1):
        for u in step.uploads:
            if u.doc_type not in CHECKLIST.doc_types:
                raise ValueError(f"{seq.sequence_id} step {n}: unknown doc_type {u.doc_type}")
        for issue in step.issues:
            for ev in issue.evidence:
                if ev["file"] not in files:
                    raise ValueError(f"{seq.sequence_id}: evidence cites unknown file {ev['file']}")
                pages = page_texts(docs / ev["file"])
                if normalize(ev["quote"]) not in pages[ev["page"] - 1]:
                    raise ValueError(
                        f"{seq.sequence_id}: quote {ev['quote']!r} not found on "
                        f"{ev['file']} page {ev['page']}"
                    )
        now_open = {i.checklist_item for i in step.issues}
        expected_resolved = open_items - now_open
        if set(step.resolved) != expected_resolved:
            raise ValueError(
                f"{seq.sequence_id} step {n}: resolved {sorted(step.resolved)} but the issues "
                f"that disappeared are {sorted(expected_resolved)}"
            )
        open_items = now_open


def write_sequence(seq: Sequence, out: Path) -> Path:
    folder = out / seq.sequence_id
    if folder.exists():
        shutil.rmtree(folder)
    docs = folder / "docs"
    docs.mkdir(parents=True)

    for step in seq.steps:
        for u in step.uploads:
            write_pdf(docs / u.file, u.pages, title=f"{seq.sequence_id} {u.doc_type}")
    _check_answer_key(seq, docs)

    case = {
        "sequence_id": seq.sequence_id,
        "description": seq.description,
        "checklist_version": CHECKLIST.version,
        "application_fields": seq.application_fields,
        "steps": [
            {
                "step": n,
                "note": s.note,
                "uploads": [{"doc_type": u.doc_type, "file": f"docs/{u.file}"} for u in s.uploads],
            }
            for n, s in enumerate(seq.steps, start=1)
        ],
    }
    key = {
        "sequence_id": seq.sequence_id,
        "checklist_version": CHECKLIST.version,
        "steps": [
            {
                "step": n,
                "checks": s.checks(),
                "open_issues": [i.to_json() for i in s.issues],
                "resolved": s.resolved,
                "harmless_differences": s.harmless,
            }
            for n, s in enumerate(seq.steps, start=1)
        ],
    }
    (folder / "case.json").write_text(json.dumps(case, indent=2) + "\n")
    (folder / "answer_key.json").write_text(json.dumps(key, indent=2) + "\n")
    return folder


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("set", choices=["demo"], help="which set of cases to generate")
    parser.add_argument("--out", type=Path, help="output folder (default: data/<set>)")
    args = parser.parse_args(argv)

    out = args.out or REPO / "data" / args.set
    for build in DEMO:
        folder = write_sequence(build(), out)
        print(f"wrote {folder.relative_to(out.parent) if out.is_relative_to(REPO) else folder}")


if __name__ == "__main__":
    main()
