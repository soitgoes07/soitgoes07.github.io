"""Turn the untouched cell tables into one row per completed contract. Downloads nothing.

Run by:  python -m pipeline.checks_completed

Columns named txdot_... hold TxDOT's text exactly as stored in the file. Everything else is ours. Money is exact
decimals, never floats. The files' own under/over budget column is kept as received and never used: its meaning
changes from file to file.
"""
import re
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pandas as pd

from pipeline.parse_texas import ParseError, write_tables
from pipeline.preserve_completed import read_cells

OUT = Path("data/clean/txdot_completed")
CENT = Decimal("0.01")
STRAY = Decimal("0.000001")             # Excel stores 5447354.40 as 5447354.4000000004; more than this isn't that
OVER, UNDER = Decimal("1.10"), Decimal("0.90")      # "no more than 10% over", and "more than 10% under"
THIRD_PARTY_FROM = date(2022, 9, 1)     # earlier files have no third-party column
FULL_YEAR_FROM = 2022                   # from here the March-August file covers the whole fiscal year

# Every heading TxDOT has used, and one name for each. An unknown heading stops the load.
HEADINGS = {
    "DISTRICT": "district", "COUNTY": "county", "HIGHWAY": "highway", "C C S J": "ccsj", "CCSJ": "ccsj",
    "DATE FINAL ESTIMATE PAID": "date_final_estimate_paid", "CONTRACT AWARD": "contract_award",
    "CONTRACT AWARD AMOUNT": "contract_award", "CHANGE ORDERS": "change_orders", "CHANGE ORDERS (CO)": "change_orders",
    "CO BY THRD PRTY": "co_by_third_party", "AMOUNT PAID": "amount_paid", "UNDER/OVER BUDGET": "under_over_budget",
    "OVER/UNDER BUDGET": "under_over_budget", "UNDER OVER BUDGET": "under_over_budget",
    "CONTRACT DAYS": "contract_days", "DAYS ADDED": "days_added", "DAYS USED": "charged_days",
    "CHARGED DAYS": "charged_days", "THIRD PARTY DAYS ADDED": "third_party_days_added",
    "UNDER/OVER SCHEDULE": "under_over_schedule", "OVER/UNDER SCHEDULE": "under_over_schedule",
    "UNDER OVER SCHEDULE": "under_over_schedule", "OT": "on_time", "NOT": "not_on_time", "OT W/COs": "on_time",
    "NOT W/COs": "not_on_time", "MONTH": "month", "MMM_YY": "mmm_yy", "QUARTER FINALED": "quarter_finaled",
    "QUARTER": "quarter", "CONSULTANT DESIGN": "consultant_design", "A + B PROJECT": "a_b_project",
    "CEI PROJECT": "cei_project", "PROJECT SIZE": "project_size", "FY_CMPL": "fy_cmpl"}
ALWAYS = {"district", "county", "highway", "ccsj", "date_final_estimate_paid", "contract_award", "change_orders",
          "amount_paid", "under_over_budget", "contract_days", "days_added", "charged_days", "under_over_schedule"}
TXDOT = [f"txdot_{name}" for name in dict.fromkeys(HEADINGS.values())]
MONEY = {"award": "contract_award", "change_orders": "change_orders", "third_party": "co_by_third_party",
         "paid": "amount_paid"}
DAYS = {"days_allowed": "contract_days", "days_added": "days_added", "days_charged": "charged_days"}
PLACES = ["district", "county", "highway"]
COMPARED = ["finished", *MONEY, *DAYS, "third_party_days", *PLACES]


def period(name):
    """The half year in a file's name, as (first day, last day)."""
    found = re.search(r"-(03|09)01(\d\d)(__|\.)", Path(name).name)
    if not found:
        raise ParseError(f"{name}: can't read the period in its name")
    year = 2000 + int(found[2])
    if found[1] == "03":
        return date(year, 3, 1), date(year, 8, 31)
    return date(year, 9, 1), date(year + 1, 3, 1) - timedelta(days=1)


def fiscal_year(day):
    return day.year + (day.month >= 9)


def spaced(text):
    return " ".join(text.split())


