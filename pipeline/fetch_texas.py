"""Download the full Texas DOT bid tabulations feed to data/raw/. Download only, no parsing.

Run from the repository root:  python -m pipeline.fetch_texas

Needs the SEC_USER_AGENT environment variable (name and email), which is sent as the contact.
The files land in their final folder only if every check passes. The feed's row count and
last-updated time are read before and after the download; if either changed, it starts over.
"""
import csv
import hashlib
import json
import os
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

DATASET = "de7b-7dna"
BASE = "https://data.texas.gov"
PAGE_SIZE = 50_000
PAUSE = 1.5             # seconds between requests; the site's robots.txt asks for at least 1
MAX_FAILURES = 3        # per request, then stop
MAX_RUNS = 3            # full restarts allowed if the feed changes mid-download
RAW = Path("data/raw")


class FetchError(Exception):
    pass


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def download(client, path, dest, params=None):
    """Save one response body to dest and return its manifest entry."""
    for failure in range(1, MAX_FAILURES + 1):
        time.sleep(PAUSE)
        try:
            with client.stream("GET", path, params=params) as r:
                if r.status_code == 200:
                    digest, size = hashlib.sha256(), 0
                    with open(dest, "wb") as f:
                        for chunk in r.iter_bytes():
                            f.write(chunk)
                            digest.update(chunk)
                            size += len(chunk)
                    return {"file": dest.name, "url": str(r.url), "downloaded_at": now(),
                            "bytes": size, "sha256": digest.hexdigest(),
                            "etag": r.headers.get("etag"),
                            "last_modified": r.headers.get("last-modified")}
                problem = f"HTTP {r.status_code}"
                if r.status_code not in (429, 500, 502, 503, 504):
                    raise FetchError(f"{problem} for {r.url}")
        except httpx.TransportError as e:
            problem = repr(e)
        print(f"  failure {failure} of {MAX_FAILURES}: {problem}", flush=True)
        if failure < MAX_FAILURES:
            time.sleep(30 * 2 ** (failure - 1))
    raise FetchError(f"stopped after {MAX_FAILURES} failures: {path} {params}")


def feed_state(client, folder, label):
    """Save the feed's metadata and row count; return both files' entries and the state."""
    meta = folder / f"metadata_{label}.json"
    count = folder / f"count_{label}.json"
    entries = [download(client, f"/api/views/{DATASET}.json", meta),
               download(client, f"/resource/{DATASET}.json", count, {"$select": "count(*) as n"})]
    details = json.loads(meta.read_text())
    state = {"rows": int(json.loads(count.read_text())[0]["n"]),
             "rows_updated_at": details["rowsUpdatedAt"]}
    return entries, state, [c["fieldName"] for c in details["columns"]]


def read_ids(path):
    """Return a page's header and row IDs."""
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        header = next(reader)
        return header, [row[header.index(":id")] for row in reader]


def fetch_once(client, folder):
    """Download every page. Return (manifest entries, checks, state before, state after)."""
    entries, before, columns = feed_state(client, folder, "before")
    print(f"feed before: {before}", flush=True)
    ids, headers, offset = [], set(), 0
    while True:
        dest = folder / f"page_{offset // PAGE_SIZE + 1:03d}.csv"
        entry = download(client, f"/resource/{DATASET}.csv", dest,
                         {"$select": ":*,*", "$order": ":id",
                          "$limit": PAGE_SIZE, "$offset": offset})
        header, page_ids = read_ids(dest)
        entry["rows"] = len(page_ids)
        entries.append(entry)
        headers.add(tuple(header))
        ids += page_ids
        print(f"  {dest.name}: {len(page_ids):,} rows, {entry['bytes'] / 1e6:.1f} MB", flush=True)
        if len(page_ids) < PAGE_SIZE:
            break
        offset += PAGE_SIZE
    after_entries, after, _ = feed_state(client, folder, "after")
    print(f"feed after:  {after}", flush=True)
    entries += after_entries
    checks = {
        "rows downloaded equal the feed's row count": len(ids) == before["rows"],
        "every row ID is unique": len(set(ids)) == len(ids),
        "every page has the same header": len(headers) == 1,
        "every column in the feed's metadata was downloaded":
            all(set(columns) <= set(h) for h in headers),
        "every file on disk matches its SHA-256": all(
            hashlib.sha256((folder / e["file"]).read_bytes()).hexdigest() == e["sha256"]
            for e in entries),
    }
    return entries, checks, before, after


def backfill(client, raw=RAW):
    final = raw / "texas" / f"backfill-{datetime.now():%Y-%m-%d}"
    if final.exists():
        raise FetchError(f"{final} already exists; raw files are never overwritten")
    partial = final.with_name(final.name + ".partial")
    for run in range(1, MAX_RUNS + 1):
        shutil.rmtree(partial, ignore_errors=True)
        partial.mkdir(parents=True)
        entries, checks, before, after = fetch_once(client, partial)
        if before == after:
            break
        print(f"the feed changed during run {run}; starting over", flush=True)
    else:
        raise FetchError(f"the feed changed during all {MAX_RUNS} runs")

    for name, passed in checks.items():
        print(f"{'PASS' if passed else 'FAIL'}  {name}")
    if not all(checks.values()):
        raise FetchError(f"checks failed; files left in {partial} for inspection")

    partial.rename(final)
    with open(raw / "manifest.jsonl", "a") as f:
        for entry in entries:
            entry["file"] = str((final / entry["file"]).relative_to(raw))
            f.write(json.dumps(entry) + "\n")
    summary = {"source": f"{BASE} dataset {DATASET}", "finished_at": now(),
               "feed_before": before, "feed_after": after, "checks": checks}
    (final / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(f"saved {before['rows']:,} rows to {final}")
    return final


def main():
    contact = os.environ.get("SEC_USER_AGENT")
    if not contact:
        sys.exit("SEC_USER_AGENT is not set (name and email)")
    headers = {"User-Agent": f"portfolio-bid-data/0.1 ({contact})"}
    with httpx.Client(base_url=BASE, headers=headers, timeout=httpx.Timeout(30, read=300)) as client:
        try:
            backfill(client)
        except FetchError as e:
            sys.exit(f"FAILED: {e}")


if __name__ == "__main__":
    main()
