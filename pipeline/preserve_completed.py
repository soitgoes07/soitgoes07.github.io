"""Keep an untouched copy of TxDOT's completed-project Excel files, before anything else happens to them.

Run from the repository root:  python -m pipeline.preserve_completed   (checks_completed also runs it first)

"Untouched" means two things for an Excel file:
  1. The file itself, byte for byte, in data/raw/, checked against its SHA-256 on every load.
  2. One read-only table per file in data/source/txdot_completed/, with every cell that holds a value or a
     formula, on every sheet, including hidden ones. The text is read straight from the file's own XML, so an
     amount is never turned into a floating-point number.
Hidden sheets are kept here only. Nothing from them is used or published.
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
from xml.etree import ElementTree

from pipeline.parse_texas import RAW as TEXAS_RAW
from pipeline.parse_texas import ParseError
from pipeline.preserve_texas import content, content_hash

RAW = TEXAS_RAW.parents[1]
SOURCE = Path("data/source/txdot_completed")
COLUMNS = ["sheet", "sheet_state", "row", "column", "row_hidden", "column_hidden", "type", "number_format",
           "formula", "formula_details", "stored"]
M = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def files(raw=RAW):
    """[(path, manifest entry)] for every completed-project file, each checked against its SHA-256."""
    listed = [json.loads(x) for x in (raw / "manifest.jsonl").read_text().splitlines()]
    listed = {e["file"]: e for e in listed if e["file"].startswith("txdot_completed/")}
    found = {str(p.relative_to(raw)) for p in (raw / "txdot_completed").glob("*.xlsx")}
    if not listed or found != set(listed):
        raise ParseError(f"files don't match the manifest: {sorted(found ^ set(listed)) or 'none listed'}")
    for name, e in listed.items():
        if hashlib.sha256((raw / name).read_bytes()).hexdigest() != e["sha256"]:
            raise ParseError(f"{name} doesn't match its SHA-256 in the manifest")
    return [(raw / name, e) for name, e in sorted(listed.items())]


def text_of(node):
    """A string's text, joining formatted runs and skipping pronunciation notes."""
    return "".join(t.text or "" for child in node for t in (
        [child] if child.tag == M + "t" else child.findall(M + "t") if child.tag == M + "r" else []))


def number_of(column):
    n = 0
    for letter in column:
        n = n * 26 + ord(letter) - 64
    return n


def formats(book):
    """The number format of each cell style: the file's own code, or Excel's built-in number for it."""
    root = ElementTree.fromstring(book.read("xl/styles.xml"))
    own = {f.get("numFmtId"): f.get("formatCode") for f in root.iter(M + "numFmt")}
    return [own.get(x.get("numFmtId"), f"built-in {x.get('numFmtId')}") for x in root.find(M + "cellXfs")]


def cells(path):
    """Every cell with a value or formula, as rows of text matching COLUMNS."""
    with zipfile.ZipFile(path) as book:
        root = ElementTree.fromstring(book.read("xl/workbook.xml"))
        properties = root.find(M + "workbookPr")
        if properties is not None and properties.get("date1904") in ("1", "true"):
            raise ParseError(f"{path.name} counts dates from 1904")
        links = {x.get("Id"): x.get("Target") for x in ElementTree.fromstring(book.read("xl/_rels/workbook.xml.rels"))}
        shared = "xl/sharedStrings.xml"         # absent if a workbook keeps its text in the cells
        strings = ([text_of(s) for s in ElementTree.fromstring(book.read(shared)).findall(M + "si")]
                   if shared in book.namelist() else [])
        styles = formats(book)
        for sheet in root.find(M + "sheets"):
            target = links[sheet.get(R + "id")]
            page = ElementTree.fromstring(book.read(target.lstrip("/") if target[0] == "/" else f"xl/{target}"))
            hidden = [(int(c.get("min")), int(c.get("max"))) for c in page.iter(M + "col")
                      if c.get("hidden") in ("1", "true")]
            for row in page.iter(M + "row"):
                for c in row.findall(M + "c"):
                    value, formula, inline = c.find(M + "v"), c.find(M + "f"), c.find(M + "is")
                    if value is None and formula is None and inline is None:
                        continue
                    kind = c.get("t", "n")
                    stored = (text_of(inline) if inline is not None else "" if value is None
                              else strings[int(value.text)] if kind == "s" else value.text or "")
                    column = re.match("[A-Z]+", c.get("r"))[0]
                    where = number_of(column)
                    yield [sheet.get("name"), sheet.get("state", "visible"), row.get("r"), column,
                           "yes" if row.get("hidden") in ("1", "true") else "",
                           "yes" if any(a <= where <= b for a, b in hidden) else "",
                           kind, styles[int(c.get("s", 0))], "" if formula is None else formula.text or "",
                           "" if formula is None or not formula.attrib else json.dumps(dict(sorted(formula.items()))),
                           stored]


def as_csv(path):
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(COLUMNS)
    writer.writerows(cells(path))
    return out.getvalue().encode()


def preserve_file(job):
    """Write one file's table once; after that, check it still equals the Excel file."""
    path, out = job
    table = out / f"{path.stem}.cells.csv.gz"
    received = as_csv(path)
    if table.exists():
        if content_hash(content(table)) != hashlib.sha256(received).hexdigest():
            raise ParseError(f"{table} differs from the Excel file it was made from; not overwritten")
        return table
    partial = table.with_name(table.name + ".partial")
    try:
        with open(partial, "wb") as f, gzip.GzipFile("", "wb", 5, f, mtime=0) as z:
            z.write(received)
        partial.chmod(0o444)
        partial.rename(table)
    finally:
        partial.unlink(missing_ok=True)
    return table


def preserve(raw=RAW, out=SOURCE):
    """[(untouched table, manifest entry)] for every file."""
    listed = files(raw)
    out.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(4) as pool:
        tables = list(pool.map(preserve_file, [(path, out) for path, _ in listed]))
    return [(table, entry) for table, (_, entry) in zip(tables, listed)]


def read_cells(table):
    with gzip.open(table, "rt", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def main():
    try:
        for table, _ in preserve():
            print(f"{table}: {len(read_cells(table)):,} cells")
    except ParseError as e:
        sys.exit(f"FAILED: {e}")


if __name__ == "__main__":
    main()
