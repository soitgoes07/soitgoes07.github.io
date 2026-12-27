"""Load Oregon DOT's bid tabulations: preserve, read, check, and write the tables, results and change log.

Run from the repository root:  python -m pipeline.checks_oregon

A contract is used only if its PDF passes every check in check_tabulation.py and, from 2021 on, agrees with ODOT's
yearly spreadsheet. Otherwise the whole contract goes to quarantine with its reasons. Statuses are the same as in
checks.py, plus two:
  HELD       some contracts fail this. All of them are in quarantine, and every contract used passes
  ALERT      a person should look. It holds nothing up
Changing a threshold here needs the owner's OK.
"""
import hashlib
import json
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from decimal import Decimal
from pathlib import Path

import pandas as pd

from pipeline import oregon_log
from pipeline import parse_oregon as po
from pipeline.check_tabulation import ORDER, few, problems
from pipeline.checks import Check, listed, verdict
from pipeline.fetch_oregon import BASE, FIRST_YEAR
from pipeline.fetch_oregon import entries, read_list, newest_lists
from pipeline.fetch_oregon import listed as contracts_listed
from pipeline.parse_texas import ParseError, write_tables
from pipeline.preserve_oregon import RAW, SOURCE, preserve, read_table

OUT = Path("data/checks/oregon")
CLEAN = Path("data/clean/oregon")
SPOT_CHECK = OUT / "bidtabs_spotcheck.csv"
SHEET_CHECK = "From 2021, the spreadsheet's ranked rows match the PDF"
# What ODOT's spreadsheets leave out, found in 30 contracts on Dec 25, 2026. Anything else left out is reported.
LEFT_OUT = {"0210-0100000A": "mobilization", "0221-0100000A": "temporary traffic protection", "0280-0100000A": "erosion control",
            "0305-0100000A": "construction survey work", "0000-0100000A": "deleted item"}
# The drift alarm's ranges for a year: the lowest and highest of 2016 to 2025, widened by 20%. Approved by Aaron, Dec 27, 2026, with the units.
BANDS = {"contracts": (44, 112), "bids_per_contract": (2.6, 6.3), "rows_per_bid": (55.6, 112.3)}
UNITS = {"ACRE", "CUFT", "CUYD", "DAY", "EACH", "FBM", "FOOT", "GAL", "HOUR", "LB", "LS", "LUMP", "MFBM", "MGAL", "MILE", "SQFT", "SQYD", "TON"}
ITEM_COLUMNS = ["contract", "rank", "section", "line", "item", "alt", "description", "unit", "quantity_printed", "price_printed",
                "amount_printed", "lump_sum", "quantity", "unit_price", "amount", "in_spreadsheet", "flag_price_wrapped", "raw_file",
                "page"]
DROPPED_COLUMNS = ["contract", "opened", "region", "project", "item", "description", "unit", "quantity", "amount", "opened_received",
                   "quantity_received", "unit_price_received", "amount_received", "raw_file", "raw_row"]
COLUMNS = {
    "contracts": ["contract", "opened", "call", "region", "counties", "project", "layout", "pages", "bidders", "items", "in_spreadsheet",
                  "left_out_of_spreadsheet", "dropped_bidder_rows", "listed_opened", "listed_page", "flag_opened_differs",
                  "flag_file_named_for_another", "totals_printed_twice", "raw_file", "raw_sha256", "url", "downloaded_at"],
    "bidders": ["contract", "rank", "vendor_id", "bidder", "total_printed", "percent_printed", "total", "raw_file"],
    "section_totals": ["contract", "section", "title", "rank", "total_printed", "total", "raw_file"],
    "quarantine": ["contract", "listed_opened", "layout", "pages", "raw_file", "quarantined_because"]}
WORKERS = 5


# ---- one contract ----

def compare_sheet(tab, rows):
    """(problem or None, [item codes the spreadsheet leaves out]), and marks each PDF row that the spreadsheet has."""
    sheet = Counter((r["rank"], r["item"], r["quantity"], r["amount"]) for r in rows if r["rank"] is not None)
    left_out = []
    for r in tab.rows:
        key = r["rank"], r["item"], r["quantity"].quantize(Decimal("0.001")), r["amount"]
        r["in_spreadsheet"] = sheet[key] > 0
        if sheet[key]:
            sheet[key] -= 1
        else:
            left_out.append(r)
    extra = list(sheet.elements())
    totals = {rank: po.number(b["total_printed"]) for rank, b in tab.bidders.items()}
    for r in rows:
        if r["rank"] in totals:
            totals[r["rank"]] -= r["amount"]
    for r in left_out:
        totals[r["rank"]] -= r["amount"]
    if extra:
        rank, item, quantity, amount = extra[0]
        return f"{len(extra)} rows not in the PDF, first: rank {rank}, {item}, {quantity}, ${amount:,}", []
    if any(totals.values()):
        return f"spreadsheet + left-out items isn't the official total for ranks {few(r for r, v in totals.items() if v)}", []
    return None, sorted({r["item"] for r in left_out})


