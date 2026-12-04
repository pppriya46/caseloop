"""Scan-like copies of 10 stress sequences, to test OCR.

    uv run python scripts/scan_cases.py      # -> data/eval/scans/

Every page becomes a picture (no text layer): 170 dpi, grey, slightly tilted and blurred,
with paper tone and noise, saved as JPEG. The answer keys are the original ones, because a
scan of a document says the same thing. The mistakes cover all types and layout groups.
"""

from __future__ import annotations

import json
import random
import shutil
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image, ImageFilter

REPO = Path(__file__).resolve().parents[1]
STRESS = REPO / "data" / "eval" / "stress"
OUT = REPO / "data" / "eval" / "scans"
DPI = 170
SOURCES = [
    "new/st_new_none_fixes_1", "seen/st_seen_name_surname_fixes_1", "new/st_new_name_spelling_fixes_1",
    "heldout_layouts/st_hol_dob_swap_fixes_1", "new/st_new_dob_off_by_one_still_wrong_1",
    "seen/st_seen_addr_house_fixes_1", "heldout_layouts/st_hol_addr_zip_or_city_new_mistake_1",
    "new/st_new_id_digit_fixes_1", "new/st_new_addr_house_unrelated_1", "seen/st_seen_none_still_wrong_1",
]


def scan(page: Image.Image, rng: random.Random) -> Image.Image:
    img = page.convert("L").rotate(rng.uniform(-1.0, 1.0), resample=Image.Resampling.BICUBIC, fillcolor=255)
    img = img.filter(ImageFilter.GaussianBlur(rng.uniform(0.4, 0.8)))
    low, high = rng.randint(25, 45), rng.randint(232, 246)  # faded ink on off-white paper
    img = img.point([low + v * (high - low) // 255 for v in range(256)])
    noise = Image.frombytes("L", img.size, rng.randbytes(img.width * img.height))
    return Image.blend(img, noise, 0.07)


def scan_pdf(src: Path, dst: Path, seed: str) -> None:
    rng = random.Random(seed)
    pdf = pdfium.PdfDocument(src)
    pages = [scan(p.render(scale=DPI / 72).to_pil(), rng) for p in pdf]
    pages[0].save(dst, "PDF", save_all=True, append_images=pages[1:], resolution=DPI, quality=55)


def main() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    for source in SOURCES:
        src = STRESS / source
        case = json.loads((src / "case.json").read_text())
        key = json.loads((src / "answer_key.json").read_text())
        name = case["sequence_id"].replace("st_", "sc_", 1)
        folder = OUT / name
        (folder / "docs").mkdir(parents=True)
        for step in case["steps"]:
            for u in step["uploads"]:
                scan_pdf(src / u["file"], folder / u["file"], f"{name}/{u['file']}")
        case.pop("design", None)  # these are not part of the stress report
        case |= {"sequence_id": name, "scanned_from": f"data/eval/stress/{source}",
                 "description": "Scanned copy. " + case["description"]}
        key["sequence_id"] = name
        (folder / "case.json").write_text(json.dumps(case, indent=2) + "\n")
        (folder / "answer_key.json").write_text(json.dumps(key, indent=2) + "\n")
        print(f"wrote {folder.relative_to(REPO)}")


if __name__ == "__main__":
    main()
