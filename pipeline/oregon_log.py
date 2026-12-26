"""The log of everything we do to Oregon's files after preserving them, on every load.

data/changes/oregon/ holds change_log.csv.gz, rules.csv, column_guide.csv and history.jsonl, laid out like the other
sources'. A change made the same way to every row of a contract is one entry with a row count.
"""
from pathlib import Path

import pandas as pd

from pipeline.texas_log import code_version, write_history

OUT = Path("data/changes/oregon")
PLAN = "Aaron, Dec 26, 2026 (task 4 plan)"
QUIRKS = "Aaron, Dec 26, 2026 (\"Read all 11 and teach the PDF readers\")"
RULES = {
    "Printed text turned into numbers": (
        "new column", "quantity, unit_price, amount and total hold the printed number without $ signs, commas or brackets.",
        "The PDF holds text. ODOT's text stays beside each number in a column ending in _printed.", PLAN),
    "Lump sum with no quantity counted as 1": (
        "new column", "quantity is 1 where the older layout prints only the word LUMP.",
        "The newer layout prints (1.000) for the same thing.", PLAN),
    "Price split over two lines joined": (
        "new column", "price_printed joins a price that ends at its decimal point with the five decimals right below it.",
        "ODOT's column is too narrow for prices of $10 million or more, so the form wraps them.", QUIRKS),
    "Total printed twice counted once": (
        "left out", "A bidder's total repeated at the foot of the page before the totals page is ignored if it's the same amount in "
        "the same column. Any other stray amount still quarantines the contract.",
        "ODOT's form sometimes prints a total on both pages.", QUIRKS),
    "Contract held in quarantine": (
        "row moved", "The whole contract goes to quarantine if its PDF fails any check.",
        "A total that can't be proven shouldn't be used, and half a contract would be misleading.", PLAN),
    "Spreadsheet number or date converted": (
        "new column", "quantity is rounded to 3 places and amount to the cent, and opened is a calendar date. The stored values are "
        "kept in columns ending in _received.", "Excel stores dates as day counts, and some numbers with tiny errors.", PLAN),
    "Bidder dropped after the opening": (
        "kept and flagged", "Spreadsheet rows with no rank go to dropped_bidder_items. They're left out of bidder counts and gaps.",
        "They appear to be bids ODOT set aside after the opening, and the official tabulation doesn't list them.", PLAN),
    "File named for another contract": (
        "kept and flagged", "The contract number printed inside the PDF decides, not the file's name.",
        "ODOT mistyped the number in the file's address.", PLAN),
    "Opening date differs from ODOT's list": (
        "kept and flagged", "opened is the date printed in the PDF; the list's date is kept in listed_opened.",
        "One of ODOT's two dates is wrong, and the files don't say which.", PLAN)}
COLUMNS = ["rule", "action", "contract", "rows", "raw_file", "odot_column", "as_received", "our_column", "used", "now_in"]


