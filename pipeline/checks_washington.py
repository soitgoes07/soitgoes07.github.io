"""Load Washington DOT's bid tabulations: preserve, read, check, and write the tables, results and change log.

Run from the repository root:  python -m pipeline.checks_washington

A contract is used only if its PDF passes every check in check_washington.py and, where WSDOT's bid histories cover it,
agrees with them on every bid. Otherwise the whole contract goes to quarantine with its reasons. Statuses are the same as
for Oregon: PASS, FAIL, NOT YET, and HELD, when some contracts fail and all of them are in quarantine. ALERT is the drift alarm: it asks for a look
and holds nothing up.
Changing a threshold here needs the owner's OK.
"""
import csv
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from decimal import Decimal
from pathlib import Path

import pandas as pd

from pipeline import parse_washington as wa
from pipeline import washington_log
from pipeline.check_tabulation import few
from pipeline.check_washington import ORDER, ROUNDING_LIMIT, compare_totals, listed_as, problems, skipped_numbers
from pipeline.checks import Check, listed, verdict
from pipeline.fetch_washington import BASE, FIRST_YEAR, entries, file_for, newest_lists, path_of, wanted
from pipeline.fetch_washington import listed as pages_listed
from pipeline.parse_texas import ParseError, write_tables
from pipeline.preserve_washington import RAW, preserve, read_table

OUT = Path("data/checks/washington")
CLEAN = Path("data/clean/washington")
SPOT_CHECK = OUT / "bidtabs_spotcheck.csv"
GOLDEN = Path("tests/golden/washington")
HISTORY_CHECK = "Where a bid history covers it, every bidder and total agrees"
HISTORY_LIMIT = Decimal("0.02")         # Aaron, Dec 26, 2026: a bid a cent or two off the bid history is used and flagged
REVIEWED = Path(__file__).with_name("washington_reviewed.csv")      # bigger differences the owner approved, one bid at a time
REJECT_CODES, NOTE_CODES = {"D", "E"}, {"", "*"}        # Aaron, Dec 26, 2026: D and E count as rejected; * is kept as a note only
ONCE_CHECK = "Only one tabulation per contract is used"
HISTORY_FROM = FIRST_YEAR - 1           # a contract listed in January can have been opened the year before
# Drift alarm, approved by Aaron on Dec 26, 2026. It prints ALERT and never stops or downgrades a load.
BANDS = {"files": (42, 176), "bids_per_contract": (2.4, 4.7), "rows_per_bid": (35.0, 70.6)}
UNITS = set("ACRE C.F. C.Y. CALC CM CRHR DAY EACH EST. GAL. HR HUND L.F. L.M. L.S. LB. MBM MGAL MI. MO. PAIR S.F. S.Y. T.F. TON UNIT WEEK".split())
WORKERS = 5
ITEM_COLUMNS = ["contract", "bid_no", "line", "part", "section", "description", "unit", "quantity_printed", "price_printed",
                "amount_printed", "lump_sum", "quantity", "unit_price", "amount", "raw_file", "page"]
