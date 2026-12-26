"""Download Oregon DOT's bid tabulation PDFs and yearly bid spreadsheets to data/raw/oregon/. Download only, no parsing.

Run from the repository root:  python -m pipeline.fetch_oregon

First save the two lists from ODOT's pages with oregon_list.js, which says how. This reads the newest of each, asks for
every PDF only if it changed since the copy in the manifest, then for the yearly spreadsheets. Nothing is overwritten:
a replaced file is saved beside the old one with its date in the name. Links that lead nowhere are written to
data/raw/oregon/not_found.jsonl and reported.
Needs the SEC_USER_AGENT environment variable (name and email), which is sent as the contact.
"""
import hashlib
import io
import json
import os
import re
import sys
import zipfile
from datetime import date
from pathlib import Path
from urllib.robotparser import RobotFileParser

import httpx

from pipeline.fetch_completed import AGENT, RAW, get
from pipeline.fetch_texas import FetchError, now

BASE = "https://www.oregon.gov"
PAGES = {"archive": "/odot/Business/Procurement/Pages/Archive.aspx", "current": "/odot/Business/Procurement/Pages/BT.aspx"}
LISTS = "/odot/Business/Procurement/SiteAssets/Lists/Project/"
FOLDERS = {"E>": LISTS + "EditForm/", "N>": LISTS + "NewForm/", "A>": LISTS + "All%20Items/", "B>": LISTS + "AllItems/",
           "D>": "/odot/Business/Procurement/DocsConstr/"}
ALLOWED = ("/odot/Business/Procurement/", "/odot/Business/Estimating/")
FIRST_YEAR = 2021               # the 2020 spreadsheet's link returns "not found"


def read_list(text):
    """[{opened, call, counties, contract, links}] from oregon_list.js, checked against its own count and SHA-256."""
    head = re.match(r"TOTAL (\d+) READ (\d+) SHA ([0-9a-f]{64})\nBEGIN\n(.*)\nEND\n?$", text, re.S)
    if not head:
        raise FetchError("the list isn't the full output of oregon_list.js")
    rows = head[4].split("\n")
    if not int(head[1]) == int(head[2]) == len(rows):
        raise FetchError(f"the page has {head[1]} contracts but the list holds {len(rows)}")
    if hashlib.sha256(head[4].encode()).hexdigest() != head[3]:
        raise FetchError("the list doesn't match its SHA-256")
    out = []
    for row in rows:
        opened, call, counties, contract, links = row.split("|")
        links = [FOLDERS.get(x[:2], "") + (x[2:] if x[:2] in FOLDERS else x) for x in links.split()]
        out.append(dict(opened=date(2000 + int(opened[:2]), int(opened[2:4]), int(opened[4:])).isoformat(), call=call,
                        counties=counties.split("+"), contract=re.sub(r"\D", "", contract), links=links))
    return out


def newest_lists(raw=RAW):
    """{page: path of its newest saved list}."""
    out = {}
    for page in PAGES:
        found = sorted((raw / "oregon/lists").glob(f"{page}-*.txt"))
        if not found:
            raise FetchError(f"no saved {page} list; see oregon_list.js")
        out[page] = found[-1]
    return out


def listed(raw=RAW):
    """Every contract on the two newest lists. One on both must agree."""
    out = {}
    for page, path in newest_lists(raw).items():
        for row in read_list(path.read_text()):
            old = out.get(row["contract"])
            if old and (old["opened"], old["links"]) != (row["opened"], row["links"]):
                raise FetchError(f"contract {row['contract']} is listed twice and the entries differ")
            out.setdefault(row["contract"], row | {"page": page})
    return out


