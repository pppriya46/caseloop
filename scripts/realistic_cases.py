"""20 test applications built on documents made by someone else.

    uv run python scripts/realistic_cases.py     # downloads 8 PDFs -> data/eval/realistic_documents/

Applications 1-10: a synthetic California driver license and a water bill for one fictional
person, each as a clean copy and as a bad capture (a phone photo, a cropped scan). They come
from GritWorks (gritworks.ai), "US KYC Identity Documents (Specimens)", CC BY 4.0:
https://huggingface.co/datasets/Gritworks/synthetic-us-kyc-documents-sample

Applications 11-20: synthetic bank statements from Singapore, the Netherlands, Hong Kong and
Canada, some in Dutch, French or Chinese. They come from the Bankstatemently Open Benchmark, MIT:
https://huggingface.co/datasets/Bankstatemently/bank-statement-parsing-benchmark
That set has no ID cards, so a simple sample ID is made for each person.

The documents cannot be changed, so the planted mistakes are in the application form. The
answers follow the dataset's own expected values and were fixed before any AI run.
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

OUT = REPO / "data" / "eval" / "realistic_documents"
BASE = "https://huggingface.co/datasets/Gritworks/synthetic-us-kyc-documents-sample/resolve/main/pdf/"
LICENSE = {"clean": "driver_license_clean.pdf", "photo": "driver_license_phone_photo.pdf"}
BILL = {"clean": "water_bill_clean.pdf", "crop": "water_bill_cut_off.pdf"}
DOWNLOADS = {  # our file name -> the dataset's
    LICENSE["clean"]: "driving_license_clean.pdf", LICENSE["photo"]: "driving_license__bad_photo.pdf",
    BILL["clean"]: "proof_of_address_clean.pdf", BILL["crop"]: "proof_of_address__crop.pdf"}
TRUE_FORM = {"full_name": "Simran Patel", "date_of_birth": "1971-04-04",
             "address": "2570 24th Street, Sacramento, CA 95818", "id_number": "D0004217"}
ON_LICENSE = {"dob_match": "04/04/1971", "id_number_match": "D0004217"}
ON_BILL = {"address_match": "2570 24TH STREET"}

# name, license, bill, changed form fields, item that must be flagged (None = everything matches)
CASES = [
    ("clean_all_match", "clean", "clean", {}, None),
    ("clean_house_number", "clean", "clean", {"address": "2750 24th Street, Sacramento, CA 95818"}, "address_match"),
    ("clean_birth_day", "clean", "clean", {"date_of_birth": "1971-04-14"}, "dob_match"),
    ("clean_id_digits", "clean", "clean", {"id_number": "D0004271"}, "id_number_match"),
    ("clean_surname", "clean", "clean", {"full_name": "Simran Patil"}, "name_match"),
    ("photo_all_match", "photo", "clean", {}, None),
    ("photo_birth_year", "photo", "clean", {"date_of_birth": "1977-04-04"}, "dob_match"),
    ("crop_all_match", "clean", "crop", {}, None),
    ("crop_zip", "clean", "crop", {"address": "2570 24th Street, Sacramento, CA 95828"}, "address_match"),
    ("photo_and_crop_all_match", "photo", "crop", {}, None),
]

BANK_BASE = "https://huggingface.co/datasets/Bankstatemently/bank-statement-parsing-benchmark/resolve/main/data/"
PEOPLE = {  # statement -> (dataset file, name, birth date, ID number, address, address line on page 1)
    "singapore": ("bsb-001-statement.pdf", "Jia Yi Koh", "1988-02-19", "S8812345D",
                  "123 Orchard Road, #12-34 Orchard Towers, Singapore 238893", "123 ORCHARD ROAD"),
    "netherlands": ("bsb-003-statement.pdf", "Sanne Hendriks", "1992-11-05", "NX4K7P219",
                    "Keizersgracht 42, 1015 CX Amsterdam, Netherlands", "Keizersgracht 42"),
    "hong_kong": ("bsb-004-statement.pdf", "Hoi Yan Li", "1979-07-23", "K4821936",
                  "Flat 12A, 18/F, 88 Hennessy Road, Wan Chai, Hong Kong", "FLAT 12A, 18/F"),
    "canada": ("bsb-005-statement.pdf", "Jean Morin", "1965-09-30", "M6530984",
               "3525 Rue Aylwin, Montreal QC H1W 3E2", "3525 RUE AYLWIN"),
}
BANK_CASES = [  # statement, what it tests, changed form fields, item that must be flagged
    ("singapore", "all_match", {}, None),
    ("singapore", "house_number", {"address": "132 Orchard Road, #12-34 Orchard Towers, Singapore 238893"}, "address_match"),
    ("netherlands", "all_match", {}, None),
    ("netherlands", "surname", {"full_name": "Sanne Hendrix"}, "name_match"),
    ("netherlands", "postcode", {"address": "Keizersgracht 42, 1051 CX Amsterdam, Netherlands"}, "address_match"),
    ("hong_kong", "all_match", {}, None),
    ("hong_kong", "flat_number", {"address": "Flat 21A, 18/F, 88 Hennessy Road, Wan Chai, Hong Kong"}, "address_match"),
    ("canada", "all_match", {}, None),
    ("canada", "house_number", {"address": "3552 Rue Aylwin, Montreal QC H1W 3E2"}, "address_match"),
    ("canada", "surname", {"full_name": "Jean Marin"}, "name_match"),
]


def build_bank(n: int, where: str, what: str, changed: dict, item: str | None) -> Sequence:
    _, name, dob, number, address, line = PEOPLE[where]
    card, statement = f"id_card_{where}.pdf", f"bank_statement_{where}.pdf"
    form = {"full_name": name, "date_of_birth": dob, "address": address, "id_number": number, **changed}
    issues = []
    if item == "name_match":
        issues = [issue(item, f"The documents say {name}.", (card, 1, f"Name: {name}"), (statement, 1, name))]
    elif item:
        issues = [issue(item, "The statement differs from the form.", (statement, 1, line))]
    return Sequence(f"rd{n:02d}_{where}_{what}", f"Realistic documents: bank statement from {where}.", form,
                    [Step("Sample ID and bank statement.", [Upload("photo_id", card, []),
                                                            Upload("bank_statement", statement, [])], issues=issues)],
                    tags=["realistic_documents", "clean" if item is None else item])


def build(n: int, name: str, lic: str, bill: str, changed: dict, item: str | None) -> Sequence:
    files = [Upload("photo_id", LICENSE[lic], []), Upload("utility_bill", BILL[bill], [])]
    issues = []
    if item == "name_match":
        issues = [issue(item, "The documents say Patel.", (LICENSE[lic], 1, "PATEL"), (BILL[bill], 1, "PATEL"))]
    elif item in ON_LICENSE:
        issues = [issue(item, "The license differs from the form.", (LICENSE[lic], 1, ON_LICENSE[item]))]
    elif item:
        issues = [issue(item, "The bill differs from the form.", (BILL[bill], 1, ON_BILL[item]))]
    return Sequence(f"rd{n:02d}_{name}", f"Realistic documents: license {lic}, bill {bill}.",
                    {**TRUE_FORM, **changed}, [Step("License and water bill.", files, issues=issues)],
                    tags=["realistic_documents", "clean" if item is None else item])


def main() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)  # the PDFs sit here; the applications point to them
    for ours, theirs in DOWNLOADS.items():
        with urllib.request.urlopen(BASE + theirs, timeout=60) as r:
            (OUT / ours).write_bytes(r.read())
    for where, (theirs, name, dob, number, _, _) in PEOPLE.items():
        with urllib.request.urlopen(BANK_BASE + theirs, timeout=60) as r:
            (OUT / f"bank_statement_{where}.pdf").write_bytes(r.read())
        write_pdf(OUT / f"id_card_{where}.pdf", [["SAMPLE IDENTITY CARD", f"Name: {name}", f"Date of birth: {dob}",
                                                  f"ID number: {number}", "SAMPLE - not a real document"]], title="Sample ID")
    sequences = [build(n, *case) for n, case in enumerate(CASES, start=1)]
    sequences += [build_bank(n, *case) for n, case in enumerate(BANK_CASES, start=len(CASES) + 1)]
    for seq in sequences:
        folder = OUT / "applications" / seq.sequence_id
        folder.mkdir(parents=True)
        step = seq.steps[0]
        (folder / "case.json").write_text(json.dumps({
            "sequence_id": seq.sequence_id, "description": seq.description, "tags": seq.tags,
            "source": "GritWorks (CC BY 4.0) or Bankstatemently (MIT), see scripts/realistic_cases.py", "checklist_version": CHECKLIST.version,
            "application_fields": seq.application_fields,
            "steps": [{"step": 1, "note": step.note, "uploads": [
                {"doc_type": u.doc_type, "file": f"../../{u.file}"} for u in step.uploads]}]}, indent=2) + "\n")
        (folder / "answer_key.json").write_text(json.dumps({
            "sequence_id": seq.sequence_id, "checklist_version": CHECKLIST.version, "tags": seq.tags,
            "steps": expected_steps(seq)}, indent=2) + "\n")
        print(f"wrote {folder.relative_to(REPO)}")


if __name__ == "__main__":
    main()