COLUMNS = {
    "contracts": ["contract", "job", "opened", "awarded", "all_rejected", "region", "highway", "counties", "title", "layout", "pages", "pages_counted",
                  "blank_pages", "bidders", "rejected_bidders", "standing_bidders", "remarks", "items", "estimate_printed", "estimate", "estimate_covers",
                  "listed_title", "listed_year", "listed_month", "history_estimate_printed", "history_file", "skipped_items",
                  "flag_item_number_skipped", "flag_total_rounded_once", "flag_history_cents_off", "flag_history_differs", "flag_pages_left_out",
                  "flag_not_low_to_high", "flag_estimate_differs", "flag_rejections_differ", "raw_file", "raw_sha256", "url", "downloaded_at"],
    "bidders": ["contract", "bid_no", "rank", "vendor_id", "bidder", "total_printed", "total_covers", "total", "rejected", "rejected_by",
                "history_total_printed", "history_minus_total", "history_reject_code", "raw_file"],
    "rejected_bids": ["contract", "opened", "title", "counties", "bid_no", "vendor_id", "bidder", "total", "estimate", "percent_over_estimate",
                      "bids_received", "bids_standing", "lowest_standing_total", "below_lowest_standing", "all_bids_rejected", "rejected_by",
                      "history_reject_code", "flag_rejections_differ", "raw_file"],
    "part_totals": ["contract", "covers", "bid_no", "total_printed", "total", "sum_of_lines", "total_minus_lines", "raw_file"],
    "sales_tax": ["contract", "after_line", "bid_no", "tax_printed", "tax", "raw_file"],
    "history_bids": ["contract", "job", "opened", "awarded", "estimate_printed", "counties", "rank", "reject_code", "vendor_id", "bidder",
                     "total_printed", "raw_file", "page"],
    "quarantine": ["contract", "job", "listed_title", "listed_year", "layout", "pages", "raw_file", "quarantined_because"]}


# ---- one contract ----

def one(job):
    """Read and check one tabulation. Returns (file, tabulation, {check: problem})."""
    entry, line, titles = job
    tab = wa.read(read_table(line), line)
    return entry["file"], tab, problems(tab, titles, entry["url"], RAW / entry["file"])


def history_of(line):
    return [page | {"file": line["file"]} for page in wa.read_history(read_table(line), line)]


def contract_of(tab, titles, url):
    """The contract number in the PDF, or the list's when the PDF can't be read. A job number stands in if there's neither."""
    numbers, job = listed_as(titles, url)
    return wa.contract_key(tab.facts.get("contract_printed", "")) or (min(numbers) if len(numbers) == 1 else "") or job


# ---- the bid histories ----

def merge_histories(pages):
    """({(contract, job): its page in the most recently printed history}, [contracts whose copies disagree]). WSDOT prints most contracts in two histories."""
    out, differ = {}, set()
    for page in sorted(pages, key=lambda p: (p["printed_on"], p["file"])):
        key = wa.contract_key(page["contract"]) or page["job"], page["job"]
        if not key[0] or not page["bids"]:
            continue
        if key in out and content(out[key]) != content(page):
            differ.add(key[0])
        out[key] = page
    return out, sorted(differ)


def content(page):
    """Totals and reject codes. Contractor numbers aren't compared: WSDOT gives some firms a new one later."""
    return sorted((wa.number(b["total_printed"]), b["reject_code"]) for b in page["bids"])


def find_history(tab, contract, histories):
    """The history page with this contract number, unless its job number says it's another job."""
    job = tab.facts.get("job", "")
    found = [p for (c, j), p in histories.items() if c == contract and (not j or not job or j[:6] == job[:6])]
    return found[0] if len(found) == 1 else None


def reviewed(path=REVIEWED):
    """{(contract, rank, our total, the history's total)} the owner looked at. If either total ever changes, the contract is held again."""
    with open(path, newline="") as f:
        return {(r["contract"], int(r["bid_no"]), Decimal(r["tabulation_total"]), Decimal(r["history_total"])) for r in csv.DictReader(f)}


def pair_bids(tab, page, contract="", approved=frozenset()):
    """({rank here: its bid in the history}, [totals only there], [totals only here]).

    The same total is a pair. So is the same rank within HISTORY_LIMIT, or with exactly the two totals the owner approved."""
    ours = {r: wa.number(wa.bid_total(tab, r)[1]) for r in sorted(tab.bidders)}
    left, pairs = list(page["bids"]), {}
    for same in (lambda r, b: wa.number(b["total_printed"]) == ours[r],
                 lambda r, b: b["rank"] == r and abs(wa.number(b["total_printed"]) - ours[r]) <= HISTORY_LIMIT,
                 lambda r, b: b["rank"] == r and (contract, r, ours[r], wa.number(b["total_printed"])) in approved):
        for r in [r for r in ours if r not in pairs]:
            # with equal totals, prefer the one with the same rank
            if found := sorted((b for b in left if same(r, b)), key=lambda b: b["rank"] != r):
                pairs[r] = found[0]
                left = [b for b in left if b is not found[0]]
    return pairs, [wa.number(b["total_printed"]) for b in left], [t for r, t in ours.items() if r not in pairs]