def change_log(t):
    entries = []

    def add(rule, contract, rows, file, **more):
        entries.append(dict(rule=rule, action=RULES[rule][0], contract=contract, rows=rows, raw_file=file) | more)

    for name in ("bid_items", "quarantine_items"):
        for (contract, file), g in t[name].groupby(["contract", "raw_file"]):
            add("Printed text turned into numbers", contract, len(g), file, odot_column="quantity_printed, price_printed, amount_printed",
                our_column="quantity, unit_price, amount", now_in=name)
            if blank := int((g.quantity_printed == "").sum()):
                add("Lump sum with no quantity counted as 1", contract, blank, file, odot_column="quantity_printed", as_received="LUMP",
                    our_column="quantity", used="1", now_in=name)
    split = t["bid_items"][t["bid_items"].flag_price_wrapped.astype(bool)]
    for r in split.itertuples():
        add("Price split over two lines joined", r.contract, 1, r.raw_file, as_received=f"{r.price_printed[:-5]} | {r.price_printed[-5:]}",
            our_column="price_printed", used=r.price_printed, now_in="bid_items")
    for r in t["contracts"][t["contracts"].totals_printed_twice != ""].itertuples():
        add("Total printed twice counted once", r.contract, len(r.totals_printed_twice.split("; ")), r.raw_file,
            as_received=r.totals_printed_twice, used="not used", now_in="contracts")
    rows = t["quarantine_items"].groupby("contract").size()
    for r in t["quarantine"].itertuples():
        add("Contract held in quarantine", r.contract, int(rows.get(r.contract, 0)), r.raw_file, as_received=r.quarantined_because,
            used="not used", now_in="quarantine, quarantine_items")
    for (contract, file), g in t["dropped_bidder_items"].groupby(["contract", "raw_file"]):
        add("Bidder dropped after the opening", contract, len(g), file, odot_column="VENDOR RANKING", as_received="blank",
            used="not used", now_in="dropped_bidder_items")
        add("Spreadsheet number or date converted", contract, len(g), file, odot_column="BID DATE, QUANTITY, EXTENDED AMT.",
            our_column="opened, quantity, amount", now_in="dropped_bidder_items")
    c = t["contracts"]
    for r in c[c.flag_file_named_for_another.astype(bool)].itertuples():
        add("File named for another contract", r.contract, 1, r.raw_file, as_received=r.url.rsplit("/", 1)[1],
            our_column="contract", used=r.contract, now_in="contracts")
    for r in c[c.flag_opened_differs.astype(bool)].itertuples():
        add("Opening date differs from ODOT's list", r.contract, 1, r.raw_file, as_received=f"list: {r.listed_opened}",
            our_column="opened", used=r.opened, now_in="contracts")
    return pd.DataFrame(entries, columns=COLUMNS)


def rules_table(log):
    rows, entries = log.groupby("rule")["rows"].sum(), log.rule.value_counts()
    return pd.DataFrame([dict(rule=rule, action=action, what_we_do=what, why=why, approved_by=who,
                              rows_affected=int(rows.get(rule, 0)), log_entries=int(entries.get(rule, 0)))
                         for rule, (action, what, why, who) in RULES.items()])


ODOT = {"call", "region", "project", "vendor_id", "bidder", "total_printed", "percent_printed", "rank", "section", "title", "line",
        "item", "alt", "description", "unit", "quantity_printed", "price_printed", "amount_printed", "counties", "listed_opened", "opened_received",
        "quantity_received", "unit_price_received", "amount_received"}
CALCULATED = {
    "contract": "the contract number on ODOT's list, digits only", "opened": "the bid opening date, as a date",
    "layout": "which of ODOT's two layouts the PDF uses", "pages": "pages in the PDF", "bidders": "bidders on page 1",
    "items": "different items in the PDF", "in_spreadsheet": "also in ODOT's yearly spreadsheet; blank if it wasn't compared",
    "left_out_of_spreadsheet": "item codes in the PDF but not in the spreadsheet",
    "dropped_bidder_rows": "spreadsheet rows with no rank, which aren't in the PDF", "listed_page": "which of ODOT's two lists it's on",
    "flag_opened_differs": "the PDF and the list give different dates", "flag_file_named_for_another": "the file's name has another number",
    "flag_price_wrapped": "ODOT printed this price on two lines, and we joined them",
    "totals_printed_twice": "bidder totals ODOT also printed at the foot of an earlier page",
    "raw_file": "the file it came from", "raw_sha256": "that file's SHA-256", "url": "where we downloaded it",
    "downloaded_at": "when we downloaded it", "raw_row": "its row in the spreadsheet", "page": "its page in the PDF",
    "total": "total_printed as a number", "quantity": "the printed quantity as a number; 1 for a lump sum without one",
    "unit_price": "the printed unit price as a number", "amount": "the printed amount as a number",
    "lump_sum": "the whole item is priced at once, so amount = unit_price whatever the quantity",
    "quarantined_because": "the checks it failed"}


def column_guide(t):
    """Label every column. A new column without a label stops the load (KeyError)."""
    return pd.DataFrame([(name, c, "ODOT, text as printed" if c in ODOT else "Calculated by us", "" if c in ODOT else CALCULATED[c])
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
