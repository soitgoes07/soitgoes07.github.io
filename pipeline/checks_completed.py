"""Check TxDOT's completed-project files. Prints every result and writes them to data/checks/txdot_completed/.

Run from the repository root:  python -m pipeline.checks_completed      (after python -m pipeline.checks)

It preserves the Excel files as untouched tables, keeps one row per contract, runs every check, and writes the clean
tables, the results and the change log. Statuses are the same as in checks.py. The award check uses the bid tables;
quarantined bid openings aren't in them. Changing a threshold here needs the owner's OK.
"""
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

import openpyxl
import pandas as pd
import pandera.pandas as pa
from openpyxl.utils.datetime import to_excel

from pipeline import completed_log
from pipeline import parse_completed as pc
from pipeline.checks import Check, listed, verdict
from pipeline.parse_texas import OUT as BIDS
from pipeline.parse_texas import ParseError
from pipeline.preserve_completed import RAW, preserve, read_cells

OUT = Path("data/checks/txdot_completed")
TIEOUT = Path(__file__).resolve().parent / "completed_tieout.json"
AWARD_CHECK = "Award equals the rank-1 bid"
# The bid feed cut off fractions of a cent. Only these exact amounts are the known gap; it's reported, not tolerated.
KNOWN_AWARD_GAPS = {("0500-01-155", Decimal("709916.99"), Decimal("709916.95"))}
ROW_CHANGE = 20                         # percent, against the previous load
# The fewest and most rows in the first 19 files, widened by 20%, as for the bid feed's monthly bands.
HALF_YEAR_ROWS = (257, 610)             # 322 to 508
FULL_YEAR_ROWS = (547, 1146)            # 684 to 955
DISTRICTS = {"ABILENE", "AMARILLO", "ATLANTA", "AUSTIN", "BEAUMONT", "BROWNWOOD", "BRYAN", "CHILDRESS",
             "CORPUS CHRISTI", "DALLAS", "EL PASO", "FORT WORTH", "HOUSTON", "LAREDO", "LUBBOCK", "LUFKIN", "ODESSA",
             "PARIS", "PHARR", "SAN ANGELO", "SAN ANTONIO", "TYLER", "WACO", "WICHITA FALLS", "YOAKUM"}


# ---- the files ----

def same_value(stored, value):
    if isinstance(value, (datetime, date, time, timedelta)):
        return abs(float(stored) - to_excel(value)) < 1e-6
    if isinstance(value, bool):
        return stored == str(int(value))
    if isinstance(value, (int, float)):
        return float(stored) == float(value)
    return (value or "") == stored


def compare_reader(job):
    """Cells where openpyxl, a separate Excel reader, disagrees with the untouched table."""
    path, table = job
    ours = {(c["sheet"], c["column"] + c["row"]): c["stored"] for c in read_cells(table)}
    book = openpyxl.load_workbook(path, data_only=True)
    theirs = {(s.title, c.coordinate): c.value for s in book.worksheets for r in s.iter_rows() for c in r
              if c.value is not None}
    odd = [k for k in ours.keys() | theirs.keys()
           if not (same_value(ours[k], theirs.get(k)) if k in ours else False)]
    return path.name, len(ours), odd


def second_reader(preserved, raw=RAW):
    with ProcessPoolExecutor(4) as pool:
        results = list(pool.map(compare_reader, [(raw / e["file"], t) for t, e in preserved]))
    odd = [f"{name} {sheet}!{cell}" for name, _, cells in results for sheet, cell in cells]
    return verdict("A second Excel reader finds the same cells", odd,
                   f"all {sum(n for _, n, _ in results):,} cells in {len(results)} files",
                   f"{len(odd):,} cells differ: {listed(odd, 5)}")


# ---- the rows ----

def reconcile(received, t):
    places = [(f, n) for x in t.values() for f, n in zip(x.raw_file, x.raw_row)]
    same = sorted(places) == sorted((r["raw_file"], r["raw_row"]) for r in received)
    text = (f"{len(received):,} rows received {'=' if same else 'do not match'} {len(t['contracts']):,} used + "
            f"{len(t['superseded_rows']):,} superseded + {len(t['quarantine']):,} quarantined")
    return Check("Every row is used, superseded or quarantined", "PASS" if same else "FAIL", text)


