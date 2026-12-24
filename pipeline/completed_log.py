"""The log of everything we do to the completed-project files after preserving them, on every load.

data/changes/txdot_completed/ holds change_log.csv.gz, rules.csv, column_guide.csv and history.jsonl, laid out like
the bid data's in texas_log.py. A change that covers a whole file the same way is one entry with a row count.
"""
from decimal import Decimal
from pathlib import Path

import pandas as pd

from pipeline.parse_completed import DAYS, MONEY, PLACES, TXDOT
from pipeline.texas_log import code_version, write_history

OUT = Path("data/changes/txdot_completed")
PLAN = "Aaron, Dec 23, 2026 (task 3b plan)"
RULES = {
    "Older row for a contract set aside": (
        "row moved", "The row from the latest file is used; earlier ones go to superseded_rows with what changed.",
        "From fiscal 2022 the March-August file repeats the whole year, and some contracts return with a new date or "
        "amount. Adding every row would count them twice.", PLAN),
    "Contract held in quarantine": (
        "row moved", "Every row of a contract goes to quarantine if any of them has a missing or unreadable value, "
        "or if TxDOT reissued a file without it.",
        "A bad or withdrawn row shouldn't be replaced by an older one without anyone noticing.", PLAN),
    "Contract ID rebuilt": (
        "new column", "contract pads the number to nine digits and restores the dashes.",
        "The first four files store the ID as a number, which drops dashes and leading zeros.", PLAN),
    "Date read from Excel's day count": (
        "new column", "finished is the calendar date for Excel's number of days since December 30, 1899.",
        "Excel stores dates as numbers.", PLAN),
    "Stray digits removed from an amount": (
        "new column", "The amount is rounded to the cent. Anything further than a millionth of a dollar from a whole "
        "cent would be quarantined, not rounded.",
        "Excel stores some amounts with tiny errors, such as 5447354.4000000004.", PLAN),
    "Place text standardized": (
        "new column", "district, county and highway use capitals and single spaces.",
        "The same place is typed several ways.", PLAN),
    "Hidden row used": (
        "kept and flagged", "Rows hidden on the visible sheet are used like any other, and flagged.",
        "They're the first half of the year, repeated. TxDOT's yearly result only works with them, and six carry "
        "newer change-order amounts.", PLAN),
    "Third-party change orders left blank": (
        "kept and flagged", "third_party stays blank, never zero, for files without that column.",
        "TxDOT added the column in September 2022.", PLAN),
    "Under/over budget column not used": (
        "left out", "Budget results are recalculated from award, change orders and amount paid.",
        "The column's meaning changes between files with no notice.", PLAN)}
COLUMNS = ["rule", "action", "contract", "rows", "raw_file", "raw_row", "txdot_column", "as_received", "our_column",
           "used", "now_in"]


def change_log(tables):
    rows = pd.concat([t.assign(now_in=name) for name, t in tables.items() if len(t)], ignore_index=True)
    parts = []

    def add(rule, some, **more):
        if len(some):
            parts.append(some[["contract", "raw_file", "raw_row", "now_in"]].assign(rule=rule, rows=1, **more))

    def per_file(rule, some, **more):
        for name, group in some.groupby("raw_file"):
            parts.append(pd.DataFrame([dict(rule=rule, raw_file=name, rows=len(group), now_in="contracts, superseded_rows")
                                       | more]))

    older = tables["superseded_rows"].assign(now_in="superseded_rows")
    add("Older row for a contract set aside", older, as_received=older.changed_since.map(
        lambda c: f"changed since: {c}" if c else "same values"),
        used=older.superseded_by_file + " row " + older.superseded_by_row.astype(str))
    held = tables["quarantine"].assign(now_in="quarantine")
    add("Contract held in quarantine", held, as_received=held.quarantined_because, used="not used")
    for rule, theirs, ours in (("Contract ID rebuilt", "txdot_ccsj", "contract"),
                               ("Date read from Excel's day count", "txdot_date_final_estimate_paid", "finished"),
                               *(("Place text standardized", f"txdot_{c}", c) for c in PLACES)):
        some = rows[rows[ours].astype(str) != rows[theirs]]
        add(rule, some, txdot_column=theirs, as_received=some[theirs], our_column=ours, used=some[ours].astype(str))
    for ours, theirs in MONEY.items():
        some = rows[[v is not None and Decimal(t) != v for v, t in zip(rows[ours], rows[f"txdot_{theirs}"])]]
        add("Stray digits removed from an amount", some, txdot_column=f"txdot_{theirs}",
            as_received=some[f"txdot_{theirs}"], our_column=ours, used=some[ours].astype(str))
    per_file("Hidden row used", rows[rows.flag_hidden_row.astype(bool)], our_column="flag_hidden_row")
    per_file("Third-party change orders left blank", rows[~rows.has_third_party.astype(bool)], our_column="third_party")
    per_file("Under/over budget column not used", rows, txdot_column="txdot_under_over_budget", used="not used")
    log = pd.concat(parts, ignore_index=True)
    log["action"] = [RULES[r][0] for r in log.rule]
    log = log.reindex(columns=COLUMNS)
    log["raw_row"] = log.raw_row.astype("Int64")
    return log


