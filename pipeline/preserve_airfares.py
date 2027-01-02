"""Keep one untouched table of each download behind the airfare forecast, before anything else happens to it.

Run from the repository root:  python -m pipeline.preserve_airfares      (checks_airfares also runs it first)

data/source/airfares/<pull>/ holds, read-only and never overwritten:
  fares.csv.gz           every row and column the Department of Transportation sent, the pages joined under one header
  WJFUELUSGULF.csv.gz    FRED's file, byte for byte
  CUUR0000SETG01.csv.gz  FRED's file, byte for byte
  outlook_cells.csv.gz   every filled cell of every sheet of EIA's workbook: sheet, row, column, and the value as stored
  outlook_text.csv.gz    every line of text in the PDF of the same edition: page, line, text
Everything we calculate lives in data/clean/, never here.
"""
import csv
import gzip
import hashlib
import io
import json
import sys
from pathlib import Path

import pdfplumber
from openpyxl import load_workbook

from pipeline.fetch_airfares import SERIES, SINGLE
from pipeline.parse_texas import ParseError
from pipeline.preserve_texas import content, content_hash, pages

PULL = Path("data/raw/airfares/pull-2027-01-01")       # the forecast is built from this download and no other
SOURCE = Path("data/source/airfares")
WORKBOOK, PDF = "dec26_base.xlsx", "dec26.pdf"


def manifest(pull=PULL):
    """{file name: manifest entry} for the pull, every file checked against its SHA-256."""
    raw = pull.parents[1]
    entries = [json.loads(x) for x in (raw / "manifest.jsonl").read_text().splitlines()]
    found = {Path(e["file"]).name: e for e in entries if Path(e["file"]).parent == pull.relative_to(raw)}
    for name, e in found.items():
        if hashlib.sha256((pull / name).read_bytes()).hexdigest() != e["sha256"]:
            raise ParseError(f"{name} doesn't match its SHA-256 in the manifest")
    missing = {*SINGLE, "fares_page_001.csv"}
    if missing - set(found):
        raise ParseError(f"not in the manifest: {sorted(missing - set(found))}; run python -m pipeline.fetch_airfares")
    return found


def as_csv(header, rows):
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    yield out.getvalue().encode()


def workbook_cells(path):
    return as_csv(["sheet", "row", "column", "value"], (
        [sheet.title, r, c, v] for sheet in load_workbook(path, read_only=True, data_only=True).worksheets
        for r, row in enumerate(sheet.iter_rows(values_only=True), 1) for c, v in enumerate(row, 1) if v is not None))


def pdf_lines(path):
    with pdfplumber.open(path) as pdf:
        return as_csv(["page", "line", "text"], [
            [p, n, text] for p, page in enumerate(pdf.pages, 1)
            for n, text in enumerate((page.extract_text() or "").split("\n"), 1)])


def write_once(path, received):
    """received: a function that gives the bytes. Written once; after that, the saved table must still equal them."""
    if path.exists():
        if content_hash(content(path)) != content_hash(received()):
            raise ParseError(f"{path} differs from the download it was made from; not overwritten")
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    try:
        with open(partial, "wb") as f, gzip.GzipFile("", "wb", 5, f, mtime=0) as z:
            for chunk in received():
                z.write(chunk)
        partial.chmod(0o444)
        partial.rename(path)
    finally:
        partial.unlink(missing_ok=True)
    return path


def preserve(pull=PULL, out=SOURCE):
    """{name: untouched table}"""
    manifest(pull)
    folder = out / pull.name
    tables = {"fares": write_once(folder / "fares.csv.gz", lambda: pages(pull, "fares_page_")),
              "outlook_cells": write_once(folder / "outlook_cells.csv.gz", lambda: workbook_cells(pull / WORKBOOK)),
              "outlook_text": write_once(folder / "outlook_text.csv.gz", lambda: pdf_lines(pull / PDF))}
    for s in SERIES:
        tables[s] = write_once(folder / f"{s}.csv.gz", lambda s=s: iter([(pull / f"{s}.csv").read_bytes()]))
    return tables


def main():
    try:
        for name, path in preserve().items():
            print(f"{path}: {sum(c.count(b'\n') for c in content(path)) - 1:,} rows")
    except ParseError as e:
        sys.exit(f"FAILED: {e}")


if __name__ == "__main__":
    main()