def compare_history(tab, page, contract="", approved=frozenset()):
    """What the tabulation and the bid history don't agree on, as {"bids": text, "estimate": bool, "rejections": bool}, plus the paired bids.

    "rejections" is True where only one of the two documents rejects a bid, or the history has a code we don't know. A * alone isn't a rejection."""
    pairs, more, fewer = pair_bids(tab, page, contract, approved)
    out = {"estimate": bool(page["estimate_printed"]) and wa.number(page["estimate_printed"]) != wa.number(wa.bid_total(tab, wa.ESTIMATE)[1]),
           "rejections": any((b["reject_code"] in REJECT_CODES) != (r in tab.rejected) or b["reject_code"] not in REJECT_CODES | NOTE_CODES
                             for r, b in pairs.items()), "bids": "", "pairs": pairs}
    if more or fewer:
        out["bids"] = (f"{len(tab.bidders)} bids here, {len(page['bids'])} in {page['file'].rsplit('/', 1)[1]} page {page['page']}; only there: "
                       f"{few(f'${t:,}' for t in more) or 'none'}; only here: {few(f'${t:,}' for t in fewer) or 'none'}")
    return out


def rejected_by(tab, pairs):
    """{rank: which document rejects it}. Either one is enough."""
    out = {}
    for r in tab.bidders:
        said = [name for name, yes in (("tabulation", r in tab.rejected), ("bid history", pairs.get(r, {}).get("reject_code") in REJECT_CODES)) if yes]
        if said:
            out[r] = " and ".join(said)
    return out


def rejected_rows(contract, bids, by, estimate_covers):
    """Rejected bids as offers in their own right, beside the bids that stood. WSDOT doesn't print why a bid was rejected."""
    totals = {r: wa.number(printed) for r, (_, printed) in bids.items()}
    standing = [t for r, t in totals.items() if r not in by]
    low, out = min(standing, default=None), []
    for r in by:
        same = contract["estimate"] > 0 and bids[r][0] == estimate_covers
        out.append({k: contract[k] for k in ("contract", "opened", "title", "counties", "flag_rejections_differ", "raw_file")} | dict(
            bid_no=r, total=totals[r], estimate=contract["estimate"], bids_received=len(bids), bids_standing=len(standing), rejected_by=by[r],
            percent_over_estimate=round(100 * (totals[r] / contract["estimate"] - 1), 2) if same else "",
            lowest_standing_total="" if low is None else low, below_lowest_standing="" if low is None else totals[r] < low,
            all_bids_rejected=not standing))
    return out


# ---- the tables ----

