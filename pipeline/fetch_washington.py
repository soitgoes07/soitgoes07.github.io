"""Download Washington DOT's bid tabulation and bid history PDFs to data/raw/washington/. Download only, no parsing.

Run from the repository root:  python -m pipeline.fetch_washington          (lists, then every PDF from FIRST_YEAR on)
                               python -m pipeline.fetch_washington --lists  (only the lists, and what they hold)

WSDOT lists its tabulations on one web page per calendar month, under a heading per year. Those pages are saved as they are,
once a day at most, and the newest of each decides what to ask for. A PDF is asked for only if it changed since the copy in
the manifest. Nothing is overwritten: a replaced file is saved beside the old one with its date in the name. Links that lead
nowhere are written to data/raw/washington/not_found.jsonl and reported.
Needs the SEC_USER_AGENT environment variable (name and email), which is sent as the contact.
"""
import hashlib
import json
import os
import re
import sys
from collections import Counter
from datetime import date
from html import unescape
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from pipeline.fetch_completed import AGENT, RAW, get
from pipeline.fetch_oregon import record
from pipeline.fetch_texas import FetchError, now

BASE = "https://wsdot.wa.gov"
SECTION = "/business-wsdot/contracts/about-public-works-contracts/public-works-contract-history/"
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
PAGES = {m: f"{SECTION}bid-tabulations/{m}-bid-tabulations" for m in MONTHS} | {"history": f"{SECTION}bid-history"}
FILES = "/sites/default/files/"
FIRST_YEAR = 2016               # the same span as Oregon. WSDOT's lists go back to 2000
# A year is a heading, or on December's page from 2019 back, a paragraph in bold
MARK = re.compile(r'<h[2-6][^>]*>(.*?)</h[2-6]>|<p[^>]*>\s*<strong>(.*?)</strong>\s*</p>|<a\s[^>]*?href="([^"]+)"[^>]*>(.*?)</a>', re.S | re.I)


def words(html):
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", html)).replace("\xa0", " ").split())


def read_page(html):
    """[{year, link, title}] for every PDF on one list page, in the page's order. The year is the heading above it."""
    out, year = [], None
    for m in MARK.finditer(html):
        if m[3] is None:
            if re.fullmatch(r"(19|20)\d\d", text := words(m[1] or m[2] or "")):
                year = int(text)
        elif urlsplit(m[3]).path.lower().endswith(".pdf"):
            out.append({"year": year, "link": unescape(m[3]).strip(), "title": words(m[4])})
    return out


def newest_lists(raw=RAW):
    """{page: path of its newest saved copy}."""
    out = {}
    for page in PAGES:
        found = sorted((raw / "washington/lists").glob(f"{page}-*.html"))
        if not found:
            raise FetchError(f"no saved {page} list")
        out[page] = found[-1]
    return out


def path_of(link):
    """The address on wsdot.wa.gov, or None for a link to somewhere else."""
    parts = urlsplit(urljoin(BASE, link))
    return parts.path if parts.hostname in ("wsdot.wa.gov", "www.wsdot.wa.gov") and parts.path.startswith(FILES) else None


def listed(raw=RAW):
    """(tabulations, histories, links to anywhere else). A PDF on several pages keeps every place it's listed."""
    tabs, histories, elsewhere = {}, {}, []
    for page, path in newest_lists(raw).items():
        for row in read_page(path.read_text()):
            address = path_of(row["link"])
            if address is None:
                elsewhere.append(row | {"page": page})
            elif page == "history":
                histories.setdefault(address, row)
            else:
                tabs.setdefault(address, []).append(row | {"page": page})
    return tabs, histories, elsewhere


def file_for(address, kind):
    return f"washington/{kind}/{unquote(address[len(FILES):])}"


