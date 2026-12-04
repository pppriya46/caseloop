"""10 test applications built on sample bills and statements published by real organizations.

    uv run python scripts/public_bills.py     # downloads 5 PDFs -> data/eval/public_bills/

Three cities (one in Canada) and two credit unions publish these pages to explain how to read
a bill. The customers are made up. The PDFs belong to their publishers, so they are downloaded
and not kept in the repo. A simple sample ID is made for each person.

The five were chosen because a person can read a full name and address on them. The planted
mistakes are in the application form, and the answers were fixed before any AI run.
"""

from __future__ import annotations

import json
import shutil
import sys
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

from gen_cases import CHECKLIST, Sequence, Step, Upload, expected_steps, issue, write_pdf  # noqa: E402

OUT = REPO / "data" / "eval" / "public_bills"
SOURCES = {  # place -> (document type, address of the PDF)
    "allen": ("utility_bill", "https://cms3.revize.com/revize/allentx/Images/Documents/Departments/Engineering%20and%20Traffic/Water%20Conservation/Ways%20to%20Save/utility-bill-example%202020_202001171107013682.pdf"),
    "bloomington": ("utility_bill", "https://bloomington.in.gov/sites/default/files/2026-02/Understanding%20Your%20Water%20Bill%202026%20Accessible.pdf"),
    "owen_sound": ("utility_bill", "https://www.owensound.ca/media/mdifhbgu/2026-sample-water-bill.pdf"),
    "wccu": ("bank_statement", "https://wccu.coop/wp-content/uploads/WCCU-How-to-read-your-statement_EXS.pdf"),
    "centris": ("bank_statement", "https://try.centrisfcu.org/statements/February-2024-statement-inserts.pdf"),
}
PEOPLE = {  # place -> (name, birth date, ID number, address, name line, address line)
    "allen": ("John Q. Sample", "1984-05-17", "TX4831907", "123 Allen Way, Allen, TX 75013", "John Q. Sample", "123 Allen Way"),
    "bloomington": ("Jane Doe", "1990-08-02", "IN7720461", "1111 E Btown Way, Bloomington, IN 47401", "JANE DOE", "1111 E BTOWN WAY"),
    "owen_sound": ("Something John", "1976-12-11", "ON5518203", "123 Anywhere St, Owen Sound, ON N4K 5B2", "SOMETHING JOHN", "OWEN SOUND, ON  N4K5B2"),
    "wccu": ("Marty M Member", "1969-03-28", "US3094718", "123 Sample St, Anytown, US 12345", "MARTY M MEMBER", "ANYTOWN US 12345-1234"),
    "centris": ("Mary A Member", "1981-10-06", "US6647250", "123 Sample St, Anytown, US 12345", "MARY A MEMBER", "ANYTOWN US 12345-1234"),
}
CASES = [  # place, what it tests, changed form fields, item that must be flagged
    ("allen", "all_match", {}, None),
    ("allen", "house_number", {"address": "132 Allen Way, Allen, TX 75013"}, "address_match"),
    ("bloomington", "all_match", {}, None),
    ("bloomington", "house_number", {"address": "1171 E Btown Way, Bloomington, IN 47401"}, "address_match"),
    ("owen_sound", "all_match", {}, None),
    ("owen_sound", "postcode", {"address": "123 Anywhere St, Owen Sound, ON N4K 2B5"}, "address_match"),
    ("wccu", "all_match", {}, None),
    ("wccu", "joint_owner_name", {"full_name": "Mary M Member"}, "name_match"),
    ("centris", "all_match", {}, None),
    ("centris", "zip", {"address": "123 Sample St, Anytown, US 12354"}, "address_match"),
]


def build(n: int, where: str, what: str, changed: dict, item: str | None) -> Sequence:
    name, dob, number, address, name_line, address_line = PEOPLE[where]
    doc_type = SOURCES[where][0]
    card, proof = f"id_card_{where}.pdf", f"{doc_type}_{where}.pdf"
    form = {"full_name": name, "date_of_birth": dob, "address": address, "id_number": number, **changed}
    issues = []
    if item == "name_match":
        issues = [issue(item, f"The documents say {name}.", (card, 1, f"Name: {name}"), (proof, 1, name_line))]
    elif item:
        issues = [issue(item, "The document differs from the form.", (proof, 1, address_line))]
    return Sequence(f"pb{n:02d}_{where}_{what}", f"Public sample document: {where}.", form,
                    [Step("Sample ID and proof of address.", [Upload("photo_id", card, []), Upload(doc_type, proof, [])],
                          issues=issues)],
                    tags=["public_bills", "clean" if item is None else item])


def main() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    for where, (doc_type, url) in SOURCES.items():
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(request, timeout=60) as r:
            data = r.read()
        if not data.startswith(b"%PDF-"):
            raise SystemExit(f"{url} did not return a PDF")
        (OUT / f"{doc_type}_{where}.pdf").write_bytes(data)
        name, dob, number = PEOPLE[where][:3]
        write_pdf(OUT / f"id_card_{where}.pdf", [["SAMPLE IDENTITY CARD", f"Name: {name}", f"Date of birth: {dob}",
                                                  f"ID number: {number}", "SAMPLE - not a real document"]], title="Sample ID")
    for seq in [build(n, *case) for n, case in enumerate(CASES, start=1)]:
        folder = OUT / "applications" / seq.sequence_id
        folder.mkdir(parents=True)
        step = seq.steps[0]
        (folder / "case.json").write_text(json.dumps({
            "sequence_id": seq.sequence_id, "description": seq.description, "tags": seq.tags,
            "source": "Published sample bills, see scripts/public_bills.py", "checklist_version": CHECKLIST.version,
            "application_fields": seq.application_fields,
            "steps": [{"step": 1, "note": step.note, "uploads": [
                {"doc_type": u.doc_type, "file": f"../../{u.file}"} for u in step.uploads]}]}, indent=2) + "\n")
        (folder / "answer_key.json").write_text(json.dumps({
            "sequence_id": seq.sequence_id, "checklist_version": CHECKLIST.version, "tags": seq.tags,
            "steps": expected_steps(seq)}, indent=2) + "\n")
        print(f"wrote {folder.relative_to(REPO)}")


if __name__ == "__main__":
    main()
