"""The log of everything we do to Washington's files after preserving them, on every load.

data/changes/washington/ holds change_log.csv.gz, rules.csv, column_guide.csv and history.jsonl, laid out like the other
sources'. A change made the same way to every row of a contract is one entry with a row count.
"""
from decimal import Decimal
from pathlib import Path

import pandas as pd

from pipeline.texas_log import code_version, write_history

OUT = Path("data/changes/washington")
SAME = "Aaron, Dec 26, 2026. Same rule as Oregon's"
NEW = "Aaron, Dec 26, 2026"
RULES = {
    "Printed text turned into numbers": (
        "new column", "quantity, unit_price, amount, total, estimate and tax hold the printed number without $ signs, commas or "
        "brackets. ($1.00) and -1.00 are both minus one.",
        "The PDF holds text. WSDOT's text stays beside each number in a column ending in _printed.", SAME),
    "Whole-line price with no quantity counted as 1": (
        "new column", "Where no quantity is printed, quantity is 1, unit_price is the amount, and lump_sum is True.",
        "WSDOT prices lump sums, its own fixed estimates and calculated items as one amount. The current form prints a 0 unit price.", SAME),
    "Estimate kept apart from the bids": (
        "row moved", "The engineer's estimate for each item goes to estimate_items. WSDOT repeats it beside every group of three bidders; "
        "it's stored once, and a contract whose repeats differ goes to quarantine.",
        "It isn't a bid and must not be counted as one.", NEW),
    "Rejected bid marked": (
        "kept and flagged", "rejected is True where the tabulation says REJECTED about that bidder, gives a date for ALL BIDS REJECTED, or the bid history has "
        "code D or E beside it. rejected_by says which. A * in the history is kept in history_reject_code as a note only: WSDOT doesn't explain its codes, "
        "and bids with a * are rarely marked rejected in the tabulation. The bid stays in bidders and bid_items, and rejected_bids lists it with context. A bidder headed \"REJECTED BIDDER\" has no rank, so it's bid 101, 102 and so on.",
        "It's a real offer, so it's kept, but it couldn't win, so it must be told apart in price gaps.", NEW),
    "Contract held in quarantine": (
        "row moved", "The whole contract goes to quarantine if its PDF fails any check or disagrees with WSDOT's bid history on a bid.",
        "A total that can't be proven shouldn't be used, and half a contract would be misleading.", SAME),
    "Blank page skipped": (
        "left out", "A page with no text, lines, shapes or pictures is ignored. A page with shapes but no text fails the contract.",
        "Some files end with an empty page.", NEW),
    "Total rounded once": (
        "kept and flagged", "A printed total that isn't the sum of its printed lines is accepted only if every line is its quantity x price to the cent, "
        "the total equals the lines added without rounding and rounded once, and it's no more than 2 cents off. WSDOT's printed total is used as it is. sum_of_lines and total_minus_lines show the difference.",
        "WSDOT rounds some totals once, not line by line. Each total is compared with its own lines, so differences can't build up.", NEW),
    "Item number skipped": (
        "kept and flagged", "The contract is used if every printed total adds up without the missing number. skipped_items lists it.",
        "WSDOT doesn't say why the number is missing. Any page that uses these contracts must say so.", NEW),
    "Bid a cent or two off the bid history": (
        "kept and flagged", "The contract is used if the same ranked bid is no more than 2 cents apart in the tabulation and the bid history. The "
        "tabulation's total is used. history_minus_total shows the difference.",
        "WSDOT's two documents round differently. A bigger difference still holds the contract.", NEW),
    "Bid history differs, tabulation used": (
        "kept and flagged", "For the bids listed in pipeline/washington_reviewed.csv, the tabulation's total is used although the bid history's differs by "
        "more than 2 cents. It counts only while both totals are exactly the ones approved.",
        "The tabulation's items add up to its total. The history prints only a total, so it can't be checked.", NEW),
    "Pages left out by WSDOT": (
        "kept and flagged", "The report counts more pages than the file has. The contract is used, because its items add up "
        "to every printed total.", "We can't see what was on those pages.", NEW),
    "Estimate differs from the bid history": (
        "kept and flagged", "The tabulation's estimate is used, because its items add up to it. The history's is kept in "
        "history_estimate_printed.", "One of WSDOT's two documents is out of date, and they don't say which.", NEW)}
CENTS = Decimal("0.02")
COLUMNS = ["rule", "action", "contract", "rows", "raw_file", "wsdot_column", "as_received", "our_column", "used", "now_in"]