def one(job):
    """Read and check one contract. Returns (contract, tabulation, {check: problem}, items the spreadsheet leaves out)."""
    contract, line, path, rows = job
    tab = po.read(read_table(line), line)
    po.with_numbers(tab)
    wrong, left_out = problems(tab, contract, path), []
    if rows and not wrong:
        problem, left_out = compare_sheet(tab, rows)
        if problem:
            wrong[SHEET_CHECK] = problem
    return contract, tab, wrong, left_out


# ---- the tables ----

def build(listing, files, results, sheets):
    """{table: DataFrame}. Every contract read is in the four main tables or in quarantine, never both."""
    contracts, bidders, items, sections, held, held_rows = [], [], [], [], [], []
    for contract, tab, wrong, left_out in results:
        entry, file = listing[contract], files[contract]
        day = po.opened(tab)
        if wrong:
            held.append(dict(contract=contract, listed_opened=entry["opened"], layout=tab.layout, pages=tab.pages, raw_file=file["file"],
                             quarantined_because="; ".join(f"{k}: {v}" for k, v in wrong.items())))
            held_rows += [{"contract": contract, "in_spreadsheet": "", **r, "raw_file": file["file"]} for r in tab.rows]
            continue
        rows = sheets.get(contract)
        contracts.append(dict(
            contract=contract, opened=day.isoformat() if day else "", call=tab.facts.get("call", ""),
            region=tab.facts.get("region", ""), counties="; ".join(entry["counties"]), project=tab.facts.get("project", ""),
            layout=tab.layout, pages=tab.pages, bidders=len(tab.bidders), items=len({(r["section"], r["line"]) for r in tab.rows}),
            in_spreadsheet=bool(rows), left_out_of_spreadsheet="; ".join(left_out),
            dropped_bidder_rows=sum(r["rank"] is None for r in rows or []), listed_opened=entry["opened"], listed_page=entry["page"],
            flag_opened_differs=(day.isoformat() if day else "") != entry["opened"],
            flag_file_named_for_another=contract not in file["url"].rsplit("/", 1)[1],
            totals_printed_twice="; ".join(f"page {n}, rank {rank}: {v}" for n, rank, v in tab.repeated),
            raw_file=file["file"], raw_sha256=file["sha256"], url=file["url"], downloaded_at=file["downloaded_at"]))
        bidders += [dict(contract=contract, rank=rank, vendor_id=b["vendor_id"], bidder=b["bidder"], total_printed=b["total_printed"],
                         percent_printed=b["percent_printed"], total=po.number(b["total_printed"]), raw_file=file["file"])
                    for rank, b in sorted(tab.bidders.items())]
        sections += [dict(contract=contract, section=s, title=tab.sections.get(s, ""), rank=rank, total_printed=v,
                          total=po.number(v), raw_file=file["file"]) for s, rank, v in tab.section_totals]
        items += [{"contract": contract, "in_spreadsheet": "" if rows is None else r["in_spreadsheet"], **{k: v for k, v in r.items()
                  if k != "in_spreadsheet"}, "raw_file": file["file"]} for r in tab.rows]
    dropped = [r for rows in sheets.values() for r in rows if r["rank"] is None]
    main = {"contracts": contracts, "bidders": bidders, "section_totals": sections, "quarantine": held}
    return {**{name: pd.DataFrame(rows, columns=COLUMNS[name]) for name, rows in main.items()},
            "bid_items": pd.DataFrame(items, columns=ITEM_COLUMNS), "quarantine_items": pd.DataFrame(held_rows, columns=ITEM_COLUMNS),
            "dropped_bidder_items": pd.DataFrame(dropped, columns=DROPPED_COLUMNS).assign(
                opened=[r["opened"].isoformat() for r in dropped])}


# ---- checks across the load ----

