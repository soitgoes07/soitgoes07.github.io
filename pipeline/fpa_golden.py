"""Draft the two FP&A golden files for the owner to check against the filings on sec.gov.

Run from the repository root:  python -m pipeline.fpa_golden

The drafts are read a second way, from the raw page's plain text, not with the pipeline's own table reader, so a
mistake there can't hide in them. They count only once the owner has compared them with the filings and filled in
"confirmed_by_owner". An existing file is never overwritten.
"""
import csv
import html
import json
import re
from pathlib import Path

from pipeline.fetch_fpa import filings
from pipeline.preserve_fpa import RAW

GOLDEN = Path("tests/golden/sec")
SHEET = Path("data/checks/sec_fpa/golden_sheet.csv")
NOTE = "drafted from the filing's plain text; not yet compared by the owner"


def plain(file):
    """The page as one line of text: tags become spaces, so cells stay apart."""
    page = re.sub(r"(?is)<(script|style|title)\b.*?</\1>", " ", (RAW / "sec" / file).read_text(encoding="utf-8"))
    return " ".join(html.unescape(re.sub(r"(?s)<[^>]+>", " ", page)).split())


def between(text, start, end):
    at = text.index(start)
    return text[at:text.index(end, at)]


def ppg():
    text = plain("fpa_ppg_10k_2025.htm")
    section = between(text, "Performance of Reportable Business Segments Global Architectural Coatings", "Commitments and Contingent")
    out = []
    names = ["Global Architectural Coatings", "Performance Coatings", "Industrial Coatings"]
    for name, following in zip(names, [*names[1:], None]):
        start = section.index(f"{name} $ Change")
        part = section[start:section.index(f"{following} $ Change") if following else None]
        now, before = re.search(r"Net sales \$ ?([\d,]+) \$ ?([\d,]+)", part).groups()
        reasons = re.search(r"due to the following:(.*?)(?:Looking Ahead)", part)[1]
        out.append({"segment": name, "sales_2025": now, "sales_2024": before,
                    "parts": [{"line": words, "percent": percent}
                              for words, percent in re.findall(r"● ([^●(]+) \(([+-]\d+%)\)", reasons)]})
    return {"confirmed_by_owner": None, "source": NOTE, "filing": "fpa_ppg_10k_2025.htm",
            "where": "Item 7, Performance of Reportable Business Segments (pages 24 to 26)",
            "dollars_in": "millions", "segments": out}


def sherwin():
    text = plain("fpa_shw_2025-01-30.htm")
    guide = between(text, "Full Year 2025 2025 Net sales", "Adjusted diluted net income per share (1)")
    guide_adjusted = text[text.index(guide) + len(guide):][:120]
    tables = text[text.index("(after-tax guidance)") - 200:]
    tables = tables[:tables.index("December 31, 2023")]
    number = r"\(?\d*\.\d+\)?|—"

    def row(label):
        return re.findall(number, re.search(rf"{label}((?: \$)?(?: (?:\$ )?(?:{number}))+)", tables)[1])
    reported, amortization = row(r"(?<!djusted )[Dd]iluted net income per share"), row(r"amortization expense \(2\)")
    severance, adjusted = row(r"Severance and other restructuring expenses"), row(r"Adjusted diluted net income per share")
    return {"confirmed_by_owner": None, "source": NOTE, "filing": "fpa_shw_2025-01-30.htm",
            "where": "the 2025 guidance table, then the Regulation G table near the end", "dollars_in": "per share",
            "sales_plan_in_the_table": re.search(r"Net sales Up or down [^%]+% (Up [^%]+%)", guide)[1],
            "guidance_table": {"reported": re.findall(r"\$(\d+\.\d+)", guide), "adjusted": re.findall(r"\$(\d+\.\d+)", guide_adjusted)[:2]},
            "result_2024": {"reported": reported[1], "amortization, after tax": amortization[5], "adjusted": adjusted[1]},
            "plan_2025": {"reported": reported[2:], "amortization": amortization[6:], "severance": severance, "adjusted": adjusted[2:]}}


def sheet(ppg_file, shw_file):
    """One row per figure, with the filing's link, for the owner to tick off."""
    link = {f["file"]: f["url"] for f in filings()}
    rows = []
    for s in ppg_file["segments"]:
        rows += [(ppg_file, s["segment"], "Net sales 2025, $ millions", s["sales_2025"]),
                 (ppg_file, s["segment"], "Net sales 2024, $ millions", s["sales_2024"])]
        rows += [(ppg_file, s["segment"], p["line"], p["percent"]) for p in s["parts"]]
    rows.append((shw_file, "2025 guidance table", "Net sales, full year", shw_file["sales_plan_in_the_table"]))
    for k, v in shw_file["guidance_table"].items():
        rows.append((shw_file, "2025 guidance table", f"{k} profit per share", " to ".join(v)))
    for k, v in shw_file["result_2024"].items():
        rows.append((shw_file, "Regulation G table, year ended Dec 31, 2024", k, v))
    for k, v in shw_file["plan_2025"].items():
        rows.append((shw_file, "Regulation G table, 2025 guidance, low and high", k, " and ".join(v)))
    with open(SHEET, "w", newline="") as f:
        out = csv.writer(f)
        out.writerow(["filing", "where", "line", "as we read it", "matches? (you fill in)", "link"])
        out.writerows([d["filing"], place, line, value, "", link[d["filing"]]] for d, place, line, value in rows)
    return len(rows)


def main():
    GOLDEN.mkdir(parents=True, exist_ok=True)
    saved = []
    for name, draft in (("ppg_10k_2025.json", ppg), ("shw_2025-01-30.json", sherwin)):
        path = GOLDEN / name
        if path.exists():
            print(f"{path} already exists; not overwritten")
        else:
            path.write_text(json.dumps(draft(), indent=2, ensure_ascii=False) + "\n")
            print(f"wrote {path}")
        saved.append(json.loads(path.read_text()))
    print(f"wrote {SHEET}: {sheet(*saved)} figures to check")


if __name__ == "__main__":
    main()