def contract_id(text):
    """TxDOT's 0000-00-000 form. The first four files stored it as a number, losing dashes and leading zeros."""
    if re.fullmatch(r"\d{4}-\d{2}-\d{3}", text):
        return text
    if re.fullmatch(r"\d{4,9}", text):
        return f"{text.zfill(9)[:4]}-{text.zfill(9)[4:6]}-{text.zfill(9)[6:]}"
    return None


def money(text):
    """A stored amount to the cent, or None if it's blank, not a number, or really has fractions of a cent."""
    if not re.fullmatch(r"-?\d+(\.\d+)?([eE]-?\d+)?", text):
        return None
    exact = Decimal(text)
    cents = exact.quantize(CENT, ROUND_HALF_UP)
    return cents if abs(exact - cents) < STRAY else None


def excel_date(text):
    return date(1899, 12, 30) + timedelta(days=int(text)) if re.fullmatch(r"\d{5}", text) else None


def read_file(table, entry):
    """The contract rows of a file's one visible sheet, with TxDOT's text untouched."""
    everything = read_cells(table)
    visible = {c["sheet"] for c in everything if c["sheet_state"] == "visible"}
    if len(visible) != 1:
        raise ParseError(f"{entry['file']}: expected one visible sheet, found {sorted(visible)}")
    rows, columns = {}, None
    for c in everything:
        if c["sheet"] in visible:
            rows.setdefault(int(c["row"]), {})[c["column"]] = c
    out = []
    for number in sorted(rows):
        row = rows[number]
        if columns is None:
            headings = {col: spaced(c["stored"]) for col, c in row.items()}
            if "DISTRICT" in headings.values():
                unknown = sorted(set(headings.values()) - set(HEADINGS))
                if unknown:
                    raise ParseError(f"{entry['file']}: unknown column names {unknown}")
                columns = {col: HEADINGS[h] for col, h in headings.items()}
                if len(set(columns.values())) != len(columns) or not ALWAYS <= set(columns.values()):
                    raise ParseError(f"{entry['file']}: repeated or missing columns: {sorted(columns.values())}")
            continue
        if set(row) - set(columns):
            raise ParseError(f"{entry['file']} row {number}: values outside the named columns {sorted(set(row) - set(columns))}")
        record = dict.fromkeys(TXDOT, "") | {f"txdot_{columns[col]}": c["stored"] for col, c in row.items()}
        out.append(record | {"raw_file": entry["file"], "raw_row": number, "downloaded_at": entry["downloaded_at"],
                             "flag_hidden_row": any(c["row_hidden"] for c in row.values()),
                             "has_third_party": "co_by_third_party" in columns.values()})
    if not out:
        raise ParseError(f"{entry['file']}: no contract rows found")
    return out


def read_all(preserved):
    return [row for table, entry in preserved for row in read_file(table, entry)]


def add_ours(row):
    """TxDOT's text plus our typed values, and what's wrong with the row if anything is."""
    r = dict(row)
    r["contract"] = contract_id(row["txdot_ccsj"].strip())
    r["finished"] = excel_date(row["txdot_date_final_estimate_paid"])
    r["fiscal_year"] = fiscal_year(r["finished"]) if r["finished"] else None
    for ours in PLACES:
        r[ours] = spaced(row[f"txdot_{ours}"]).upper()
    for ours, theirs in MONEY.items():
        r[ours] = money(row[f"txdot_{theirs}"])
    for ours, theirs in DAYS.items():
        text = row[f"txdot_{theirs}"]
        r[ours] = int(text) if re.fullmatch(r"-?\d+", text) else None
    text = row["txdot_third_party_days_added"]
    r["third_party_days"] = int(text) if re.fullmatch(r"-?\d+", text) else None
    needed = ["contract", "finished", "award", "change_orders", "paid", *DAYS] + (
        ["third_party"] if row["has_third_party"] else [])
    problems = [f"{c} is missing or unreadable" for c in needed if r[c] is None]
    problems += [f"{c} isn't above zero" for c in ("award", "paid") if r[c] is not None and r[c] <= 0]
    r["quarantined_because"] = "; ".join(problems)
    return r


def order(r):
    """Latest file wins: by the period it covers, then by when a reissued file was downloaded."""
    return period(r["raw_file"])[0], r["downloaded_at"], r["finished"] or date.min, r["raw_row"]


