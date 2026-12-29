"""Keep an untouched copy of the FP&A case study's SEC filings, before anything else happens to them.

Run from the repository root:  python -m pipeline.preserve_fpa      (checks_fpa also runs it first)

"Untouched" means two things, as for the completed-project files:
  1. The file itself, byte for byte, in data/raw/sec/, checked against its SHA-256 on every load.
  2. One read-only table per file in data/source/sec_fpa/. For a web page that's every table cell and every piece of
     text, with the characters exactly as they appear. For tagged data it's every fact with all its details.
Everything we calculate lives in data/clean/, never here.
"""
import csv
import gzip
import hashlib
import io
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree

from pipeline.fetch_fpa import filings
from pipeline.fetch_texas import RAW
from pipeline.parse_texas import ParseError
from pipeline.preserve_texas import content, content_hash

SOURCE = Path("data/source/sec_fpa")
COLUMNS = {".htm": ["block", "table", "row", "column", "position", "span", "hidden", "text"],
           ".json": ["taxonomy", "tag", "unit", "fact"],
           ".xml": ["n", "tag", "attributes", "text"]}
BLOCKS = {"p", "div", "li", "tr", "td", "th", "table", "h1", "h2", "h3", "h4", "h5", "h6", "br", "hr", "body", "ul", "ol"}
VOID = {"br", "hr", "img", "meta", "link", "input", "col", "area", "base", "wbr"}
CLOSED_BY = {"td": {"td", "th"}, "th": {"td", "th"}, "tr": {"td", "th", "tr"}, "p": {"p"}, "li": {"li"}}


class Page(HTMLParser):
    """Every piece of text with its place: the table, row and cell it's in, or none. Nested tables keep their own."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows, self.parts, self.stack, self.tables = [], [], [], []     # tables: [number, row, column, position, span]
        self.block = self.count = 0

    def place(self):
        return self.tables[-1] if self.tables else ["", "", "", "", ""]

    def flush(self):
        text = "".join(self.parts)
        self.parts = []
        if text.strip():
            self.block += 1
            hidden = "yes" if any(h for _, h in self.stack) else ""
            self.rows.append([self.block, *self.place(), hidden, text])

    def handle_starttag(self, tag, attrs):
        if tag in BLOCKS:
            self.flush()
        # A new cell or row ends one left open, but never one outside the current table.
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == "table" or tag not in CLOSED_BY:
                break
            if self.stack[i][0] in CLOSED_BY[tag]:
                del self.stack[i:]
        if tag not in VOID:
            style = (dict(attrs).get("style") or "").replace(" ", "").lower()
            self.stack.append((tag, "display:none" in style))
        if tag == "table":
            self.count += 1
            self.tables.append([self.count, 0, 0, 1, 0])
        elif tag == "tr" and self.tables:
            self.tables[-1][1:] = [self.tables[-1][1] + 1, 0, 1, 0]
        elif tag in ("td", "th") and self.tables:
            _, _, column, position, span = self.tables[-1]      # position counts the columns wide cells cover
            self.tables[-1][2:] = [column + 1, position + span, int(dict(attrs).get("colspan") or 1)]

    def handle_startendtag(self, tag, attrs):
        if tag in BLOCKS:
            self.flush()

    def handle_endtag(self, tag):
        if tag in BLOCKS:
            self.flush()
        at = next((i for i in range(len(self.stack) - 1, -1, -1) if self.stack[i][0] == tag), None)
        if at is not None:
            del self.stack[at:]
        if tag == "table" and self.tables:
            self.tables.pop()

    def handle_data(self, data):
        if not any(tag in ("script", "style", "title") for tag, _ in self.stack):
            self.parts.append(data)


def page_rows(path):
    page = Page()
    page.feed(path.read_text(encoding="utf-8"))
    page.close()
    page.flush()
    return page.rows


def fact_rows(path):
    facts = json.loads(path.read_text(), parse_float=str)["facts"]          # str: a number is never re-rounded
    return [[taxonomy, tag, unit, json.dumps(fact, sort_keys=True)] for taxonomy, tags in facts.items()
            for tag, about in tags.items() for unit, listed in about["units"].items() for fact in listed]


def tagged_rows(path):
    return [[i, e.tag, json.dumps(dict(sorted(e.attrib.items()))), e.text or ""]
            for i, e in enumerate(ElementTree.parse(path).iter())]


READERS = {".htm": page_rows, ".json": fact_rows, ".xml": tagged_rows}


def files(raw=RAW, listed=None):
    """[(path, manifest entry, filing)], each checked against its SHA-256."""
    entries = {e["file"]: e for e in map(json.loads, (raw / "manifest.jsonl").read_text().splitlines())}
    out = []
    for filing in filings() if listed is None else listed:
        name = f"sec/{filing['file']}"
        if name not in entries:
            raise ParseError(f"{name} isn't in the manifest; run python -m pipeline.fetch_fpa")
        if entries[name]["url"] != filing["url"]:
            raise ParseError(f"{name} came from {entries[name]['url']}, not the address in fpa_filings.json")
        if hashlib.sha256((raw / name).read_bytes()).hexdigest() != entries[name]["sha256"]:
            raise ParseError(f"{name} doesn't match its SHA-256 in the manifest")
        out.append((raw / name, entries[name], filing))
    return out


def as_csv(path):
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(COLUMNS[path.suffix])
    writer.writerows(READERS[path.suffix](path))
    return out.getvalue().encode()


def preserve_file(job):
    """Write one file's table once; after that, check it still equals the filing. Returns its path."""
    path, out = job
    table = out / f"{path.stem}.csv.gz"
    received = as_csv(path)
    if table.exists():
        if content_hash(content(table)) != hashlib.sha256(received).hexdigest():
            raise ParseError(f"{table} differs from the filing it was made from; not overwritten")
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


def preserve(raw=RAW, out=SOURCE, listed=None):
    """[(untouched table, manifest entry, filing)] for every filing."""
    found = files(raw, listed)
    out.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(4) as pool:
        tables = list(pool.map(preserve_file, [(path, out) for path, _, _ in found]))
    return [(table, entry, filing) for table, (_, entry, filing) in zip(tables, found)]


def read(table):
    csv.field_size_limit(sys.maxsize)
    with gzip.open(table, "rt", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def main():
    try:
        for table, _, _ in preserve():
            print(f"{table}: {len(read(table)):,} rows")
    except ParseError as e:
        sys.exit(f"FAILED: {e}")


if __name__ == "__main__":
    main()
