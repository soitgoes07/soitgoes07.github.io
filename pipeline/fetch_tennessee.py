"""Download Tennessee DOT's letting results to data/raw/tennessee/. Download only, no parsing.

Run from the repository root:  python -m pipeline.fetch_tennessee            (--lists only reads the yearly pages)

mytdot.tn.gov has one page per year that links every letting's Summary of Bids, Apparent Bid Results and Contract Awards.
Those pages are saved too. A PDF is asked for again only if it changed, and nothing is overwritten: a changed file is saved
beside the old one. A link is used only if its label and its file name agree on which document it is; any other is reported.
Needs the SEC_USER_AGENT environment variable (name and email), which is sent as the contact.
"""
import hashlib
import html
import json
import os
import re
import sys
import time
from collections import Counter
from datetime import date
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from pipeline import save_tennessee as saved
from pipeline.fetch_completed import AGENT, PAUSE, RAW
from pipeline.fetch_completed import get as shared_get
from pipeline.fetch_texas import FetchError, now

BASE = "https://mytdot.tn.gov"
PAGE = "/business/construction-division/bid-lettings/{}-bid-lettings/"
FOLDER = "/wp-content/uploads/"
FIRST_YEAR = 2021           # Aaron, Dec 26, 2026
LABELS = {"summary of bids": "summary_of_bids", "apparent bid results": "apparent_bid_results", "apparent bids results": "apparent_bid_results",
          "contract awards": "contract_awards"}
# TDOT's names that don't follow its pattern, read by hand. checks_tennessee.py still compares the date printed inside each PDF.
ODD_NAMES = {"20220223-apparent-low-bids-for-letting-of-february-23-2022.pdf": ("2022-02-23", "apparent_bid_results"),
             "apparent-low-bidders-2-11-22.pdf": ("2022-02-11", "apparent_bid_results"),
             "10152024-apparentbidresults.pdf": ("2024-10-15", "apparent_bid_results"),
             "20241004-contractawards-rev2.pdf": ("2024-10-04", "contract_awards"),
             "20241004-summaryofbids-rev2.pdf": ("2024-10-04", "summary_of_bids")}
LINK = re.compile(r'<a\b[^>]*?href="([^"]+)"[^>]*>(.*?)</a>', re.S | re.I)


def get(client, path, headers=None):
    """The shared polite request, with the pause made up to 2 seconds, as promised to the owner."""
    time.sleep(2 - PAUSE)
    return shared_get(client, path, headers)


def read_page(text):
    """([(letting date, document, address, label)], [links we can't place]) from one yearly page."""
    found, odd = {}, []
    for href, inside in LINK.findall(text):
        address = urljoin(BASE, html.unescape(href).strip())
        label = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", inside)).split())
        by_label = next((kind for words, kind in LABELS.items() if label.lower().startswith(words)), None)
        parts = urlsplit(address)
        try:
            file = Path(unquote(parts.path))
            by_name = ODD_NAMES.get(file.name) or saved.place(file)
        except saved.SaveError:
            by_name = None
        if not by_label and not by_name:
            continue
        if not by_name or by_name[1] != by_label or parts.netloc != urlsplit(BASE).netloc or not parts.path.startswith(FOLDER):
            odd.append(f"{label or 'no label'}: {address}")
        elif found.setdefault(by_name, (address, label))[0] != address:
            odd.append(f"second {by_name[1]} for {by_name[0]}: {address}")
    return [(*key, *link) for key, link in found.items()], odd


def newest_pages(raw=RAW):
    """{year: the last page saved for it}"""
    return {int(p.name[:4]): p for p in sorted((raw / "tennessee/lists").glob("*.html"))}