def accounted(listing, files, t, not_found):
    """Every contract on ODOT's lists is used, quarantined, or has no file, and the reason is known."""
    used, held = set(t["contracts"].contract), set(t["quarantine"].contract)
    no_link = {c for c, e in listing.items() if not e["links"]}
    dead = {c for c in listing if c not in files and c not in no_link}
    unknown = dead - not_found
    ok = not unknown and not used & held and used | held == set(files) and len(used) == len(t["contracts"])
    return Check("Every listed contract is used, quarantined or has no file", "PASS" if ok else "FAIL",
                 f"{len(listing):,} listed = {len(used):,} used + {len(held):,} quarantined + {len(no_link)} with no link + "
                 f"{len(dead)} whose link leads nowhere" + (f"; unexplained: {listed(unknown)}" if unknown else ""))


def held_checks(results):
    """One line per check in check_tabulation.py. Only quarantined contracts may fail."""
    out, read = [], [r for r in results if ORDER[0] not in r[2]]
    for name in ORDER:
        failed = [c for c, _, wrong, _ in results if name in wrong]
        total = len(results) if name == ORDER[0] else len(read)
        out.append(Check(name, "HELD" if failed else "PASS", f"{total - len(failed):,} of {total:,} contracts" + (
            f"; quarantined: {listed(failed, 60)}" if failed else "")))
    return out


def sheet_checks(results, sheets, files, listing):
    compared = [(c, wrong, left) for c, _, wrong, left in results if c in sheets and (not wrong or SHEET_CHECK in wrong)]
    failed = [c for c, wrong, _ in compared if wrong]
    rows = sum(r["rank"] is not None for c, wrong, _ in compared if not wrong for r in sheets[c])
    out = [Check(SHEET_CHECK, "HELD" if failed else "PASS",
                 f"{len(compared) - len(failed)} of {len(compared)} contracts, all {rows:,} rows; spreadsheet + left-out items = official "
                 "total for every bidder" + (f"; quarantined: {listed(failed, 60)}" if failed else ""))]
    codes = Counter(code for _, _, left in compared for code in left)
    other = {k: n for k, n in codes.items() if k not in LEFT_OUT}
    out.append(verdict("The spreadsheets leave out only the five known items", other,
                       "; ".join(f"{LEFT_OUT[k]} in {n}" for k, n in codes.most_common()) + " contracts",
                       f"{len(other)} others, as item (contracts): " + ", ".join(f"{k} ({n})" for k, n in sorted(other.items())[:40])))
    end = max(r["opened"] for rows in sheets.values() for r in rows).isoformat()
    late = {c for c in files if listing[c]["opened"] >= f"{FIRST_YEAR}-01-01"}
    newer = {c for c in late - set(sheets) if listing[c]["opened"] > end}
    no_rows, no_pdf = late - set(sheets) - newer, set(sheets) - set(files)
    both = f"{len(late & set(sheets))} in both; {len(newer)} opened after the newest spreadsheet ends ({end}) and not compared"
    out.append(verdict("Every contract since 2021 is in both the PDFs and the spreadsheets", no_rows | no_pdf, both,
                       f"{both}; no spreadsheet rows: {listed(no_rows, 40) or 'none'}; no PDF: {listed(no_pdf, 40) or 'none'}"))
    return out


def unchanged(t, lines):
    """Each contract's printed numbers in our tables, counted again in its untouched table. Runs in this process."""
    wrong, numbers = [], 0
    by = {name: dict(list(t[name].groupby("contract"))) for name in ("bidders", "section_totals", "bid_items")}
    for contract in t["contracts"].contract:
        items = by["bid_items"][contract]
        wrapped = items.flag_price_wrapped.astype(bool)
        ours = Counter(items.price_printed[~wrapped]) + Counter(part for v in items.price_printed[wrapped] for part in (v[:-5], v[-5:])) + Counter(items.amount_printed)
        ours += Counter(by["bidders"][contract].total_printed) + Counter(by["section_totals"][contract].total_printed)
        ours.pop("", None)                      # a zero section total ODOT left blank isn't a printed number
        once = items.drop_duplicates(["page", "section", "line"])
        ours += Counter(once.quantity_printed[once.quantity_printed != ""]) + Counter(once.item)
        source = Counter(w["text"] for w in read_table(lines[contract]))
        prices = sum(n for word, n in source.items() if po.re.fullmatch(r"-?[\d,]*\.\d{5}", word))
        numbers += sum(ours.values())
        if ours - source or prices + wrapped.sum() != len(items):
            wrong.append(contract)
    return verdict("ODOT's printed numbers are unchanged", wrong,
                   f"all {numbers:,} equal the untouched tables, and no printed unit price is missing", f"{listed(wrong)}")