def build(results, files, places, histories, approved=frozenset()):
    """{table: DataFrame}. Every tabulation is in the main tables or in quarantine, never both."""
    rows = defaultdict(list)
    wrong_in = {f: dict(wrong) for f, _, wrong in results}
    by_contract, compared = defaultdict(list), {}
    for file, tab, wrong in results:
        contract = contract_of(tab, [p["title"] for p in places[file]], files[file]["url"])
        by_contract[contract].append(file)
        page = None if wrong else find_history(tab, contract, histories)
        if page:
            compared[file] = compare_history(tab, page, contract, approved) | {"page": page}
            if compared[file]["bids"]:
                wrong_in[file][HISTORY_CHECK] = compared[file]["bids"]
    for contract, group in by_contract.items():
        good = [f for f in group if not wrong_in[f]]
        for f in good[1:] if len({files[f]["sha256"] for f in good}) == 1 else good if len(good) > 1 else []:
            wrong_in[f][ONCE_CHECK] = f"contract {contract} also has {few(x.rsplit('/', 1)[1] for x in good if x != f)}"
    for file, tab, _ in results:
        entry, place = files[file], places[file][0]
        contract = contract_of(tab, [p["title"] for p in places[file]], entry["url"])
        items = [{"contract": contract, "bid_no": r.pop("rank"), **r, "raw_file": file} for r in wa.rows(tab)]
        if wrong := wrong_in[file]:
            rows["quarantine"].append(dict(contract=contract, job=tab.facts.get("job", ""), listed_title=place["title"], listed_year=place["year"],
                                           layout=tab.layout, pages=tab.pages, raw_file=file,
                                           quarantined_because="; ".join(f"{k}: {v}" for k, v in wrong.items())))
            rows["quarantine_items"] += items
            continue
        history = compared.get(file, {})
        page = history.get("page") or {"bids": [], "estimate_printed": "", "file": ""}
        pairs = history.get("pairs", {})
        by = rejected_by(tab, pairs)
        apart = [abs(wa.number(b["total_printed"]) - wa.number(wa.bid_total(tab, r)[1])) for r, b in pairs.items()]
        covers, estimate = wa.bid_total(tab, wa.ESTIMATE)
        bids = {r: wa.bid_total(tab, r) for r in sorted(tab.bidders)}
        ranked = [wa.number(v) for r, (_, v) in bids.items() if r < wa.UNRANKED]
        f, skipped = tab.facts, skipped_numbers(tab)
        off = {(parts, r): total - lines for parts, r, lines, total, _ in compare_totals(tab)}
        rows["contracts"].append(dict(
            contract=contract, job=f.get("job", ""), opened=iso(f.get("opened")), awarded=iso(f.get("awarded")),
            all_rejected=iso(f.get("all_rejected")), region=f.get("region", ""),
            highway=f.get("highway", ""), counties=f.get("counties", ""), title=f.get("title", ""), layout=tab.layout, pages=tab.pages,
            pages_counted=tab.page_count or "", blank_pages=tab.blank_pages, bidders=len(bids), rejected_bidders=len(by),
            standing_bidders=len(bids) - len(by), remarks="; ".join(tab.remarks),
            items=len(tab.items), estimate_printed=estimate, estimate=wa.number(estimate), estimate_covers=covers,
            listed_title=place["title"], listed_year=place["year"], listed_month=place["page"],
            history_estimate_printed=page["estimate_printed"], history_file=page["file"],
            skipped_items=", ".join(map(str, skipped)), flag_item_number_skipped=bool(skipped), flag_total_rounded_once=bool(off),
            flag_history_cents_off=any(0 < x <= HISTORY_LIMIT for x in apart), flag_history_differs=any(x > HISTORY_LIMIT for x in apart),
            flag_pages_left_out=len(tab.page_numbers) < tab.page_count, flag_not_low_to_high=ranked != sorted(ranked),
            flag_estimate_differs=history.get("estimate", False), flag_rejections_differ=history.get("rejections", False),
            raw_file=file, raw_sha256=entry["sha256"], url=entry["url"], downloaded_at=entry["downloaded_at"]))
        rows["rejected_bids"] += [row | {k: tab.bidders[row["bid_no"]][k] for k in ("vendor_id", "bidder")}
                                  | {"history_reject_code": pairs.get(row["bid_no"], {}).get("reject_code", "")}
                                  for row in rejected_rows(rows["contracts"][-1], bids, by, covers)]
        for r, (covers, printed) in bids.items():
            b, seen = tab.bidders[r], pairs.get(r, {})
            rows["bidders"].append(dict(
                contract=contract, bid_no=r, rank=r if r < wa.UNRANKED else "", vendor_id=b["vendor_id"], bidder=b["bidder"],
                total_printed=printed, total_covers=covers, total=wa.number(printed), rejected=r in by, rejected_by=by.get(r, ""),
                history_total_printed=seen.get("total_printed", ""),
                history_minus_total=wa.number(seen["total_printed"]) - wa.number(printed) if seen else "", history_reject_code=seen.get("reject_code", ""), raw_file=file))
        rows["part_totals"] += [dict(contract=contract, covers=parts, bid_no=r, total_printed=v, total=wa.number(v),
                                     sum_of_lines=wa.number(v) - off.get((parts, r), 0), total_minus_lines=off.get((parts, r), wa.Decimal("0.00")), raw_file=file)
                                for (parts, r), v in sorted(tab.totals.items())]
        rows["sales_tax"] += [dict(contract=contract, after_line=i, bid_no=r, tax_printed=v, tax=wa.number(v), raw_file=file)
                              for (i, r), v in sorted(tab.tax.items())]
        rows["estimate_items"] += [i for i in items if i["bid_no"] == wa.ESTIMATE]
        rows["bid_items"] += [i for i in items if i["bid_no"] != wa.ESTIMATE]
    for page in histories.values():
        rows["history_bids"] += [dict(contract=wa.contract_key(page["contract"]), job=page["job"], opened=page["opened"], awarded=page["awarded"],
                                      estimate_printed=page["estimate_printed"], counties=page["counties"],
                                      **{k: b[k] for k in ("reject_code", "vendor_id", "bidder", "total_printed")},
                                      rank="" if b["rank"] is None else b["rank"], raw_file=page["file"], page=page["page"]) for b in page["bids"]]
    columns = COLUMNS | {name: ITEM_COLUMNS for name in ("bid_items", "estimate_items", "quarantine_items")}
    return {name: pd.DataFrame(rows[name], columns=columns[name]) for name in columns}