def fetch_pages(client, rules, raw=RAW, today=None, first_year=FIRST_YEAR):
    today = today or date.today()
    have = {e["file"]: e for e in saved.entries(raw, ".html")}
    for year in range(first_year, today.year + 1):
        name = f"tennessee/lists/{year}-{today}.html"
        file, path = raw / name, PAGE.format(year)
        if file.exists():
            if name not in have or hashlib.sha256(file.read_bytes()).hexdigest() != have[name]["sha256"]:
                raise FetchError(f"{name} changed since it was saved, or isn't in the manifest")
            continue
        if not rules.can_fetch(AGENT, BASE + path):
            raise FetchError(f"not allowed: {path}")
        r = get(client, path)
        if r.status_code != 200 or not read_page(r.text)[0]:
            raise FetchError(f"the {year} page has no letting results (HTTP {r.status_code}); its layout may have changed")
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(r.content)
        entry = {"file": name, "url": BASE + path, "downloaded_at": now(), "bytes": len(r.content), "sha256": hashlib.sha256(r.content).hexdigest(),
                 "etag": r.headers.get("etag"), "last_modified": r.headers.get("last-modified")}
        with open(raw / "manifest.jsonl", "a") as f:
            f.write(json.dumps(entry) + "\n")


def listed(raw=RAW):
    """([(letting date, document, address, label)], [links we can't place]) over every year's newest page."""
    links, odd = {}, []
    for _, page in sorted(newest_pages(raw).items()):
        found, wrong = read_page(page.read_text())
        odd += wrong
        for letting, kind, address, label in found:
            if links.setdefault((letting, kind), (address, label))[0] != address:
                odd.append(f"second {kind} for {letting}: {address}")
    return [(*key, *link) for key, link in sorted(links.items())], odd


def fetch(client, rules, raw=RAW, progress=lambda *a: None):
    """Returns {(letting, document): 'already here', 'new', 'new version', 'not found' or 'not a PDF'}."""
    jobs, _ = listed(raw)
    for *_, address, _ in jobs:
        if not rules.can_fetch(AGENT, address):
            raise FetchError(f"not allowed: {address}")
    have, results = {e["url"]: e for e in saved.entries(raw)}, {}
    for letting, kind, address, _ in jobs:
        old, headers = have.get(address, {}), {}
        if old.get("etag"):
            headers["If-None-Match"] = old["etag"]
        if old.get("last_modified"):
            headers["If-Modified-Since"] = old["last_modified"]
        r = get(client, address, headers)
        if r.status_code == 304:
            result = "already here"
        elif r.status_code == 404 or not r.content.startswith(b"%PDF-"):
            result = "not found" if r.status_code == 404 else "not a PDF"
        else:
            result = saved.store(raw, letting, kind, r.content, url=address, downloaded_at=now(), etag=r.headers.get("etag"),
                                 last_modified=r.headers.get("last-modified"), saved_by_hand=False)
        results[letting, kind] = result
        progress(len(results), len(jobs), f"{letting} {kind}", result)
    return results


def main():
    contact = os.environ.get("SEC_USER_AGENT")
    if not contact:
        sys.exit("SEC_USER_AGENT is not set (name and email)")

    def progress(done, total, name, result):
        if result not in ("new", "already here") or done % 25 == 0 or done == total:
            print(f"{done:4} of {total}  {result}: {name}", flush=True)

    with httpx.Client(base_url=BASE, headers={"User-Agent": f"{AGENT}/0.1 ({contact})"}, timeout=60, follow_redirects=False) as client:
        try:
            robots = get(client, "/robots.txt")
            if robots.status_code != 200:
                raise FetchError("couldn't read robots.txt")
            rules = RobotFileParser()
            rules.parse(robots.text.splitlines())
            fetch_pages(client, rules)
            jobs, odd = listed()
            lettings = {}
            for letting, kind, *_ in jobs:
                lettings.setdefault(letting, set()).add(kind)
            print(f"listed: {len(jobs)} PDFs for {len(lettings)} lettings: "
                  + ", ".join(f"{y} {n}" for y, n in sorted(Counter(x[:4] for x in lettings).items())))
            for letting, kinds in sorted(lettings.items()):
                if missing := sorted(set(saved.KINDS.values()) - kinds):
                    print(f"  {letting} has no {', '.join(missing)}")
            for link in odd:
                print(f"  not used, label and file name don't agree: {link}")
            if "--lists" in sys.argv:
                return
            results = fetch(client, rules, progress=progress)
        except (FetchError, saved.SaveError) as e:
            sys.exit(f"FAILED: {e}")
    for kind, count in sorted(Counter(results.values()).items()):
        print(f"{count:5} {kind}")


if __name__ == "__main__":
    main()