def rules_table(log):
    once = log.drop_duplicates(["rule", "raw_file", "raw_row"])         # a row can have several amounts changed
    rows, entries = once.groupby("rule")["rows"].sum(), log.rule.value_counts()
    return pd.DataFrame([dict(rule=rule, action=action, what_we_do=what, why=why, approved_by=who,
                              rows_affected=int(rows.get(rule, 0)), log_entries=int(entries.get(rule, 0)))
                         for rule, (action, what, why, who) in RULES.items()])


CALCULATED = {
    "raw_file": "the Excel file the row came from", "raw_row": "its row number in that file",
    "downloaded_at": "when we downloaded the file", "flag_hidden_row": "TxDOT hid this row on the visible sheet",
    "has_third_party": "the file has a third-party change-order column", "contract": "txdot_ccsj as 0000-00-000",
    "finished": "txdot_date_final_estimate_paid as a date", "fiscal_year": "September to August, from finished",
    "district": "txdot_district, capitals and single spaces", "county": "txdot_county, capitals and single spaces",
    "highway": "txdot_highway, capitals and single spaces",
    **{ours: f"txdot_{theirs} to the cent" for ours, theirs in MONEY.items()},
    **{ours: f"txdot_{theirs} as a whole number" for ours, theirs in DAYS.items()},
    "third_party_days": "txdot_third_party_days_added as a whole number; blank for files without that column",
    "growth": "paid - award", "other_change_orders": "change_orders - third_party",
    "everything_else": "paid - award - change_orders", "budget_award": "award",
    "budget_third_party": "award + third_party", "budget_all_changes": "award + change_orders",
    "rows_received": "rows TxDOT published for this contract", "superseded_by_file": "the file of the row we use",
    "superseded_by_row": "its row number", "superseded_because": "why this row was set aside",
    "changed_since": "our columns whose value differs in the row we use", "quarantined_because": "why it's held",
    **{f"ok_{b}": f"paid is no more than 10% over budget_{b}" for b in ("award", "third_party", "all_changes")},
    **{f"under_{b}": f"paid is more than 10% under budget_{b}" for b in ("award", "third_party", "all_changes")}}


def column_guide(tables):
    """Label every column. A new column without a label stops the load (KeyError)."""
    return pd.DataFrame([(name, c, "TxDOT, unchanged" if c in TXDOT else "Calculated by us",
                          "" if c in TXDOT else CALCULATED[c]) for name, t in tables.items() for c in t],
                        columns=["table", "column", "origin", "how"])


def write(tables, source, status, out=OUT):
    out.mkdir(parents=True, exist_ok=True)
    log = change_log(tables)
    rules = rules_table(log)
    log.to_csv(out / "change_log.csv.gz", index=False, compression={"method": "gzip", "mtime": 0})
    rules.to_csv(out / "rules.csv", index=False)
    column_guide(tables).to_csv(out / "column_guide.csv", index=False)
    write_history(out / "history.jsonl", log, source, code_version(), status)
    return rules
