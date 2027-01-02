"""Download what the 2027 airfare forecast needs, to data/raw/airfares/. Download only, no parsing.

Run from the repository root:  python -m pipeline.fetch_airfares

  U.S. DOT   every row and column of the city-pair fares (data.transportation.gov, yj5y-b2ir), 1996 on
  FRED       weekly jet fuel prices and the monthly airfare price index, each with its series page for the release date
  EIA        the energy outlook released December 8, 2026, and no other edition: the PDF, whose Table 2 prints jet
             fuel prices by quarter, and the workbook, which has them by month

If today's pull is already saved, only single files missing from it are added.

Needs the SEC_USER_AGENT environment variable (name and email), which is sent as the contact. The files land in
their final folder only if every check passes, and nothing already saved is ever overwritten.
"""
import hashlib
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

import httpx

from pipeline.fetch_texas import RAW, FetchError, download, read_ids

DATASET = "yj5y-b2ir"
DOT = "https://data.transportation.gov"
PAGE_SIZE = 50_000
FRED = "https://fred.stlouisfed.org"
SERIES = ("WJFUELUSGULF", "CUUR0000SETG01")
EIA = "https://www.eia.gov/outlooks/steo/archives/"
SINGLE = {name: url for s in SERIES for name, url in ((f"{s}.csv", f"{FRED}/graph/fredgraph.csv?id={s}"),
                                                      (f"{s}_page.html", f"{FRED}/series/{s}"))}
SINGLE |= {"dec26_base.xlsx": EIA + "dec26_base.xlsx", "dec26.pdf": EIA + "dec26.pdf"}
STARTS = {f"{s}.csv": f"observation_date,{s}\n".encode() for s in SERIES} | {
    "dec26_base.xlsx": b"PK\x03\x04", "dec26.pdf": b"%PDF"}


def feed_state(client, folder, label):
    """Save the fares table's details and row count. Returns their entries, the state, and the column names."""
    meta, count = folder / f"fares_metadata_{label}.json", folder / f"fares_count_{label}.json"
    entries = [download(client, f"{DOT}/api/views/{DATASET}.json", meta),
               download(client, f"{DOT}/resource/{DATASET}.json", count, {"$select": "count(*) as n"})]
    details = json.loads(meta.read_text())
    state = {"rows": int(json.loads(count.read_text())[0]["n"]), "rows_updated_at": details["rowsUpdatedAt"]}
    return entries, state, {c["fieldName"] for c in details["columns"]}


def fetch_fares(client, folder):
    entries, before, columns = feed_state(client, folder, "before")
    ids, headers = [], set()
    while True:
        dest = folder / f"fares_page_{len(ids) // PAGE_SIZE + 1:03d}.csv"
        entry = download(client, f"{DOT}/resource/{DATASET}.csv", dest,
                         {"$select": ":*,*", "$order": ":id", "$limit": PAGE_SIZE, "$offset": len(ids)})
        header, page_ids = read_ids(dest)
        entry["rows"] = len(page_ids)
        entries.append(entry)
        headers.add(tuple(header))
        ids += page_ids
        print(f"  {dest.name}: {len(page_ids):,} rows", flush=True)
        if len(page_ids) < PAGE_SIZE:
            break
    after_entries, after, _ = feed_state(client, folder, "after")
    checks = {"the fares table didn't change during the download": before == after,
              "fare rows downloaded equal the table's row count": len(ids) == before["rows"],
              "every fare row ID is unique": len(set(ids)) == len(ids),
              "every page has the same header, with every column the table lists":
                  len(headers) == 1 and columns <= set(next(iter(headers)))}
    return entries + after_entries, checks, before


def fetch_single(client, folder, names):
    entries = [download(client, SINGLE[name], folder / name) for name in names]
    checks = {f"{name} is the kind of file it should be":
              (folder / name).read_bytes().replace(b"\r\n", b"\n").startswith(STARTS[name]) for name in names if name in STARTS}
    return entries, checks


def finish(entries, checks, folder, final, raw):
    """Move the files into place and list them in the manifest, only if every check passed."""
    checks["every file on disk matches its SHA-256"] = all(
        hashlib.sha256((folder / e["file"]).read_bytes()).hexdigest() == e["sha256"] for e in entries)
    for name, passed in checks.items():
        print(f"{'PASS' if passed else 'FAIL'}  {name}")
    if not all(checks.values()):
        raise FetchError(f"checks failed; files left in {folder} for inspection")
    final.mkdir(exist_ok=True)
    for entry in entries:
        if (final / entry["file"]).exists():
            raise FetchError(f"{final / entry['file']} already exists; raw files are never overwritten")
        (folder / entry["file"]).rename(final / entry["file"])
    folder.rmdir()
    with open(raw / "manifest.jsonl", "a") as f:
        for entry in entries:
            entry["file"] = str((final / entry["file"]).relative_to(raw))
            f.write(json.dumps(entry) + "\n")
    print(f"saved {len(entries)} files to {final}")
    return final


def fetch_all(client, raw=RAW):
    final = raw / "airfares" / f"pull-{datetime.now():%Y-%m-%d}"
    partial = final.with_name(final.name + ".partial")
    shutil.rmtree(partial, ignore_errors=True)
    partial.mkdir(parents=True)
    entries, checks = [], {}
    if not final.exists():
        entries, checks, _ = fetch_fares(client, partial)
    more, more_checks = fetch_single(client, partial, [n for n in SINGLE if not (final / n).exists()])
    return finish(entries + more, checks | more_checks, partial, final, raw)


def main():
    contact = os.environ.get("SEC_USER_AGENT")
    if not contact:
        sys.exit("SEC_USER_AGENT is not set (name and email)")
    headers = {"User-Agent": f"portfolio-bid-data/0.1 ({contact})"}
    with httpx.Client(headers=headers, timeout=httpx.Timeout(30, read=300)) as client:
        try:
            fetch_all(client)
        except FetchError as e:
            sys.exit(f"FAILED: {e}")


if __name__ == "__main__":
    main()