def iso(text):
    day = wa.calendar(text)
    return day.isoformat() if day else ""


# ---- checks across the load ----

def accounted(jobs, files, t, not_found):
    """Every tabulation on WSDOT's lists is used, quarantined, or has no file, and the reason is known."""
    used, held = set(t["contracts"].raw_file), set(t["quarantine"].raw_file)
    missing = {name for _, name in jobs} - set(files)
    unknown = missing - not_found
    ok = not unknown and not used & held and used | held == set(files) and len(used) == len(t["contracts"])
    return Check("Every listed tabulation is used, quarantined or has no file", "PASS" if ok else "FAIL",
                 f"{len(jobs):,} listed = {len(used):,} used + {len(held):,} quarantined + {len(missing)} whose link leads nowhere"
                 + (f"; unexplained: {listed(sorted(unknown))}" if unknown else ""))


def held_checks(results, t):
    """One line per check in check_washington.py, plus the two that need more than one file. Only quarantined ones may fail."""
    out, why = [], t["quarantine"].set_index("raw_file").quarantined_because
    names = {f: c for f, c in zip(t["quarantine"].raw_file, t["quarantine"].contract)}
    readable = len(results) - sum(ORDER[0] in wrong for _, _, wrong in results)
    for name in ORDER:
        failed = [names[f] for f, _, wrong in results if name in wrong]
        total = len(results) if name == ORDER[0] else readable
        out.append(Check(name, "HELD" if failed else "PASS", f"{total - len(failed):,} of {total:,} files" + (
            f"; quarantined: {listed(sorted(failed), 60)}" if failed else "")))
    c = t["contracts"]
    failed = [names[f] for f, reason in why.items() if HISTORY_CHECK in reason]
    covered = int((c.history_file != "").sum())
    out.append(Check(HISTORY_CHECK, "HELD" if failed else "PASS", f"{covered:,} of {covered + len(failed):,} contracts found in the histories; "
                     f"{int(c.flag_history_cents_off.astype(bool).sum())} of them, flagged, have a bid a cent or two off; {int(c.flag_history_differs.astype(bool).sum())}, flagged, have a bigger difference the owner approved; "
                     f"{len(c) - covered:,} used contracts aren't in them" + (f"; quarantined: {listed(sorted(failed), 60)}" if failed else "")))
    twice = [names[f] for f, reason in why.items() if ONCE_CHECK in reason]
    out.append(Check(ONCE_CHECK, "HELD" if twice else "PASS", f"{len(c):,} contracts used once each" + (
        f"; second or conflicting files held: {listed(sorted(twice), 40)}" if twice else "")))
    return out