def unchanged(preserved, t):
    """Every TxDOT value in the clean tables still equals the untouched tables on disk."""
    fresh = {(r["raw_file"], r["raw_row"]): [r[c] for c in pc.TXDOT] for r in pc.read_all(preserved)}
    rows = [((f, n), values) for x in t.values() for f, n, values in zip(x.raw_file, x.raw_row, x[pc.TXDOT].values.tolist())]
    changed = [k for k, values in rows if fresh.pop(k, None) != values]
    return verdict("TxDOT's own values are unchanged", changed or fresh,
                   f"all {len(pc.TXDOT)} columns of all {len(rows):,} rows equal the untouched tables",
                   f"{len(changed):,} rows differ and {len(fresh):,} are missing")


def schema(t):
    amount = lambda **k: pa.Column(object, pa.Check(lambda v: isinstance(v, Decimal) and -v.as_tuple().exponent == 2,
                                                   element_wise=True), **k)
    days = pa.Column(object, pa.Check(lambda v: isinstance(v, int) and v >= 0, element_wise=True))
    plan = pa.DataFrameSchema(
        {"contract": pa.Column(object, pa.Check.str_matches(r"^\d{4}-\d{2}-\d{3}$"), unique=True),
         "district": pa.Column(object, pa.Check.isin(DISTRICTS)),
         "county": pa.Column(object, pa.Check.str_length(min_value=1)),
         "award": amount(), "change_orders": amount(), "paid": amount(), "third_party": amount(nullable=True),
         "days_allowed": days, "days_charged": days,
         "fiscal_year": pa.Column(object, pa.Check(lambda v: isinstance(v, int) and v >= 2017, element_wise=True))})
    try:
        plan.validate(t["contracts"], lazy=True)
    except pa.errors.SchemaErrors as e:
        cases = e.failure_cases
        return Check("Schema: types, IDs, districts, amounts, one row per contract", "FAIL",
                     f"{len(cases):,} problems, first: {cases.iloc[0].to_dict()}")
    return Check("Schema: types, IDs, districts, amounts, one row per contract", "PASS",
                 f"{len(t['contracts']):,} contracts, each once, in {t['contracts'].district.nunique()} districts")


def is_full_year(name):
    first, _ = pc.period(name)
    return first.month == 3 and first.year >= pc.FULL_YEAR_FROM


def file_sizes(rows):
    """A half-empty or doubled new file would barely move the total, so each file is checked too."""
    sizes = rows.groupby("raw_file").size()
    odd = [f"{f}: {n:,}" for f, n in sizes.items()
           if not (lambda low, high: low <= n <= high)(*(FULL_YEAR_ROWS if is_full_year(f) else HALF_YEAR_ROWS))]
    return verdict("Each file has a usual number of rows", odd, f"all {len(sizes)} files", listed(odd))


def one_row_per_file(rows):
    odd = rows[rows.duplicated(["raw_file", "contract"], keep=False)]
    return verdict("No file lists a contract twice", len(odd), f"all {rows.raw_file.nunique()} files",
                   f"{len(odd)} rows: {listed(set(odd.contract))}")


def dates(rows):
    """Each final date falls in the half year, or from fiscal 2022 the full year, its file covers."""
    odd = []
    for r in rows.itertuples():
        first, last = pc.period(r.raw_file)
        if is_full_year(r.raw_file):
            first = date(first.year - 1, 9, 1)
        if r.finished is None or not first <= r.finished <= last:
            odd.append(f"{r.raw_file} row {r.raw_row}")
    return verdict("Final dates fall in the period each file covers", odd, f"all {len(rows):,} rows",
                   f"{len(odd):,} rows: {listed(odd, 5)}")


def full_years(rows):
    """From fiscal 2022 the March-August file must hold every contract from the September-February file."""
    ids = {pc.period(f): set(g.contract) for f, g in rows.groupby("raw_file")}
    missing, count = [], 0
    for (first, _), later in ids.items():
        if first.month == 3 and first.year >= pc.FULL_YEAR_FROM:
            earlier = next((v for (f, _), v in ids.items() if f == date(first.year - 1, 9, 1)), set())
            missing += sorted(earlier - later)
            count += len(earlier)
    return verdict("Full-year files repeat every first-half contract", missing, f"all {count:,}",
                   f"{len(missing)} missing: {listed(missing)}")


