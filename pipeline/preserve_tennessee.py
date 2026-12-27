"""Keep an untouched copy of Tennessee DOT's PDFs, before anything else happens to them.

Run from the repository root:  python -m pipeline.preserve_tennessee   (checks_tennessee also runs it first)

Works like preserve_oregon.py: the file itself stays byte for byte in data/raw/, and one read-only table per PDF in
data/source/tennessee/ holds every word with its page and position. Both are checked against their SHA-256 on every load.
"""
import hashlib
import sys
from pathlib import Path

import pdfplumber

from pipeline import preserve_oregon as po
from pipeline.parse_texas import ParseError
from pipeline.preserve_oregon import RAW, WORD_COLUMNS, text_table
from pipeline.save_tennessee import entries

SOURCE = Path("data/source/tennessee")
WORDS = dict(x_tolerance=1.5, y_tolerance=2)


def files(raw=RAW):
    """[manifest entry] for every Tennessee file, each checked against its SHA-256."""
    listed = {e["file"]: e for kind in (".pdf", ".html") for e in entries(raw, kind)}
    found = {str(p.relative_to(raw)) for kind in ("*.pdf", "*.html") for p in (raw / "tennessee").rglob(kind)}
    if not listed or found != set(listed):
        raise ParseError(f"files don't match the manifest: {sorted(found ^ set(listed))[:5] or 'none listed'}")
    for name, e in listed.items():
        if hashlib.sha256((raw / name).read_bytes()).hexdigest() != e["sha256"]:
            raise ParseError(f"{name} doesn't match its SHA-256 in the manifest")
    return [e for _, e in sorted(listed.items())]


def read_pdf(path):
    """(table, facts): every word in the PDF, and how many characters and other marks (lines, shapes, pictures) each page has."""
    rows, characters, marks = [], [], []
    with pdfplumber.open(path) as pdf:
        for number, page in enumerate(pdf.pages, 1):
            characters.append(len(page.chars))
            marks.append(len(page.curves) + len(page.rects) + len(page.lines) + len(page.images))
            rows += [[number, w["text"], *(f"{w[k]:.2f}" for k in ("x0", "x1", "top", "bottom"))] for w in page.extract_words(**WORDS)]
            page.close()
    return text_table(WORD_COLUMNS, rows), {"pages": len(characters), "characters": characters, "marks": marks, "rows": len(rows)}


def table_of(name, out=SOURCE):
    """'tennessee/2025/2025-12-05/contract_awards.pdf' -> '<out>/2025/2025-12-05/contract_awards.words.csv.gz'."""
    inside = Path(*Path(name).parts[1:])
    return out / inside.with_name(f"{inside.stem}.words.csv.gz")


def reader_of(name):
    return read_pdf


def preserve(raw=RAW, out=SOURCE, reread=False):
    return po.preserve(raw, out, reread, files, table_of, reader_of)


def read_table(line, out=SOURCE):
    return po.read_table(line, out)


def main():
    try:
        index = preserve(reread="--reread" in sys.argv)
    except ParseError as e:
        sys.exit(f"FAILED: {e}")
    for name, x in index.items():
        print(f"{name}: {x['pages']:,} pages, {x['rows']:,} words" + (f"; couldn't open it: {x['error']}" if x.get("error") else ""))


if __name__ == "__main__":
    main()