def notes(t, differ):
    """Things a person should look at. They don't change which contracts are used."""
    c = t["contracts"]
    out = []
    for flag, name in (("flag_item_number_skipped", "Item numbers run without a gap"), ("flag_estimate_differs", "The estimate agrees with the bid history"),
                       ("flag_rejections_differ", "Both documents reject the same bids"),
                       ("flag_not_low_to_high", "Bidders are listed from the lowest total up"),
                       ("flag_pages_left_out", "WSDOT posted every page its report counts")):
        odd = c[c[flag].astype(bool)]
        base = c if flag in ("flag_item_number_skipped", "flag_not_low_to_high", "flag_pages_left_out") else c[c.history_file != ""]
        out.append(verdict(name, len(odd), f"all {len(base):,} contracts", f"{len(odd)} of {len(base):,} differ, all flagged: "
                           + listed(sorted(odd.contract), 40)))
    out.append(verdict("WSDOT's two sets of bid histories agree with each other", differ, "every contract printed in both",
                       f"{len(differ)} contracts differ, and the later printing is used: {listed(differ, 40)}"))
    return out


def rounding(t):
    """Every used total is its own lines' sum, to within the limit. The biggest difference and all of them added are shown, so nothing can pile up unseen."""
    p = t["part_totals"]
    off = p[p.total_minus_lines != 0]
    sizes = [abs(x) for x in off.total_minus_lines]
    # WSDOT prints some totals twice (CONTRACT TOTAL and BASE TOTAL), so bids are counted, not totals
    return verdict(f"No total is more than ${ROUNDING_LIMIT} from the sum of its lines", [x for x in sizes if x > ROUNDING_LIMIT],
                   f"{len(p) - len(off):,} of {len(p):,} printed totals equal it exactly; {len(off):,} totals in {off.contract.nunique()} contracts, all flagged, "
                   f"match when only the total is rounded; largest ${max(sizes, default=0)}, all added together ${sum(sizes, wa.Decimal('0.00'))}",
                   f"{sum(x > ROUNDING_LIMIT for x in sizes)} are further off")


def unchanged(t, lines):
    """Each used contract's printed numbers in our tables, counted again in its untouched table."""
    wrong, numbers = [], 0
    pieces = {name: dict(list(t[name].groupby("contract"))) for name in ("bid_items", "estimate_items")}
    for contract, file in zip(t["contracts"].contract, t["contracts"].raw_file):
        ours = Counter()
        for name in pieces:
            for column in ("price_printed", "amount_printed"):
                ours += Counter(pieces[name][contract][column])
        ours += Counter(pieces["estimate_items"][contract].quantity_printed)
        ours.pop("", None)
        source = Counter(w["text"] for w in read_table(lines[file]))
        numbers += sum(ours.values())
        if ours - source:
            wrong.append(contract)
    return verdict("WSDOT's printed numbers are unchanged", wrong, f"all {numbers:,} equal the untouched tables", listed(wrong))


def keys(t):
    items, bidders, c = t["bid_items"], t["bidders"], t["contracts"]
    repeated = int(items.duplicated(["contract", "bid_no", "line"]).sum()) + int(t["estimate_items"].duplicated(["contract", "line"]).sum())
    repeated += int(c.contract.duplicated().sum()) + int(bidders.duplicated(["contract", "bid_no"]).sum())
    named = bidders[bidders.vendor_id != ""]
    twice = named[named.duplicated(["contract", "vendor_id"], keep=False)]
    return Check("Contract + bid + line is unique", "FAIL" if repeated else "PASS",
                 f"{len(items):,} bid lines and {len(t['estimate_items']):,} estimate lines, {repeated} repeated; "
                 f"{len(bidders) - len(named):,} of {len(bidders):,} bids have no contractor number; same number twice in one contract: "
                 f"{listed(sorted(set(twice.contract))) or 'none'}")