def bridge(contracts):
    three = contracts[contracts.third_party.notna()]
    steps = three.award + three.third_party + three.other_change_orders + three.everything_else
    bad = int((steps != three.paid).sum()) + int(
        (contracts.award + contracts.change_orders + contracts.everything_else != contracts.paid).sum())
    return verdict("Award plus every step equals amount paid", bad,
                   f"to the cent on all {len(contracts):,} contracts, with the third-party step on {len(three):,}",
                   f"{bad:,} contracts don't add up")


def third_party_blank(rows):
    odd = rows[(rows.finished >= pc.THIRD_PARTY_FROM) != rows.third_party.notna()]
    return verdict("Third-party amounts exist only from September 2022", len(odd),
                   "blank on every earlier row and present on every later one", f"{len(odd):,} rows don't fit")


# ---- against outside figures ----

def tieout(rows, published):
    year = published["fiscal_year"]
    file_rows = pc.as_published(rows, f"-0301{year % 100:02d}")
    good, total = pc.score(file_rows, published["budget"])
    ours, theirs = pc.rate(good, total), Decimal(published["published_percent"])
    text = f"{good} of {total} = {ours}% against {theirs}%"
    name = f"Fiscal {year} on-budget result matches TxDOT's"
    if ours != theirs:
        return Check(name, "FAIL", text)
    if not published["confirmed_on_txdot"]:
        return Check(name, "NOT YET", f"{text}, but that figure isn't confirmed on TxDOT's site: {published['note']}")
    return Check(name, "PASS", f"{text}; seen on TxDOT's site {published['confirmed_on_txdot']}")


def read_bids(folder=BIDS):
    """Bids for the latest opening of each contract. Quarantined openings aren't in these tables."""
    read = lambda name: pd.read_csv(folder / f"{name}.csv.gz", dtype=str, keep_default_na=False)
    bids, lettings = read("bids"), read("lettings")
    return bids[~bids.letting_id.isin(lettings[lettings.flag_rebid_later == "True"].letting_id)]


def award_match(contracts, bids):
    """Each contract's award beside its rank-1 bid, for contracts in both sources."""
    first = bids[(bids["rank"] == "1") & bids.contract.isin(contracts.contract)]
    both = first[["contract", "letting_id", "bid_total"]].merge(contracts[["contract", "award"]], on="contract")
    return both.assign(difference=both.award - both.bid_total.map(Decimal))


def award_check(match):
    off = match[match.difference != 0]
    good = len(match) - len(off)
    if match.contract.duplicated().any():
        return Check(AWARD_CHECK, "FAIL", "a contract matched two bid openings")
    text = f"{good} of {len(match)} to the cent"
    text += "".join(f"; {r.contract}: ${r.award:,} awarded, ${Decimal(r.bid_total):,} bid" for r in off.itertuples())
    return Check(AWARD_CHECK, "FAIL" if len(off) or not len(match) else "PASS", text)


def row_change(rows, previous):
    name = "Row count is close to the previous load"
    if previous is None:
        return Check(name, "NOT YET", f"needs a second load; this one has {rows:,} rows")
    change = 100 * abs(rows - previous) / previous
    return verdict(name, change > ROW_CHANGE, f"{rows:,} against {previous:,}", f"{rows:,} against {previous:,}")


def load_status(results, match):
    """Only the known award gap may fail. Anything else stops the load."""
    failed = {c.name for c in results if c.status == "FAIL"}
    off = match[match.difference != 0]
    surprises = {(r.contract, r.award, Decimal(r.bid_total)) for r in off.itertuples()} - KNOWN_AWARD_GAPS
    if failed - {AWARD_CHECK} or surprises or not len(match) or match.contract.duplicated().any():
        return "stopped"
    return "provisional" if failed else "passed"


# ---- tables for the owner ----

def by_year(contracts):
    out = []
    for year, g in contracts.groupby("fiscal_year"):
        award = g.award.sum()
        row = dict(fiscal_year=year, contracts=len(g), award=award, paid=g.paid.sum(),
                   paid_vs_award=pc.rate(g.growth.sum(), award), net_change_orders=pc.rate(g.change_orders.sum(), award))
        for budget in ("award", "third_party", "all_changes"):
            known = bool(g[f"ok_{budget}"].notna().all())
            row |= {f"ok_{budget}": pc.score(g, budget)[0] if known else None,
                    f"ok_{budget}_percent": pc.rate(*pc.score(g, budget)) if known else None,
                    f"under_{budget}": int(g[f"under_{budget}"].sum()) if known else None}
        out.append(row)
    return pd.DataFrame(out)