def entries(raw=RAW):
    path = raw / "manifest.jsonl"
    every = [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []
    return [e for e in every if e["file"].startswith("oregon/")]


def record(raw, file, url, content, response=None):
    headers = response.headers if response is not None else {}
    entry = {"file": file, "url": url, "downloaded_at": now(), "bytes": len(content),
             "sha256": hashlib.sha256(content).hexdigest(), "etag": headers.get("etag"),
             "last_modified": headers.get("last-modified")}
    with open(raw / "manifest.jsonl", "a") as f:
        f.write(json.dumps(entry) + "\n")


def record_lists(raw=RAW):
    """Add the saved lists to the manifest; one already there must be unchanged."""
    have = {e["file"]: e for e in entries(raw)}
    for page, path in newest_lists(raw).items():
        name = str(path.relative_to(raw))
        if name not in have:
            record(raw, name, BASE + PAGES[page], path.read_bytes())
        elif hashlib.sha256(path.read_bytes()).hexdigest() != have[name]["sha256"]:
            raise FetchError(f"{name} changed since it was saved")


def wanted(raw, today):
    """[(address, file to save it as)]: the PDFs, newest contract first, then the spreadsheets."""
    out = []
    for contract, row in sorted(listed(raw).items(), reverse=True):
        for i, link in enumerate(row["links"]):
            out.append((link, f"oregon/tabulations/{contract}{f'_{i + 1}' if i else ''}.pdf"))
    out += [(f"/odot/Business/Estimating/{y}%20BID%20DATA%20PROGRAM.zip", f"oregon/spreadsheets/{y}.zip")
            for y in range(FIRST_YEAR, today.year + 1)]
    return out


def is_right_kind(name, content):
    return content[:5] == b"%PDF-" if name.endswith(".pdf") else zipfile.is_zipfile(io.BytesIO(content))


def fetch(client, raw=RAW, today=None, progress=lambda *a: None):
    """Returns {file: 'unchanged', 'new', 'new version', 'not found' or 'not the right kind of file'}."""
    today = today or date.today()
    robots = get(client, "/robots.txt")
    if robots.status_code != 200:
        raise FetchError("couldn't read robots.txt")
    rules = RobotFileParser()
    rules.parse(robots.text.splitlines())
    record_lists(raw)
    jobs = wanted(raw, today)
    for path, _ in jobs:
        if not path.startswith(ALLOWED) or not rules.can_fetch(AGENT, BASE + path):
            raise FetchError(f"not allowed: {path}")
    have = {e["url"]: e for e in entries(raw)}
    results = {}
    for path, name in jobs:
        url, old, headers = BASE + path, have.get(BASE + path), {}
        if old and old.get("etag"):
            headers["If-None-Match"] = old["etag"]
        if old and old.get("last_modified"):
            headers["If-Modified-Since"] = old["last_modified"]
        r = get(client, path, headers)
        if r.status_code == 304 or (old and hashlib.sha256(r.content).hexdigest() == old["sha256"]):
            results[name] = "unchanged"
        elif r.status_code == 404 or not is_right_kind(name, r.content):
            results[name] = "not found" if r.status_code == 404 else "not the right kind of file"
            with open(raw / "oregon/not_found.jsonl", "a") as f:
                f.write(json.dumps({"file": name, "url": url, "asked_at": now(), "result": results[name]}) + "\n")
        else:
            file = raw / name
            if file.exists():
                file = file.with_name(f"{file.stem}__{today}{file.suffix}")
            if file.exists():
                raise FetchError(f"{file} already exists; raw files are never overwritten")
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(r.content)
            record(raw, str(file.relative_to(raw)), url, r.content, r)
            results[name] = "new version" if old else "new"
        progress(len(results), len(jobs), name, results[name])
    return results


def main():
    contact = os.environ.get("SEC_USER_AGENT")
    if not contact:
        sys.exit("SEC_USER_AGENT is not set (name and email)")

    def progress(done, total, name, result):
        if result not in ("new", "unchanged") or done % 50 == 0 or done == total:
            print(f"{done:4} of {total}  {result}: {name}", flush=True)

    with httpx.Client(base_url=BASE, headers={"User-Agent": f"{AGENT}/0.1 ({contact})"}, timeout=60,
                      follow_redirects=False) as client:
        try:
            results = fetch(client, progress=progress)
        except FetchError as e:
            sys.exit(f"FAILED: {e}")
    for kind in sorted(set(results.values())):
        print(f"{list(results.values()).count(kind):5} {kind}")


if __name__ == "__main__":
    main()