def budgets(r):
    """The three budgets, the bridge between award and paid, and how the contract scores on each."""
    third = r["third_party"]
    bases = {"award": r["award"], "third_party": None if third is None else r["award"] + third,
             "all_changes": r["award"] + r["change_orders"]}
    out = {"growth": r["paid"] - r["award"],
           "other_change_orders": None if third is None else r["change_orders"] - third,
           "everything_else": r["paid"] - r["award"] - r["change_orders"]}
    for name, base in bases.items():
        out[f"budget_{name}"] = base
        out[f"ok_{name}"] = None if base is None else r["paid"] <= base * OVER
        out[f"under_{name}"] = None if base is None else r["paid"] < base * UNDER
    return out


def clean(received):
    """Every received row ends up in exactly one table: contracts, superseded_rows or quarantine."""
    rows = [add_ours(r) for r in received]
    unreadable = [f"{r['raw_file']} row {r['raw_row']}: {r['txdot_ccsj']!r}" for r in rows if r["contract"] is None]
    if unreadable:                      # can't tell which contract to hold, so an older row could slip in
        raise ParseError(f"unreadable contract IDs: {', '.join(unreadable[:5])}")
    newest = {}
    for r in rows:
        half = period(r["raw_file"])
        newest[half] = max(newest.get(half, ("", "")), (r["downloaded_at"], r["raw_file"]))
    groups, used, older, held = {}, [], [], []
    for r in rows:
        groups.setdefault(r["contract"], []).append(r)
    for group in groups.values():
        *before, last = sorted(group, key=order)
        why = ("another row for this contract is held" if any(r["quarantined_because"] for r in group) else
               "TxDOT's reissued file no longer lists this contract"
               if newest[period(last["raw_file"])][1] != last["raw_file"] else "")
        if why:
            held += [r | {"quarantined_because": r["quarantined_because"] or why} for r in group]
            continue
        used.append(last | budgets(last) | {"rows_received": len(group)})
        for r in before:
            changed = [c for c in COMPARED if r[c] != last[c] and not (
                c.startswith("third_party") and None in (r[c], last[c]))]
            older.append(r | {
                "superseded_by_file": last["raw_file"], "superseded_by_row": last["raw_row"],
                "changed_since": ", ".join(changed),
                "superseded_because": "final date changed" if "finished" in changed else
                "amounts changed" if set(changed) & set(MONEY) else
                "other details changed" if changed else "repeated unchanged"})
    base = list(add_ours(received[0]))[:-1] if received else []
    frames = {
        "contracts": (used, [*base, *(budgets(used[0]) if used else []), "rows_received"]),
        "superseded_rows": (older, [*base, "superseded_by_file", "superseded_by_row", "superseded_because",
                                    "changed_since"]),
        "quarantine": (held, [*base, "quarantined_because"])}
    out = {}
    for name, (records, columns) in frames.items():
        t = pd.DataFrame([[r[c] for c in columns] for r in records], columns=columns, dtype=object)
        out[name] = t.sort_values(["contract", "raw_file", "raw_row"], key=lambda s: s.astype(str)).reset_index(drop=True)
    return out


def write(tables, out=OUT):
    write_tables(tables, out)


# ---- figures used by the checks, the report and, later, the page ----

def score(rows, budget):
    """(contracts no more than 10% over this budget, contracts)."""
    ok = rows[f"ok_{budget}"]
    return int(ok.sum()), len(ok)


def rate(good, total):
    """A percentage to two decimals, half up."""
    return (Decimal(100 * good) / total).quantize(CENT, ROUND_HALF_UP)


def as_published(rows, name_part):
    """One file's rows, scored as TxDOT published them: before later files replaced any. Rows that can't be scored
    are left out, so the count of contracts shows it."""
    part = rows[[name_part in f for f in rows.raw_file]]
    newest = part[(part.downloaded_at == part.downloaded_at.max()) & part[["award", "change_orders", "paid"]].notna().all(axis=1)]
    return pd.concat([newest, pd.DataFrame([budgets(r) for r in newest.to_dict("records")], index=newest.index)], axis=1)


def every_row(tables):
    base = [c for c in tables["superseded_rows"] if c in set(tables["contracts"]) & set(tables["quarantine"])]
    return pd.concat([t[base] for t in tables.values() if len(t)], ignore_index=True)