def keys(t):
    items, bidders = t["bid_items"], t["bidders"]
    repeated = int(items.duplicated(["contract", "rank", "section", "line"]).sum())
    line_only = int(items.duplicated(["contract", "rank", "line"]).sum())
    named = bidders[bidders.vendor_id != ""]
    same = int(named.duplicated(["contract", "vendor_id"]).sum())
    return Check("Contract + rank + section + line is unique", "FAIL" if repeated else "PASS",
                 f"{len(items):,} rows, {repeated} repeated; {line_only} repeated without the section; {same} bidder IDs twice in one "
                 f"contract; {len(bidders) - len(named):,} bidders have no ID (2016 to 2018)")


def same_file_twice(files):
    by = defaultdict(list)
    for c, f in files.items():
        by[f["sha256"]].append(c)
    odd = [" = ".join(v) for v in by.values() if len(v) > 1]
    return verdict("No PDF is posted under two contracts", odd, f"all {len(files)} files differ", listed(odd))


def dates(t):
    c = t["contracts"]
    odd = c[c.flag_opened_differs.astype(bool)]
    return verdict("Bid opening dates agree with ODOT's list", len(odd), f"all {len(c):,} contracts",
                   f"{len(odd)} differ, as contract: PDF / list: " + few((f"{r.contract}: {r.opened or 'none'} / {r.listed_opened}"
                                                                        for r in odd.itertuples()), 12))


def schema(t):
    b, i = t["bidders"], t["bid_items"]
    wrong = {"bid total not above zero": (b.total <= 0).sum(), "bidder with no name": (b.bidder == "").sum(),
             "negative price": (i.unit_price < 0).sum(), "negative quantity": (i.quantity < 0).sum(), "no unit": (i.unit == "").sum(),
             "no description": (i.description == "").sum(), "item code not 0000-0000000X": (~i.item.str.fullmatch(r"\d{4}-[0-9A-Z]{7}[A-Z]")).sum(),
             "contract not 5 digits": (~t["contracts"].contract.str.fullmatch(r"\d{5}")).sum(),
             "no project name": (t["contracts"].project == "").sum()}
    wrong = {k: int(v) for k, v in wrong.items() if v}
    return verdict("Required values are present and in range", wrong, f"{len(i):,} item rows, {len(b):,} bids",
                   "; ".join(f"{k}: {v:,}" for k, v in wrong.items()))


def by_year(t):
    c, b, i, q = t["contracts"], t["bidders"], t["bid_items"], t["quarantine"]
    year = c.set_index("contract").listed_opened.str[:4]
    out = pd.DataFrame({"used": c.groupby(c.listed_opened.str[:4]).size(), "quarantined": q.groupby(q.listed_opened.str[:4]).size(),
                        "bids": b.groupby(b.contract.map(year)).size(), "item_rows": i.groupby(i.contract.map(year)).size(),
                        "one_bidder": c[c.bidders == 1].groupby(c.listed_opened.str[:4]).size(),
                        "dropped_bidder_contracts": c[c.dropped_bidder_rows > 0].groupby(c.listed_opened.str[:4]).size()})
    out = out.fillna(0).astype(int).rename_axis("year")
    return out.assign(contracts=out.used + out.quarantined, bids_per_contract=(out.bids / out.used).round(2),
                      rows_per_bid=(out.item_rows / out.bids).round(1)).reset_index()


def drift(t, years):
    """ALERT means a person should look. The load goes on either way, and its status doesn't change."""
    odd = [f"{r.year} {name.replace('_', ' ')} {getattr(r, name)}" for r in years.itertuples() for name, (low, high) in BANDS.items()
           if getattr(r, name) > high or getattr(r, name) < low and not (name == "contracts" and r.year == years.year.max())]     # the newest year may not be over
    odd += [f"new unit {u}" for u in sorted(set(t["bid_items"].unit) - UNITS)]
    ranges = "; ".join(f"{name.replace('_', ' ')} {low} to {high}" for name, (low, high) in BANDS.items())
    return Check("Drift alarm: a year far outside the others, or a new unit", "ALERT" if odd else "PASS",
                 (f"look at: {listed(odd)}. " if odd else "") + f"Ranges for a year: {ranges}; {len(UNITS)} known units")