def entries(raw=RAW):
    path = raw / "manifest.jsonl"
    every = [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []
    return [e for e in every if e["file"].startswith("washington/")]


def wanted(raw=RAW, first_year=FIRST_YEAR):
    """[(address, file to save it as)]: the bid histories, then tabulations, newest year first. One with no year is included."""
    tabs, histories, _ = listed(raw)
    year = lambda rows: max((r["year"] or 9999) for r in rows)
    picked = sorted((a for a, rows in tabs.items() if year(rows) >= first_year), key=lambda a: (-year(tabs[a]), a))
    return [(a, file_for(a, "history")) for a in histories] + [(a, file_for(a, "tabulations")) for a in picked]


def rules_for(client):
    r = get(client, "/robots.txt")
    if r.status_code != 200:
        raise FetchError("couldn't read robots.txt")
    rules = RobotFileParser()
    rules.parse(r.text.splitlines())
    return rules


def allowed(rules, address):
    return rules.can_fetch(AGENT, BASE + address)


def fetch_lists(client, rules, raw=RAW, today=None):
    today = today or date.today()
    have = {e["file"]: e for e in entries(raw)}
    for page, address in PAGES.items():
        file = raw / f"washington/lists/{page}-{today}.html"
        name = str(file.relative_to(raw))
        if file.exists():
            if name not in have or hashlib.sha256(file.read_bytes()).hexdigest() != have[name]["sha256"]:
                raise FetchError(f"{name} changed since it was saved, or isn't in the manifest")
            continue
        if not allowed(rules, address):
            raise FetchError(f"not allowed: {address}")
        r = get(client, address)
        if r.status_code != 200 or not read_page(r.text):
            raise FetchError(f"the {page} page has no PDFs (HTTP {r.status_code}); its layout may have changed")
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(r.content)
        record(raw, name, BASE + address, r.content, r)


def fetch(client, rules, raw=RAW, today=None, progress=lambda *a: None, first_year=FIRST_YEAR):
    """Returns {file: 'unchanged', 'new', 'new version', 'not found' or 'not the right kind of file'}."""
    today = today or date.today()
    jobs = wanted(raw, first_year)
    for address, _ in jobs:
        if not allowed(rules, address):
            raise FetchError(f"not allowed: {address}")
    have = {e["url"]: e for e in entries(raw)}
    results = {}
    for address, name in jobs:
        url, headers = BASE + address, {}
        old = have.get(url)
        if old and old.get("etag"):
            headers["If-None-Match"] = old["etag"]
        if old and old.get("last_modified"):
            headers["If-Modified-Since"] = old["last_modified"]
        r = get(client, address, headers)
        if r.status_code == 304 or (old and hashlib.sha256(r.content).hexdigest() == old["sha256"]):
            results[name] = "unchanged"
        elif r.status_code == 404 or r.content[:5] != b"%PDF-":
            results[name] = "not found" if r.status_code == 404 else "not the right kind of file"
            with open(raw / "washington/not_found.jsonl", "a") as f:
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

    with httpx.Client(base_url=BASE, headers={"User-Agent": f"{AGENT}/0.1 ({contact})"}, timeout=60, follow_redirects=False) as client:
        try:
            rules = rules_for(client)
            fetch_lists(client, rules)
            tabs, histories, elsewhere = listed()
            years = Counter(max(r["year"] or 0 for r in rows) for rows in tabs.values())
            print(f"listed: {len(tabs):,} tabulations and {len(histories)} bid histories; {len(elsewhere)} links lead somewhere else")
            print("by year: " + ", ".join(f"{y or 'no year'} {n}" for y, n in sorted(years.items())))
            print(f"to ask for: {len(wanted()):,} files, {FIRST_YEAR} on")
            if "--lists" in sys.argv:
                return
            results = fetch(client, rules, progress=progress)
        except FetchError as e:
            sys.exit(f"FAILED: {e}")
    for kind, count in sorted(Counter(results.values()).items()):
        print(f"{count:5} {kind}")


if __name__ == "__main__":
    main()