def yearly_as_published(rows):
    """Each full-year file scored as TxDOT published it, to compare with TxDOT's dashboard by hand."""
    out = []
    for name in sorted({f for f in rows.raw_file if (p := pc.period(f)[0]).month == 3 and p.year >= 2023}):
        g = pc.as_published(rows, name)
        out.append(dict(fiscal_year=pc.period(name)[0].year, contracts=len(g)) | {
            f"{b}{part}": value for b in ("award", "third_party", "all_changes")
            for part, value in (("_ok", pc.score(g, b)[0]), ("_percent", pc.rate(*pc.score(g, b))))})
    return pd.DataFrame(out).assign(txdot_dashboard="")


def budget_column(rows):
    """Which formula each file's own under/over budget column follows. Evidence for never using it."""
    out = []
    for name, g in rows.groupby("raw_file"):
        g = g[g[["award", "change_orders", "paid"]].notna().all(axis=1)]
        got = g.txdot_under_over_budget.map(lambda v: Decimal(v).quantize(pc.CENT) if v else None)
        third = g.third_party.map(lambda v: Decimal(0) if v is None else v)
        out.append(dict(file=name, period_start=pc.period(name)[0], rows=len(g),
                        paid_minus_award_minus_all_changes=int((got == g.paid - g.award - g.change_orders).sum()),
                        award_minus_paid=int((got == g.award - g.paid).sum()),
                        paid_minus_award_minus_third_party=int((got == g.paid - g.award - third).sum()),
                        sign_reversed_all_changes=int((got == g.award + g.change_orders - g.paid).sum())))
    return pd.DataFrame(out).sort_values("period_start")


def main():
    try:
        preserved = preserve()
        received = pc.read_all(preserved)
        t = pc.clean(received)
        bids = read_bids()
    except (ParseError, FileNotFoundError) as e:
        sys.exit(f"FAILED: {e}")
    print(f"{len(preserved)} Excel files preserved untouched\n")
    OUT.mkdir(parents=True, exist_ok=True)
    source = f"{len(preserved)} files, newest {max(preserved, key=lambda p: pc.period(p[1]['file']))[1]['file']}"
    history = OUT / "loads.json"
    saved = json.loads(history.read_text()) if history.exists() else {}
    earlier = [n for s, n in saved.items() if s != source]
    contracts, rows = t["contracts"], pc.every_row(t)
    match = award_match(contracts, bids)
    results = [second_reader(preserved), reconcile(received, t), unchanged(preserved, t), schema(t),
               one_row_per_file(rows), file_sizes(rows), dates(rows),
               full_years(rows), third_party_blank(rows), bridge(contracts),
               tieout(rows, json.loads(TIEOUT.read_text())), award_check(match),
               row_change(len(rows), earlier[-1] if earlier else None)]
    status = load_status(results, match)
    for c in results:
        print(f"{c.status:9}  {c.name}: {c.detail}")
    tables = {"by_fiscal_year": by_year(contracts), "yearly_as_published": yearly_as_published(rows),
              "budget_column": budget_column(rows), "award_match": match}
    for name, table in tables.items():
        table.to_csv(OUT / f"{name}.csv", index=False)
    bid_load = json.loads((BIDS.parents[1] / "checks/texas/checks.json").read_text())["load"]
    (OUT / "checks.json").write_text(json.dumps(
        {"source": source, "load": status, "bid_tables_load": bid_load, "checks": [asdict(c) for c in results]},
        indent=2) + "\n")
    print(f"\nLoad: {status}")
    if status == "stopped":
        sys.exit("clean tables not written")
    pc.write(t)
    print(f"\nChanges logged in {completed_log.OUT}/:")
    for r in completed_log.write(t, source, status).itertuples():
        print(f"  {r.rows_affected:>7,} rows, {r.log_entries:>6,} log entries  {r.rule}")
    history.write_text(json.dumps({**{s: n for s, n in saved.items() if s != source}, source: len(rows)}) + "\n")


if __name__ == "__main__":
    main()