def schema(t):
    b, i, c = t["bidders"], pd.concat([t["bid_items"], t["estimate_items"]]), t["contracts"]
    wrong = {"bid total not above zero": (b.total <= 0).sum(), "bidder with no name": (b.bidder == "").sum(),
             "negative unit price outside a whole-line price": ((i.unit_price < 0) & ~i.lump_sum.astype(bool)).sum(),
             "negative quantity": (i.quantity < 0).sum(), "no unit": (i.unit == "").sum(), "no description": (i.description == "").sum(),
             "no opening date": (c.opened == "").sum(), "no title": (c.title == "").sum(),
             "opened outside the years loaded": (~c.opened.str[:4].isin(["", *(str(y) for y in range(HISTORY_FROM, 2100))])).sum()}
    wrong = {k: int(v) for k, v in wrong.items() if v}
    return verdict("Required values are present and in range", wrong, f"{len(i):,} item rows, {len(b):,} bids",
                   "; ".join(f"{k}: {v:,}" for k, v in wrong.items()))


def by_year(t):
    c, b, i, q = t["contracts"], t["bidders"], t["bid_items"], t["quarantine"]
    year = c.set_index("contract").listed_year
    out = pd.DataFrame({"used": c.groupby("listed_year").size(), "quarantined": q.groupby("listed_year").size(),
                        "bids": b.groupby(b.contract.map(year)).size(), "rejected_bids": b[b.rejected.astype(bool)].groupby(b.contract.map(year)).size(),
                        "item_rows": i.groupby(i.contract.map(year)).size(), "one_bidder": c[c.bidders == 1].groupby("listed_year").size(),
                        "in_history": c[c.history_file != ""].groupby("listed_year").size()})
    out = out.fillna(0).astype(int).rename_axis("year")
    return out.assign(files=out.used + out.quarantined, bids_per_contract=(out.bids / out.used).round(2),
                      rows_per_bid=(out.item_rows / out.bids).round(1)).reset_index()


def drift(t, years):
    """ALERT means a person should look. The load goes on either way, and its status doesn't change."""
    odd = [f"{r.year} {name.replace('_', ' ')} {getattr(r, name)}" for r in years.itertuples() for name, (low, high) in BANDS.items()
           if getattr(r, name) > high or getattr(r, name) < low and not (name == "files" and r.year == years.year.max())]       # the newest year may not be over
    odd += [f"new unit {u}" for u in sorted(set(t["bid_items"].unit) - UNITS)]
    ranges = "; ".join(f"{name.replace('_', ' ')} {low} to {high}" for name, (low, high) in BANDS.items())
    return Check("Drift alarm: a year far outside the others, or a new unit", "ALERT" if odd else "PASS",
                 (f"look at: {listed(odd)}. " if odd else "") + f"Ranges: {ranges}; {len(UNITS)} known units")


def spot_check(t):
    """20 contracts for the owner to look up by hand on BidTabs.us: two a year, then the most recent."""
    c = t["contracts"][t["contracts"].bidders >= 2].copy()
    c["order"] = [hashlib.sha256(x.encode()).hexdigest() for x in c.contract]
    picks = c.sort_values("order").groupby("listed_year").head(2).sort_values("opened", ascending=False).head(20)
    low = t["bidders"][t["bidders"]["rank"] == 1].set_index("contract")
    return pd.DataFrame([dict(contract=r.contract, let_date=r.opened, project=r.title, our_winning_total=low.total[r.contract],
                              our_bidder_count=r.bidders, bidtabs_winning_total="", bidtabs_bidder_count="", matches="", notes="")
                         for r in picks.itertuples()])


