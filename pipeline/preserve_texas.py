"""Keep one untouched table of the Texas download, before anything else happens to it.

Run from the repository root:  python -m pipeline.preserve_texas      (pipeline.checks also runs it first)

data/source/texas/<pull>.csv.gz holds every row and every column exactly as TxDOT sent them: the downloaded
pages joined byte for byte under one header. Nothing is added, removed, moved or reformatted. The file is
read-only and is never overwritten. Everything we calculate lives in data/clean/, never here.
"""
import csv
import gzip
import hashlib
import json
import sys
from pathlib import Path

from pipeline.parse_texas import RAW, SOURCE_COLUMNS, SYSTEM_COLUMNS, ParseError

SOURCE = Path("data/source/texas")


def pages(folder, start="page_"):
    """The download's bytes, page by page under one header, each page checked against its SHA-256."""
    base = folder.parents[1]
    listed = [json.loads(x) for x in (base / "manifest.jsonl").read_text().splitlines()]
    prefix = f"{folder.relative_to(base)}/{start}"
    hashes = {e["file"]: e["sha256"] for e in listed if e["file"].startswith(prefix)}
    if not hashes:
        raise ParseError(f"the manifest lists no pages in {folder}")
    first = None
    for name in sorted(hashes):
        content = (base / name).read_bytes()
        if hashlib.sha256(content).hexdigest() != hashes[name]:
            raise ParseError(f"{name} doesn't match its SHA-256 in the manifest")
        header, rows = content.split(b"\n", 1)
        if rows and not rows.endswith(b"\n"):
            raise ParseError(f"{name} doesn't end with a complete line")
        if first is None:
            first = header
            yield content
        elif header == first:
            yield rows
        else:
            raise ParseError(f"{name} has different columns from the first page")


def content_hash(chunks):
    digest = hashlib.sha256()
    for chunk in chunks:
        digest.update(chunk)
    return digest.hexdigest()


def content(path):
    with gzip.open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            yield chunk


def preserve(folder=RAW, out=SOURCE):
    """Write the untouched table once; after that, check it still equals the download. Returns its path."""
    path = out / f"{folder.name}.csv.gz"
    if path.exists():
        if content_hash(content(path)) != content_hash(pages(folder)):
            raise ParseError(f"{path} differs from the download it was made from; not overwritten")
        return path
    out.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    try:
        with open(partial, "wb") as f, gzip.GzipFile("", "wb", 5, f, mtime=0) as z:
            for chunk in pages(folder):
                z.write(chunk)
        partial.chmod(0o444)
        partial.rename(path)
    finally:
        partial.unlink(missing_ok=True)
    return path


def fields_that_differ(source, tables):
    """Compare every TxDOT field in the parsed tables with the untouched one, by TxDOT's row ID.

    Returns (rows compared, rows with a changed field or an unknown ID, untouched rows found in no table).
    """
    columns = SYSTEM_COLUMNS + SOURCE_COLUMNS

    def read(path):
        with gzip.open(path, "rt", newline="", encoding="utf-8") as f:
            reader = csv.reader(f)
            header = next(reader)
            where = [header.index(c) for c in columns]
            for row in reader:
                yield row[where[0]], hash(tuple(row[i] for i in where))

    left = dict(read(source))
    compared = changed = 0
    for path in tables:
        for row_id, fields in read(path):
            compared += 1
            changed += left.pop(row_id, None) != fields
    return compared, changed, len(left)


def main():
    try:
        path = preserve()
    except ParseError as e:
        sys.exit(f"FAILED: {e}")
    print(f"{path}: {path.stat().st_size / 1e6:.1f} MB, content SHA-256 {content_hash(content(path))}")


if __name__ == "__main__":
    main()
