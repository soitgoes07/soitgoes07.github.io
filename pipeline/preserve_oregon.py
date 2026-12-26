"""Keep an untouched copy of Oregon DOT's PDFs and spreadsheets, before anything else happens to them.

Run from the repository root:  python -m pipeline.preserve_oregon   (checks_oregon also runs it first)

"Untouched" means two things:
  1. The file itself, byte for byte, in data/raw/, checked against its SHA-256 on every load.
  2. One read-only table per file in data/source/oregon/. For a PDF it holds every word, with its page and its position
     in points from the page's top left. For a spreadsheet it holds every cell, as for TxDOT's Excel files.
Each table is written once. index.jsonl records its SHA-256 beside the SHA-256 of the file it came from, and both are
checked on every load. `--reread` also reads every file again and compares, which takes a few minutes.
"""
import csv
import gzip
import hashlib
import io
import json
import re
import sys
import zipfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pdfplumber

from pipeline.parse_texas import ParseError
from pipeline.preserve_completed import COLUMNS as CELL_COLUMNS
from pipeline.preserve_completed import RAW, cells

SOURCE = Path("data/source/oregon")
WORD_COLUMNS = ["page", "text", "x0", "x1", "top", "bottom"]
WORDS = dict(split_at_punctuation="|", x_tolerance=1.5)     # reads both of ODOT's layouts
TABLE = "BID_ITEM_TBL"          # the spreadsheet's named table
WORKERS = 5


def files(raw=RAW):
    """[manifest entry] for every Oregon file, each checked against its SHA-256."""
    listed = [json.loads(x) for x in (raw / "manifest.jsonl").read_text().splitlines()]
    listed = {e["file"]: e for e in listed if e["file"].startswith("oregon/")}
    found = {str(p.relative_to(raw)) for kind in ("lists/*.txt", "tabulations/*.pdf", "spreadsheets/*.zip")
             for p in (raw / "oregon").glob(kind)}
    if not listed or found != set(listed):
        raise ParseError(f"files don't match the manifest: {sorted(found ^ set(listed))[:5] or 'none listed'}")
    for name, e in listed.items():
        if hashlib.sha256((raw / name).read_bytes()).hexdigest() != e["sha256"]:
            raise ParseError(f"{name} doesn't match its SHA-256 in the manifest")
    return [e for _, e in sorted(listed.items())]


def text_table(columns, rows):
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(columns)
    writer.writerows(rows)
    return out.getvalue().encode()


def read_pdf(path):
    """(table, facts): every word in the PDF, and how many characters each page holds."""
    rows, characters = [], []
    with pdfplumber.open(path) as pdf:
        for number, page in enumerate(pdf.pages, 1):
            characters.append(len(page.chars))
            rows += [[number, w["text"], *(f"{w[k]:.2f}" for k in ("x0", "x1", "top", "bottom"))]
                     for w in page.extract_words(**WORDS)]
    return text_table(WORD_COLUMNS, rows), {"pages": len(characters), "characters": characters, "rows": len(rows)}


def read_workbook(path):
    """(table, facts): every cell in the one workbook inside a yearly .zip, and where its named table is."""
    with zipfile.ZipFile(path) as z:
        books = [n for n in z.namelist() if n.lower().endswith((".xlsx", ".xlsm")) and "__MACOSX" not in n]
        if len(books) != 1:
            raise ParseError(f"{path.name} holds {len(books)} workbooks")
        inside = io.BytesIO(z.read(books[0]))
    inside.name = books[0]
    with zipfile.ZipFile(inside) as book:
        tables = [book.read(n).decode() for n in book.namelist() if re.fullmatch(r"xl/tables/[^/]+\.xml", n)]
    where = [re.search(r'\bref="([^"]+)"', t)[1] for t in tables if re.search(rf'\bname="{TABLE}"', t)]
    if len(where) != 1:
        raise ParseError(f"{path.name} has {len(where)} tables named {TABLE}")
    rows = list(cells(inside))
    return text_table(CELL_COLUMNS, rows), {"workbook": books[0], "range": where[0], "rows": len(rows)}


