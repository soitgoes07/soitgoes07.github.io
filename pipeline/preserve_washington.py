"""Keep an untouched copy of Washington DOT's PDFs, before anything else happens to them.

Run from the repository root:  python -m pipeline.preserve_washington   (checks_washington also runs it first)

Works like preserve_oregon.py: the file itself stays byte for byte in data/raw/, and one read-only table per PDF in
data/source/washington/ holds every word with its page and position. Both are checked against their SHA-256 on every load.
Where WSDOT's columns are too narrow, two amounts can touch ("250,000.001,116,000.00"). They're stored as two words, cut
right after the cents, with each part's own position. No character is changed or left out.
"""
import hashlib
import json
import re
import sys
from pathlib import Path

import pdfplumber

from pipeline import preserve_oregon as po
from pipeline.parse_texas import ParseError
from pipeline.preserve_oregon import RAW, WORD_COLUMNS, text_table

SOURCE = Path("data/source/washington")
AMOUNT = re.compile(r"\(?-?\$?-?[\d,]*\.\d\d\)?")


def files(raw=RAW):
    """[manifest entry] for every Washington file, each checked against its SHA-256."""
    listed = [json.loads(x) for x in (raw / "manifest.jsonl").read_text().splitlines()]
    listed = {e["file"]: e for e in listed if e["file"].startswith("washington/")}
    found = {str(p.relative_to(raw)) for p in (raw / "washington").rglob("*")
             if p.is_file() and p.suffix.lower() in (".pdf", ".html")}
    if not listed or found != set(listed):
        raise ParseError(f"files don't match the manifest: {sorted(found ^ set(listed))[:5] or 'none listed'}")
    for name, e in listed.items():
        if hashlib.sha256((raw / name).read_bytes()).hexdigest() != e["sha256"]:
            raise ParseError(f"{name} doesn't match its SHA-256 in the manifest")
    return [e for _, e in sorted(listed.items())]


def split_touching(words):
    out = []
    for w in words:
        parts = AMOUNT.findall(w["text"])
        if len(parts) < 2 or "".join(parts) != w["text"] or len(w["chars"]) != len(w["text"]):
            out.append(w)
            continue
        at = 0
        for part in parts:
            chars = w["chars"][at:at + len(part)]
            out.append({**w, "text": part, "x0": chars[0]["x0"], "x1": chars[-1]["x1"]})
            at += len(part)
    return out


def read_pdf(path):
    """(table, facts): every word in the PDF, and how many characters and other marks (lines, shapes, pictures) each page has.

    A page with neither is blank. One with marks but no characters holds something we can't read.
    """
    rows, characters, marks = [], [], []
    with pdfplumber.open(path) as pdf:
        for number, page in enumerate(pdf.pages, 1):
            characters.append(len(page.chars))
            marks.append(len(page.curves) + len(page.rects) + len(page.lines) + len(page.images))
            rows += [[number, w["text"], *(f"{w[k]:.2f}" for k in ("x0", "x1", "top", "bottom"))]
                     for w in split_touching(page.extract_words(return_chars=True))]
    return text_table(WORD_COLUMNS, rows), {"pages": len(characters), "characters": characters, "marks": marks, "rows": len(rows)}


def table_of(name, out=SOURCE):
    """'washington/tabulations/2021-10/16A017.pdf' -> '<out>/tabulations/2021-10/16A017.words.csv.gz'."""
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
    print(f"{len(index):,} PDFs, {sum(x['pages'] for x in index.values()):,} pages, {sum(x['rows'] for x in index.values()):,} words")
    for name, x in index.items():
        if x.get("error"):
            print(f"  couldn't open {name}: {x['error']}")


if __name__ == "__main__":
    main()
