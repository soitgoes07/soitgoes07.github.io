"""Download the SEC filings the market-data page is checked against. Download only, no parsing.

Run from the repository root:  python -m pipeline.fetch_sec_tieout <url> <file name>

Needs SEC_USER_AGENT (name and email), which the SEC requires. Files go to data/raw/sec/ (never
committed) and each one is recorded in data/raw/manifest.jsonl.
"""
import json
import os
import sys
from urllib.parse import urlparse

import httpx

from pipeline.fetch_texas import RAW, FetchError, download

HOSTS = {"data.sec.gov", "www.sec.gov"}


def fetch(url, name, raw=RAW):
    if urlparse(url).hostname not in HOSTS or urlparse(url).scheme != "https":
        raise FetchError(f"{url} is not on an approved SEC host")
    folder = raw / "sec"
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / name
    if dest.exists():
        raise FetchError(f"{dest} already exists; raw files are never overwritten")
    headers = {"User-Agent": os.environ["SEC_USER_AGENT"]}
    with httpx.Client(headers=headers, timeout=60) as client:
        entry = download(client, url, dest)
    entry["file"] = str(dest.relative_to(raw))
    with open(raw / "manifest.jsonl", "a") as f:
        f.write(json.dumps(entry) + "\n")
    return dest


if __name__ == "__main__":
    if not os.environ.get("SEC_USER_AGENT"):
        sys.exit("SEC_USER_AGENT is not set (name and email)")
    try:
        print("saved", fetch(sys.argv[1], sys.argv[2]))
    except FetchError as e:
        sys.exit(f"FAILED: {e}")