def table_of(name, out=SOURCE):
    kind, file = name.split("/")[1:]
    return out / kind / f"{Path(file).stem}.{'words' if kind == 'tabulations' else 'cells'}.csv.gz"


def reader_of(name):
    return read_pdf if name.endswith(".pdf") else read_workbook


def read_one(job):
    """Read one file. Save its table if it's new; otherwise compare. Returns its index line."""
    raw, out, entry, table, reader = job
    try:
        received, facts = reader(raw / entry["file"])
    except ParseError:
        raise
    except Exception as e:                      # a damaged PDF: recorded, then quarantined by the parser
        received, facts = text_table(WORD_COLUMNS, []), {"pages": 0, "characters": [], "rows": 0, "error": repr(e)[:200]}
    if not table.exists():
        table.parent.mkdir(parents=True, exist_ok=True)
        partial = table.with_name(table.name + ".partial")
        try:
            with open(partial, "wb") as f, gzip.GzipFile("", "wb", 5, f, mtime=0) as z:
                z.write(received)
            partial.chmod(0o444)
            partial.rename(table)
        finally:
            partial.unlink(missing_ok=True)
    elif gzip.decompress(table.read_bytes()) != received:
        raise ParseError(f"{table} differs from the file it was made from; not overwritten")
    return {"file": entry["file"], "sha256": entry["sha256"], "table": str(table.relative_to(out)),
            "table_sha256": hashlib.sha256(table.read_bytes()).hexdigest(), **facts}


def preserve(raw=RAW, out=SOURCE, reread=False, files=files, table_of=table_of, reader_of=reader_of):
    """{file: index line} for every PDF and spreadsheet, after checking both sides of each copy.

    Another state passes its own list of files, table names and reader (see preserve_washington.py).
    """
    entries = [e for e in files(raw) if "/lists/" not in e["file"]]
    path = out / "index.jsonl"
    index = {x["file"]: x for x in map(json.loads, path.read_text().splitlines())} if path.exists() else {}
    for e in entries:
        have = index.get(e["file"])
        if have and (have["sha256"] != e["sha256"] or not (out / have["table"]).exists()
                     or hashlib.sha256((out / have["table"]).read_bytes()).hexdigest() != have["table_sha256"]):
            raise ParseError(f"{e['file']}: its untouched table changed or is missing")
    jobs = [(raw, out, e, table_of(e["file"], out), reader_of(e["file"])) for e in entries if reread or e["file"] not in index]
    if jobs:
        out.mkdir(parents=True, exist_ok=True)
        with ProcessPoolExecutor(WORKERS) as pool:
            for line in pool.map(read_one, jobs, chunksize=4):
                if line["file"] not in index:
                    index[line["file"]] = line
                    with open(path, "a") as f:
                        f.write(json.dumps(line) + "\n")
                elif index[line["file"]] != line:
                    raise ParseError(f"{line['file']} reads differently than when it was preserved")
    return {e["file"]: index[e["file"]] for e in entries}


def read_table(line, out=SOURCE):
    with gzip.open(out / line["table"], "rt", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def main():
    try:
        index = preserve(reread="--reread" in sys.argv)
    except ParseError as e:
        sys.exit(f"FAILED: {e}")
    pdfs = [x for f, x in index.items() if f.endswith(".pdf")]
    print(f"{len(pdfs)} PDFs, {sum(x['pages'] for x in pdfs):,} pages, {sum(x['rows'] for x in pdfs):,} words")
    for x in pdfs:
        if x.get("error"):
            print(f"  couldn't open {x['file']}: {x['error']}")
    for f, x in index.items():
        if f.endswith(".zip"):
            print(f"{f}: {x['rows']:,} cells, table at {x['range']}")


if __name__ == "__main__":
    main()
