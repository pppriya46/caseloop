"""Text from scanned pages, with Tesseract (stretch goal, agreed Nov 30).

Used only for PDF pages that have no text of their own. Each such page is drawn as an
image and read by the `tesseract` program (in the Docker image; `brew install tesseract`
on a Mac). Without it nothing changes: those pages stay empty and the document is no_text.

OCR can misread characters, so these pages are marked {"ocr": true}: quotes are compared
a little more loosely (issues.quote_on_page) and the reviewer is told to check the original.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from io import BytesIO

import pypdfium2 as pdfium

from caseloop.core.log import get_logger

DPI = 300
MAX_PIXELS_PER_SIDE = 5000
# 11 = "sparse text". The default mode (3) sometimes skipped a short address block: 7 of 351
# name, address, date and ID lines were misread on test scans, against none with mode 11.
PAGE_MODE = "11"
MAX_OCR_PAGES = 10  # this runs during the upload request; about 1-2 s per page
PAGE_TIMEOUT_S = 30
UPLOAD_BUDGET_S = 60  # all scans of one upload together; the web app waits 120 s

log = get_logger("caseloop.ocr")
_pdfium_lock = threading.Lock()  # PDFium must not be used from two threads at once


def available() -> bool:
    return shutil.which("tesseract") is not None


def _render(data: bytes, page_numbers: list[int]) -> list[tuple[int, bytes]]:
    out = []
    with _pdfium_lock:
        pdf = pdfium.PdfDocument(data)
        try:
            for n in page_numbers:
                page = pdf[n - 1]
                scale = min(DPI / 72, MAX_PIXELS_PER_SIDE / max(page.get_size()))
                buf = BytesIO()
                page.render(scale=scale, grayscale=True).to_pil().save(buf, "PNG", dpi=(DPI, DPI))
                out.append((n, buf.getvalue()))
        finally:
            pdf.close()
    return out


def _read(image: bytes, timeout: float) -> str:
    p = subprocess.run(["tesseract", "stdin", "stdout", "-l", "eng", "--dpi", str(DPI), "--psm", PAGE_MODE],
                       input=image, capture_output=True, timeout=timeout,
                       env={**os.environ, "OMP_THREAD_LIMIT": "1"}, check=True)
    return p.stdout.decode("utf-8", "replace").replace("\x0c", "").replace("\x00", "").strip()


def ocr_pages(data: bytes, page_numbers: list[int], deadline: float) -> tuple[dict[int, str], bool]:
    """({page number: text}, complete). Never raises.

    complete is False when some page was not read (too many pages, out of time, an error).
    The caller then treats the document as unreadable: a person checks it, and the agent
    never judges half a document. Without Tesseract nothing is tried: ({}, True).
    """
    if not page_numbers or not available():
        return {}, True
    out: dict[int, str] = {}
    try:
        if len(page_numbers) > MAX_OCR_PAGES:
            raise ValueError(f"more than {MAX_OCR_PAGES} scanned pages")
        for n in page_numbers:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError("no time left for this upload")
            [(_, image)] = _render(data, [n])
            out[n] = _read(image, min(PAGE_TIMEOUT_S, left))
    except Exception as exc:  # noqa: BLE001  (a bad image, a timeout, a missing language file)
        log.warning("ocr_incomplete", asked=len(page_numbers), read=len(out), error=type(exc).__name__)
        return out, False
    log.info("ocr_done", pages=len(out))
    return out, True
