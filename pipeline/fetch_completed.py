"""Download TxDOT's completed-project files to data/raw/txdot_completed/. Download only, no parsing.

Run from the repository root:  python -m pipeline.fetch_completed

TxDOT publishes one Excel file per half year, and every file from March 2017 on stays online. This asks for each
one only if it changed since the copy in the manifest, then for the next file due. Nothing is overwritten: if TxDOT
replaces a file, the new version is saved beside the old one with its date in the name.
Needs the SEC_USER_AGENT environment variable (name and email), which is sent as the contact.
"""
import hashlib
import io
import json
import os
import sys
import time
import zipfile
from datetime import date
from pathlib import Path
from urllib.robotparser import RobotFileParser

import httpx

from pipeline.fetch_texas import FetchError, now

BASE = "https://www.txdot.gov"
FOLDER = "/content/dam/docs/division/cst/sunset-completed-reports/"
AGENT = "portfolio-bid-data"
PAUSE = 1.5             # seconds between requests
MAX_FAILURES = 3        # per request, then stop
BUSY = (429, 500, 502, 503, 504)
RAW = Path("data/raw")


def names(today):
    """Every file due by today, oldest first: '0301YY' covers March-August, '0901YY' September-February."""
    out = []
    for year in range(2017, today.year + 1):
        out += [(date(year, 9, 1), f"0301{year % 100:02d}"), (date(year + 1, 3, 1), f"0901{year % 100:02d}")]
    return [f"sunset-completed-projects-{name}.xlsx" for ends, name in out if ends <= today]


def get(client, path, headers=None):
    """One polite request. Returns the response for 200, 304 or 404; anything else stops the run."""
    for failure in range(1, MAX_FAILURES + 1):
        time.sleep(PAUSE)
        try:
            r = client.get(path, headers=headers)
            if r.status_code in (200, 304, 404):
                return r
            problem = f"HTTP {r.status_code}"
            if r.status_code not in BUSY:
                raise FetchError(f"{problem} for {r.url}")
        except httpx.TransportError as e:
            problem = repr(e)
        print(f"  failure {failure} of {MAX_FAILURES}: {problem}", flush=True)
        if failure < MAX_FAILURES:
            time.sleep(30 * 2 ** (failure - 1))
    raise FetchError(f"stopped after {MAX_FAILURES} failures: {path}")


def check_robots(client):
    r = get(client, "/robots.txt")
    rules = RobotFileParser()
    rules.parse(r.text.splitlines() if r.status_code == 200 else [])
    if not rules.can_fetch(AGENT, BASE + FOLDER):
        raise FetchError("robots.txt doesn't allow this folder")


def saved(raw):
    """The newest manifest entry for each address."""
    path = raw / "manifest.jsonl"
    entries = [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []
    return {e["url"]: e for e in entries if e["file"].startswith("txdot_completed/")}


def fetch(client, raw=RAW, today=None):
    """Returns {file name: 'unchanged', 'new', 'new version' or 'not published yet'}."""
    today = today or date.today()
    check_robots(client)
    have, results, due = saved(raw), {}, names(today)
    for name in due:
        url = f"{BASE}{FOLDER}{name}"
        old = have.get(url)
        headers = {}
        if old and old.get("etag"):
            headers["If-None-Match"] = old["etag"]
        if old and old.get("last_modified"):
            headers["If-Modified-Since"] = old["last_modified"]
        r = get(client, FOLDER + name, headers)
        if r.status_code == 404:
            if old or name != due[-1]:
                raise FetchError(f"{name} is gone from TxDOT's site (404); our copy, if any, is kept")
            results[name] = "not published yet"
            continue
        digest = hashlib.sha256(r.content).hexdigest()
        if r.status_code == 304 or (old and digest == old["sha256"]):
            results[name] = "unchanged"
            continue
        if not zipfile.is_zipfile(io.BytesIO(r.content)):
            raise FetchError(f"{name} isn't an Excel file; nothing saved")
        path = raw / "txdot_completed" / (f"{name[:-5]}__{today}.xlsx" if old else name)
        if path.exists():
            raise FetchError(f"{path} already exists; raw files are never overwritten")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(r.content)
        entry = {"file": f"txdot_completed/{path.name}", "url": url, "downloaded_at": now(), "bytes": len(r.content),
                 "sha256": digest, "etag": r.headers.get("etag"), "last_modified": r.headers.get("last-modified")}
        with open(raw / "manifest.jsonl", "a") as f:
            f.write(json.dumps(entry) + "\n")
        results[name] = "new version" if old else "new"
    return results


def main():
    contact = os.environ.get("SEC_USER_AGENT")
    if not contact:
        sys.exit("SEC_USER_AGENT is not set (name and email)")
    with httpx.Client(base_url=BASE, headers={"User-Agent": f"{AGENT}/0.1 ({contact})"}, timeout=60,
                      follow_redirects=False) as client:
        try:
            for name, result in fetch(client).items():
                print(f"{result:18} {name}")
        except FetchError as e:
            sys.exit(f"FAILED: {e}")


if __name__ == "__main__":
    main()