def golden_check(paths):
    waiting = [p.stem for p in paths if json.loads(p.read_text())["confirmed_by_owner"] is None]
    return Check("Two contracts match the owner's hand check", "NOT YET" if waiting or len(paths) < 2 else "PASS",
                 f"waiting for the owner: {listed(waiting) or 'no golden files yet'}" if waiting or len(paths) < 2 else "both confirmed")


def load_status(results):
    """A broken table stops the load. A failed cross-check leaves it provisional."""
    failed = {c.name for c in results if c.status == "FAIL"}
    if failed & {"Every listed tabulation is used, quarantined or has no file", "WSDOT's printed numbers are unchanged",
                 "Contract + bid + line is unique"}:
        return "stopped"
    return "provisional" if failed else "passed"


def places_of():
    """{file: [its places on WSDOT's lists]}."""
    tabs, _, _ = pages_listed()
    return {file_for(address, "tabulations"): rows for address, rows in tabs.items()}


def main():
    try:
        index = preserve()
        places = places_of()
        jobs = [(a, f) for a, f in wanted() if "/tabulations/" in f]
        newest = {e["url"]: e for e in entries()}
        files = {f: newest[BASE + a] for a, f in jobs if BASE + a in newest}
        with ProcessPoolExecutor(WORKERS) as pool:
            histories = [p for pages in pool.map(history_of, [x for f, x in index.items() if "/history/" in f and recent(f)]) for p in pages]
            results = list(pool.map(one, [(files[f], index[files[f]["file"]], [p["title"] for p in places[f]]) for f in sorted(files)], chunksize=4))
    except (ParseError, FileNotFoundError) as e:
        sys.exit(f"FAILED: {e}")
    lines = {f: index[e["file"]] for f, e in files.items()}
    results = [(f, tab, wrong) for f, (_, tab, wrong) in zip(sorted(files), results)]
    merged, differ = merge_histories(histories)
    t = build(results, files, places, merged, reviewed())
    missing = RAW / "washington/not_found.jsonl"
    not_found = {json.loads(x)["file"] for x in missing.read_text().splitlines()} if missing.exists() else set()
    years = by_year(t)
    checks = [accounted(jobs, files, t, not_found), *held_checks(results, t), rounding(t), *notes(t, differ), unchanged(t, lines), keys(t), schema(t),
              drift(t, years), golden_check(sorted(GOLDEN.glob("*.json")))]
    status = load_status(checks)
    OUT.mkdir(parents=True, exist_ok=True)
    for c in checks:
        print(f"{c.status:9}  {c.name}: {c.detail}")
    years.to_csv(OUT / "by_year.csv", index=False)
    t["quarantine"].to_csv(OUT / "quarantine.csv", index=False)
    source = f"{', '.join(sorted(p.name for p in newest_lists().values()))}; {len(files)} PDFs"
    (OUT / "checks.json").write_text(json.dumps({"source": source, "load": status, "listed": len(jobs), "checks": [asdict(c) for c in checks]},
                                                indent=2) + "\n")
    print(f"\n{years.to_string(index=False)}\n\nLoad: {status}")
    if status == "stopped":
        sys.exit("clean tables not written")
    write_tables(t, CLEAN)
    if not SPOT_CHECK.exists():                 # never overwritten: the owner fills it in by hand
        spot_check(t).to_csv(SPOT_CHECK, index=False)
    print(f"\nChanges logged in {washington_log.OUT}/:")
    for r in washington_log.write(t, source, status).itertuples():
        print(f"  {r.rows_affected:>7,} rows, {r.log_entries:>6,} log entries  {r.rule}")


def recent(file):
    """Is this bid history about any year we load? Its title on WSDOT's page gives its years."""
    _, histories, _ = pages_listed()
    title = next(r["title"] for a, r in histories.items() if file_for(a, "history") == re.sub(r"__\d{4}-\d\d-\d\d(?=\.)", "", file))
    return "current" in title or max(map(int, re.findall(r"\b(?:19|20)\d\d\b", title))) >= HISTORY_FROM


if __name__ == "__main__":
    main()