def spot_check(t):
    """20 contracts for the owner to look up by hand on BidTabs.us: two a year, then the most recent."""
    c = t["contracts"][t["contracts"].bidders >= 2].copy()
    c["order"] = [hashlib.sha256(x.encode()).hexdigest() for x in c.contract]
    picks = c.sort_values("order").groupby(c.listed_opened.str[:4]).head(2).sort_values("contract", ascending=False).head(20)
    low = t["bidders"][t["bidders"]["rank"] == 1].set_index("contract")
    return pd.DataFrame([dict(contract=r.contract, let_date=r.opened, project=r.project, our_winning_total=low.total[r.contract],
                              our_bidder_count=r.bidders, bidtabs_winning_total="", bidtabs_bidder_count="", matches="", notes="")
                         for r in picks.itertuples()])


def load_status(results):
    """A broken table stops the load. A failed cross-check leaves it provisional."""
    failed = {c.name for c in results if c.status == "FAIL"}
    if failed & {"Every listed contract is used, quarantined or has no file", "ODOT's printed numbers are unchanged",
                 "Contract + rank + section + line is unique"}:
        return "stopped"
    return "provisional" if failed else "passed"


def golden_check(paths):
    waiting = [p.stem for p in paths if json.loads(p.read_text())["confirmed_by_owner"] is None]
    return Check("Two contracts match the owner's hand check", "NOT YET" if waiting or len(paths) < 2 else "PASS",
                 f"waiting for the owner: {listed(waiting) or 'no golden files yet'}" if waiting or len(paths) < 2 else "both confirmed")


def main():
    try:
        index = preserve()
        listing = contracts_listed()
        newest = {e["url"]: e for e in entries()}
        files = {c: newest[BASE + e["links"][0]] for c, e in listing.items() if e["links"] and BASE + e["links"][0] in newest}
        lines = {c: index[f["file"]] for c, f in files.items()}
        sheets = defaultdict(list)
        for name, line in index.items():
            if name.endswith(".zip") and "__" not in name:
                for raw in po.read_sheet(read_table(line), line):
                    row = po.sheet_row(raw, name)
                    sheets[row["contract"]].append(row)
    except (ParseError, FileNotFoundError) as e:
        sys.exit(f"FAILED: {e}")
    jobs = [(c, lines[c], RAW / files[c]["file"], sheets.get(c)) for c in sorted(files)]
    with ProcessPoolExecutor(WORKERS) as pool:
        results = list(pool.map(one, jobs, chunksize=4))
    t = build(listing, files, results, dict(sheets))
    missing = RAW / "oregon/not_found.jsonl"
    not_found = {po.stem(json.loads(x)["file"]) for x in missing.read_text().splitlines()} if missing.exists() else set()
    years = by_year(t)
    checks = [accounted(listing, files, t, not_found), *held_checks(results), *sheet_checks(results, sheets, files, listing),
              unchanged(t, lines), keys(t), schema(t), same_file_twice(files), dates(t),
              drift(t, years),
              golden_check(sorted(Path("tests/golden/oregon").glob("*.json")))]
    status = load_status(checks)
    OUT.mkdir(parents=True, exist_ok=True)
    for c in checks:
        print(f"{c.status:9}  {c.name}: {c.detail}")
    years.to_csv(OUT / "by_year.csv", index=False)
    t["quarantine"].to_csv(OUT / "quarantine.csv", index=False)
    pages = {page: path.name for page, path in newest_lists().items()}
    source = f"{', '.join(pages.values())}; {len(files)} PDFs"
    (OUT / "checks.json").write_text(json.dumps({"source": source, "load": status, "listed": {
        p: len(read_list((RAW / 'oregon/lists' / n).read_text())) for p, n in pages.items()}, "checks": [asdict(c) for c in checks]},
        indent=2) + "\n")
    print(f"\n{years.to_string(index=False)}\n\nLoad: {status}")
    if status == "stopped":
        sys.exit("clean tables not written")
    write_tables(t, CLEAN)
    if not SPOT_CHECK.exists():                 # never overwritten: the owner fills it in by hand
        spot_check(t).to_csv(SPOT_CHECK, index=False)
    print(f"\nChanges logged in {oregon_log.OUT}/:")
    for r in oregon_log.write(t, source, status).itertuples():
        print(f"  {r.rows_affected:>7,} rows, {r.log_entries:>6,} log entries  {r.rule}")


if __name__ == "__main__":
    main()
