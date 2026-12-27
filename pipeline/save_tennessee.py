"""Bring in Tennessee DOT letting PDFs that the owner saved by hand. fetch_tennessee.py downloads the rest.

Run from the repository root:  python -m pipeline.save_tennessee FOLDER

Nothing is downloaded here. Each file is copied byte for byte to data/raw/tennessee/<year>/<letting date>/ and listed in the
manifest with its SHA-256, the address macOS recorded when it was saved, and when. Files already there are never
overwritten: if TDOT posts a changed file, it's kept beside the old one and the newest is used.
"""
import hashlib
import json
import plistlib
import re
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from pipeline.preserve_completed import RAW

KINDS = {"summaryofbids": "summary_of_bids", "apparentbidresults": "apparent_bid_results",
         "apparentlowbids": "apparent_bid_results", "apparentlowbidders": "apparent_bid_results", "contractawards": "contract_awards"}
NAME = re.compile(r"(\d{4})(\d\d)(\d\d)([-_ a-z]+)(?:\(\d+\))?\.pdf", re.I)


class SaveError(Exception):
    pass


def entries(raw=RAW, kind=".pdf"):
    """Tennessee's lines in the manifest: the PDFs, or the saved letting pages with kind='.html'."""
    path = raw / "manifest.jsonl"
    every = [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []
    return [e for e in every if e["file"].startswith("tennessee/") and e["file"].endswith(kind)]


def saved_from(path):
    """The address macOS noted when the file was saved, or None. Only an address on tn.gov counts."""
    found = subprocess.run(["xattr", "-px", "com.apple.metadata:kMDItemWhereFroms", str(path)], capture_output=True, text=True)
    if found.returncode:
        return None
    for url in plistlib.loads(bytes.fromhex(found.stdout)):
        host = urlsplit(url).hostname or ""
        if (host == "tn.gov" or host.endswith(".tn.gov")) and url.lower().split("?")[0].endswith(".pdf"):
            return url
    return None


def stamp(path):
    return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def place(path):
    """'20251205-summaryofbids.pdf' or '20261204-Apparent_Bid-Results (1).pdf' -> (letting date, document), or None for any other file."""
    m = NAME.fullmatch(path.name)
    kind = KINDS.get(re.sub(r"[-_ ]", "", m[4].lower())) if m else None
    if not kind:
        return None
    try:
        return date(*map(int, m.groups()[:3])).isoformat(), kind
    except ValueError:
        raise SaveError(f"{path.name}: not a real date") from None


def folder_of(letting):
    """'2025-12-05' -> 'tennessee/2025/2025-12-05', where a letting's PDFs are kept."""
    return f"tennessee/{letting[:4]}/{letting}"


def store(raw, letting, kind, content, **entry):
    """Write one PDF and list it in the manifest: 'new', 'new version' or 'already here'. An older version is never overwritten."""
    sha = hashlib.sha256(content).hexdigest()
    have = [e for e in entries(raw) if re.fullmatch(rf"{folder_of(letting)}/{kind}(__\w+)?\.pdf", e["file"])]
    if any(e["sha256"] == sha for e in have):
        return "already here"
    name = f"{folder_of(letting)}/{kind}{f'__{sha[:8]}' if have else ''}.pdf"
    target = raw / name
    if target.exists():
        raise SaveError(f"{name} is there but isn't in the manifest")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    target.chmod(0o444)
    with open(raw / "manifest.jsonl", "a") as f:
        f.write(json.dumps({"file": name, "bytes": len(content), "sha256": sha} | entry) + "\n")
    return "new version" if have else "new"


def save(folder, raw=RAW, address=saved_from):
    """{file name: 'new', 'new version', 'already here' or 'not recognized'}. Files that don't start with a date are left alone."""
    results = {}
    for path in sorted(Path(folder).glob("*")):
        if path.suffix.lower() != ".pdf" or not re.match(r"\d{8}", path.name):
            continue
        if not (where := place(path)):
            results[path.name] = "not recognized"
            continue
        content = path.read_bytes()
        if not content.startswith(b"%PDF-"):
            raise SaveError(f"{path.name} isn't a PDF; it may be a saved error page")
        results[path.name] = store(raw, *where, content, url=address(path), downloaded_at=stamp(path), etag=None, last_modified=None,
                                   saved_by_hand=True)
    return results


def newest(raw=RAW):
    """{letting date: {kind: manifest entry}}, using the most recently saved copy of each document."""
    out = {}
    for e in sorted(entries(raw), key=lambda e: e["downloaded_at"]):
        *_, letting, file = e["file"].split("/")
        out.setdefault(letting, {})[file.removesuffix(".pdf").split("__")[0]] = e
    return out


def main():
    if len(sys.argv) != 2:
        sys.exit("usage: python -m pipeline.save_tennessee FOLDER")
    try:
        results = save(sys.argv[1])
    except SaveError as e:
        sys.exit(f"FAILED: {e}")
    for name, result in results.items():
        print(f"{result:13} {name}")
    for letting, files in sorted(newest().items()):
        missing = sorted({*KINDS.values()} - {*files})
        print(f"{letting}: {len(files)} of {len(set(KINDS.values()))} documents" + (f"; missing {', '.join(missing)}" if missing else ""))
    if blank := [e["file"] for e in entries() if not e["url"]]:
        print(f"no address recorded for: {', '.join(blank)}")


if __name__ == "__main__":
    main()