def change_log(t):
    entries = []

    def add(rule, contract, rows, file, **more):
        entries.append(dict(rule=rule, action=RULES[rule][0], contract=contract, rows=int(rows), raw_file=file) | more)

    for name in ("bid_items", "estimate_items", "quarantine_items"):
        for (contract, file), g in t[name].groupby(["contract", "raw_file"]):
            add("Printed text turned into numbers", contract, len(g), file, wsdot_column="quantity_printed, price_printed, amount_printed",
                our_column="quantity, unit_price, amount", now_in=name)
            if blank := int((g.quantity_printed == "").sum()):
                add("Whole-line price with no quantity counted as 1", contract, blank, file, wsdot_column="quantity_printed, price_printed",
                    as_received="blank, or a 0 unit price", our_column="quantity, unit_price, lump_sum", used="1, the amount, True", now_in=name)
    for (contract, file), g in t["estimate_items"].groupby(["contract", "raw_file"]):
        add("Estimate kept apart from the bids", contract, len(g), file, wsdot_column="ENGR'S. EST.", now_in="estimate_items")
    for r in t["bidders"][t["bidders"].rejected.astype(bool)].itertuples():
        add("Rejected bid marked", r.contract, 1, r.raw_file, as_received=f"rank {r.rank or 'none'}, {r.bidder}; {r.rejected_by}", our_column="rejected",
            used="True", now_in="bidders")
    rows = t["quarantine_items"].groupby("raw_file").size()
    for r in t["quarantine"].itertuples():
        add("Contract held in quarantine", r.contract, rows.get(r.raw_file, 0), r.raw_file, as_received=r.quarantined_because,
            used="not used", now_in="quarantine, quarantine_items")
    totals = t["part_totals"]
    for r in totals[totals.total_minus_lines != 0].itertuples():
        add("Total rounded once", r.contract, 1, r.raw_file, wsdot_column=f"total of {r.covers}, bid {r.bid_no}", as_received=r.total_printed,
            our_column="total, sum_of_lines", used=f"{r.total}; the lines add up to {r.sum_of_lines}", now_in="part_totals")
    b = t["bidders"]
    for r in b[[x not in ("", 0) for x in b.history_minus_total]].itertuples():
        add("Bid a cent or two off the bid history" if abs(r.history_minus_total) <= CENTS else "Bid history differs, tabulation used", r.contract, 1, r.raw_file, wsdot_column=f"total of bid {r.bid_no}",
            as_received=f"tabulation {r.total_printed}, history {r.history_total_printed}", our_column="total, history_minus_total", used=str(r.total), now_in="bidders")
    c = t["contracts"]
    for r in c[c.flag_item_number_skipped.astype(bool)].itertuples():
        add("Item number skipped", r.contract, 1, r.raw_file, wsdot_column="ITEM NO.", as_received=f"no item {r.skipped_items}",
            our_column="skipped_items", used="contract used", now_in="contracts")
    for r in c[c.blank_pages > 0].itertuples():
        add("Blank page skipped", r.contract, r.blank_pages, r.raw_file, as_received=f"{r.blank_pages} of {r.pages} pages", used="not used",
            now_in="contracts")
    for r in c[c.flag_pages_left_out.astype(bool)].itertuples():
        add("Pages left out by WSDOT", r.contract, 1, r.raw_file, as_received=f"counts {r.pages_counted} pages, has {r.pages - r.blank_pages}",
            our_column="flag_pages_left_out", used="True", now_in="contracts")
    for r in c[c.flag_estimate_differs.astype(bool)].itertuples():
        add("Estimate differs from the bid history", r.contract, 1, r.raw_file, as_received=f"history: {r.history_estimate_printed}",
            our_column="estimate", used=r.estimate_printed, now_in="contracts")
    return pd.DataFrame(entries, columns=COLUMNS)


def rules_table(log):
    rows, entries = log.groupby("rule")["rows"].sum(), log.rule.value_counts()
    return pd.DataFrame([dict(rule=rule, action=action, what_we_do=what, why=why, approved_by=who,
                              rows_affected=int(rows.get(rule, 0)), log_entries=int(entries.get(rule, 0)))
                         for rule, (action, what, why, who) in RULES.items()])


WSDOT = {"job", "region", "highway", "counties", "title", "part", "section", "line", "description", "unit", "quantity_printed", "price_printed",
         "amount_printed", "estimate_printed", "vendor_id", "bidder", "total_printed", "tax_printed", "listed_title", "history_estimate_printed",
         "history_total_printed", "history_reject_code", "reject_code"}
