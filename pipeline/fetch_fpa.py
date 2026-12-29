"""Download the SEC filings behind the FP&A case study, one at a time. Download only, no parsing.

Run from the repository root:  python -m pipeline.fetch_fpa

The list is pipeline/fpa_filings.json. A filing already in the manifest is skipped, since a filing never changes once
it's on EDGAR. Needs SEC_USER_AGENT (name and email). Files go to data/raw/sec/, which is never committed.
"""
import json
import os
import sys
from pathlib import Path

from pipeline.fetch_sec_tieout import fetch
from pipeline.fetch_texas import RAW, FetchError

LIST = Path(__file__).resolve().parent / "fpa_filings.json"


def filings():
    return json.loads(LIST.read_text())["filings"]


def missing(raw=RAW):
    manifest = raw / "manifest.jsonl"
    listed = manifest.read_text().splitlines() if manifest.exists() else []
    have = {json.loads(line)["file"] for line in listed}
    return [f for f in filings() if f"sec/{f['file']}" not in have]


def main():
    if not os.environ.get("SEC_USER_AGENT"):
        sys.exit("SEC_USER_AGENT is not set (name and email)")
    todo = missing()
    print(f"{len(filings()) - len(todo)} already saved, {len(todo)} to download", flush=True)
    try:
        for f in todo:
            path = fetch(f["url"], f["file"])
            print(f"  {path.name}: {path.stat().st_size:,} bytes", flush=True)
    except FetchError as e:
        sys.exit(f"FAILED: {e}")


if __name__ == "__main__":
    main()