CALCULATED = {
    "contract": "WSDOT's contract number without leading zeros", "opened": "the bid opening date, as a date; blank if WSDOT left it out",
    "awarded": "the award date, as a date; the bid history's 00/00/0000 means none", "layout": "which of WSDOT's two forms the PDF uses",
    "all_rejected": "the date WSDOT rejected every bid; blank if it didn't", "remarks": "other words printed under a bidder, and which bid",
    "pages": "pages in the PDF", "pages_counted": "how many pages the report says it has; blank on the older form",
    "blank_pages": "pages with nothing on them", "bidders": "bids in the tabulation, rejected ones included",
    "rejected_bidders": "bids that either document rejects",
    "standing_bidders": "bidders minus rejected_bidders", "rejected_by": "which document rejects the bid: tabulation, bid history or both",
    "history_minus_total": "the bid history's total minus ours; more than 2 cents only where flag_history_differs is True; blank if no history has the bid",
    "flag_history_cents_off": "a bid is a cent or two different in the bid history",
    "flag_history_differs": "a bid is more than 2 cents different in the bid history, and the owner approved using the tabulation",
    "percent_over_estimate": "the bid compared with the engineer's estimate, in percent; blank if they cover different parts of the job",
    "bids_received": "bids in the tabulation, rejected ones included", "bids_standing": "bids that weren't rejected",
    "lowest_standing_total": "the lowest bid that wasn't rejected; blank if all were",
    "below_lowest_standing": "the rejected bid was lower than every bid that stood; blank if all were rejected",
    "all_bids_rejected": "no bid was left standing", "items": "different items in the PDF", "estimate": "estimate_printed as a number",
    "estimate_covers": "the parts of the job in that estimate", "listed_year": "the year heading it's under on WSDOT's page",
    "listed_month": "which of WSDOT's monthly pages it's on", "history_file": "the bid history it was compared with; blank if none has it",
    "skipped_items": "item numbers missing from the PDF", "flag_item_number_skipped": "an item number is missing, but every total adds up",
    "flag_total_rounded_once": "a total is a cent or two from the sum of its printed lines, and exact when only the total is rounded",
    "sum_of_lines": "the printed amounts it covers, added up", "total_minus_lines": "total minus sum_of_lines; never more than 2 cents",
    "flag_pages_left_out": "the report counts more pages than the file has", "flag_not_low_to_high": "the ranks aren't in order of total",
    "flag_estimate_differs": "the bid history gives another estimate",
    "flag_rejections_differ": "only one document rejects a bid (D or E in the bid history, REJECTED in the tabulation)",
    "bid_no": "the printed rank; 101 and up for a rejected bidder with no rank; 0 for the estimate",
    "rank": "WSDOT's rank as a number; blank if it printed none", "total_covers": "the parts of the job in that total: ALL, or a base and alternates",
    "covers": "the parts of the job in that total", "total": "total_printed as a number", "rejected": "either document rejects this bid",
    "after_line": "the last item above the sales tax line", "tax": "tax_printed as a number",
    "quantity": "the printed quantity as a number; 1 where none is printed", "unit_price": "the printed unit price as a number; the amount where "
    "no quantity is printed", "amount": "the printed amount as a number", "lump_sum": "the whole line is priced at once",
    "raw_file": "the file it came from", "raw_sha256": "that file's SHA-256", "url": "where we downloaded it", "downloaded_at": "when we downloaded it",
    "page": "its page in the PDF", "quarantined_because": "the checks it failed"}


def column_guide(t):
    """Label every column. A new column without a label stops the load (KeyError)."""
    return pd.DataFrame([(name, c, "WSDOT, text as printed" if c in WSDOT else "Calculated by us", "" if c in WSDOT else CALCULATED[c])
                         for name, table in t.items() for c in table], columns=["table", "column", "origin", "how"])


def write(t, source, status, out=OUT):
    out.mkdir(parents=True, exist_ok=True)
    log = change_log(t)
    rules = rules_table(log)
    log.to_csv(out / "change_log.csv.gz", index=False, compression={"method": "gzip", "mtime": 0})
    rules.to_csv(out / "rules.csv", index=False)
    column_guide(t).to_csv(out / "column_guide.csv", index=False)
    write_history(out / "history.jsonl", log, source, code_version(), status)
    return rules
