"""Check what the 2027 airfare forecast is built on, then write its clean tables and the log of every change.

Run from the repository root:  python -m pipeline.checks_airfares

Statuses are the same as in checks.py. A failure stops the load and nothing is written, except the one in REPORTED: it's
printed as failed and leaves the load provisional. The owner decided on Jan 1, 2027 to keep those rows and show the failure.
"""
import calendar
import csv
import json
import re
import sys
from collections import defaultdict
from dataclasses import asdict
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pandera.pandas as pa

from pipeline import parse_airfares as pr
from pipeline import preserve_airfares as keep
from pipeline.airfare_forecast import TRIP_YEARS, name, quarter
from pipeline.checks import Check, listed, verdict
from pipeline.parse_texas import ParseError
from pipeline.texas_log import code_version, write_history

OUT = Path("data/checks/airfares")
CHANGES = Path("data/changes/airfares")
MADE_ON = date(2027, 1, 1)
SHORT = {"2025Q4": 2, "2026Q4": 2}          # quarters with only two months of the airfare price index
HALF_CENT = .005
TRIP = ["year", "quarter", "citymarketid_1", "citymarketid_2"]
REPORTED = {"Each trip is listed once a quarter"}


def schema(fares):
    number = pa.Check.str_matches(r"^\d+(\.\d+)?$")
    above_zero = pa.Check(lambda s: s.astype(float) > 0)
    plan = pa.DataFrameSchema({
        ":id": pa.Column(str, unique=True), "year": pa.Column(str, pa.Check.isin([str(y) for y in range(1996, 2027)])),
        "quarter": pa.Column(str, pa.Check.isin(list("1234"))), "fare": pa.Column(str, [number, above_zero]),
        "passengers": pa.Column(str, [number, above_zero])})
    try:
        plan.validate(fares, lazy=True)
        odd = []
    except pa.errors.SchemaErrors as e:             # the column and rule only: a failing value could be a 2026 fare
        odd = sorted({f"{r.column}: {r.check}" for r in e.failure_cases.itertuples()})
    return verdict("Schema", odd, f"{len(fares):,} rows, every ID once, every fare and passenger count above zero",
                   f"{len(odd)} problems: {listed(odd, 5)}")


def repeats(fares):
    """Rows that list a trip already listed for that quarter, with the same fare and passengers."""
    return fares[fares.duplicated(TRIP)]


def once(fares):
    some = repeats(fares)
    return verdict("Each trip is listed once a quarter", len(some), f"all {len(fares):,}", f"{len(some)} repeated: " + listed(
        f"{r.city1} to {r.city2}, {r.year}Q{r.quarter}" for r in some.itertuples()))


def every_row(fares, pull):
    said = {json.loads((pull / f"fares_count_{w}.json").read_text())[0]["n"] for w in ("before", "after")}
    return verdict("Every row the government lists is here", said != {str(len(fares))}, f"{len(fares):,}", f"{len(fares):,}, not {said}")


def national_again(t, pull):
    """Add it all up a second way: exact decimals, straight from the raw pages."""
    money, people = defaultdict(Decimal), defaultdict(Decimal)
    for page in sorted(pull.glob("fares_page_*.csv")):
        with open(page, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                q, n = f"{r['year']}Q{r['quarter']}", Decimal(r["passengers"])
                money[q] += Decimal(r["fare"]) * n
                people[q] += n
    ours = t["quarters"].dropna(subset="fare").set_index("quarter").fare
    odd = [q for q in sorted(set(ours.index) | set(money)) if q not in ours or abs(float(money[q] / people[q]) - ours[q]) > 1e-9]
    return verdict("The national average adds up a second way", odd, f"all {len(ours)} quarters, exactly", listed(odd))


def no_gaps(t):
    q = t["quarters"].set_index("quarter")
    used = [name(i) for i in range(pr.FIRST, pr.LAST + 1)]
    odd = [f"{x}: no fare or fuel" for x in used if q.loc[x, ["fare", "fuel"]].isna().any()]
    odd += [f"{x}: {n:.0f} weeks of fuel prices" for x, n in q.loc[used].fuel_weeks.items() if not 12 <= n <= 14]
    months = q.price_index_months
    odd += [f"{x}: {n:.0f} months of the price index" for x, n in months.items() if n != SHORT.get(x, 3)]
    if list(months.index) != [name(i) for i in range(pr.INDEX_FIRST, pr.INDEX_LAST + 1)]:
        odd.append("the price index skips a quarter")
    return verdict("No quarter is missing", odd, f"{used[0]} to {used[-1]}; two-month price index in {' and '.join(SHORT)} only", listed(odd))


def outlook_again(t, cells_path):
    """EIA's quarters are its months weighted by how much jet fuel was used. Work them out from the workbook."""
    cells = pd.read_csv(cells_path, dtype=str, keep_default_na=False)
    at = {s: {(int(r), int(c)): v for r, c, v in zip(g.row, g.column, g.value)} for s, g in cells.groupby("sheet") if s in ("2tab", "4atab")}
    row = {s: next(r for (r, c), v in at[s].items() if c == 1 and v == code) for s, code in (("2tab", "JKTCUUS_$"), ("4atab", "JFTCPUS"))}
    start = {s: next(c for (r, c), v in at[s].items() if r == 3 and v == "2025") for s in at}
    odd = []
    for i, r in enumerate(t["outlook"].itertuples()):
        year, first = int(r.quarter[:4]), 3 * (i % 4)
        days = [calendar.monthrange(year, first + k + 1)[1] for k in range(3)]
        price, used = ([float(at[s][row[s], start[s] + 3 * i + k]) for k in range(3)] for s in ("2tab", "4atab"))
        weights = [d * u for d, u in zip(days, used)]
        worked_out = sum(p * w for p, w in zip(price, weights)) / sum(weights)
        if abs(worked_out - r.fuel) > HALF_CENT + 1e-9:
            odd.append(f"{r.quarter}: printed {r.as_printed}, worked out {worked_out:.3f}")
    return verdict("EIA's printed quarters match its workbook", odd or len(t["outlook"]) != 12, "all 12, to the cent", listed(odd))


def trips_in_place(t, fares):
    """Each trip fare is the source's own, and none is from after 2025."""
    trips, source = t["trips"], fares.set_index(":id")
    want = {(c, f"{y}Q{q}") for c in pr.CITIES for y in TRIP_YEARS for q in range(1, 5)}
    odd = [f"{c} {q}" for c, q in want ^ set(zip(trips.city, trips.quarter))]
    for r in trips.itertuples():
        s = source.loc[r.source_row]
        if (float(s.fare), f"{s.year}Q{s.quarter}", {s.city1, s.city2}) != (r.fare, r.quarter, {pr.HOME, pr.CITIES[r.city]}):
            odd.append(f"{r.city} {r.quarter}")
    return verdict("Trip fares are the source's, 2024 and 2025 only", odd or len(trips) != len(want), f"all {len(trips)}", listed(odd))


def released(pull=keep.PULL):
    """{source: the day its publisher last updated it}, from what the publisher itself said at download."""
    at = keep.manifest(pull)
    days = {"fares": datetime.fromtimestamp(json.loads((pull / "fares_metadata_after.json").read_text())["rowsUpdatedAt"], timezone.utc).date()}
    for s in keep.SERIES:
        said = re.findall(r"Updated:\s*([A-Z][a-z]{2} \d{1,2}, \d{4})", re.sub(r"<[^>]+>", " ", (pull / f"{s}_page.html").read_text(encoding="utf-8")))
        if len(set(said)) != 1:
            raise ParseError(f"can't tell when {s} was updated: {said}")
        days[s] = datetime.strptime(said[0], "%b %d, %Y").date()
    days["outlook"] = datetime.strptime(at[keep.PDF]["last_modified"], "%a, %d %b %Y %H:%M:%S GMT").date()
    return days


def in_time(days):
    odd = [f"{k} {d}" for k, d in days.items() if d > MADE_ON]
    if days["outlook"] != date(2026, 12, 8):
        odd.append(f"the outlook is dated {days['outlook']}, not December 8, 2026")
    return verdict("Everything was public before the forecast was made", odd, ", ".join(f"{k} {d}" for k, d in days.items()), listed(odd))


def run(tables, fares, t, pull=keep.PULL):
    return [Check("Raw files match their SHA-256", "PASS", f"all {len(keep.manifest(pull))}, and the untouched tables equal them"),
            every_row(fares, pull), schema(fares), once(fares), national_again(t, pull), no_gaps(t),
            outlook_again(t, tables["outlook_cells"]), trips_in_place(t, fares), in_time(released(pull))]


# ---- the change log ----

OK_BY = "Aaron, Jan 1, 2027 (task 01 plan)"
RULES = {
    "Fares weighted by passengers": ("new table", "The national fare is every row's fare x passengers, divided by all the passengers.",
                                     "A plain average would count a tiny route as much as a busy one.", OK_BY),
    "Repeated rows kept": ("kept and flagged", "A trip listed twice in a quarter counts twice, as the method says: every row.",
                           "Dropping the copies moves one quarter's average by a fifth of a cent and no published number.",
                           "Aaron, Jan 1, 2027: keep both, and leave the check failing"),
    "Weekly fuel prices averaged": ("new table", "A quarter's fuel price is the average of its weekly prices.", "Fares are quarterly.", OK_BY),
    "Price index with a month missing": ("kept and flagged", "The average of the two months there are; the third stays blank.",
                                         "October 2025 was never published, and December 2026 isn't out yet.", OK_BY),
    "Later months left out": ("left out", "Fuel prices after June 2026 aren't used; the energy outlook's yearly changes are.",
                              "The method says so: fares and fuel stop at the same quarter.", OK_BY)}


def change_log(t, tables, fares):
    q = t["quarters"]
    fuel = pd.read_csv(tables["WJFUELUSGULF"], dtype=str, keep_default_na=False)
    late = int((fuel.observation_date > "2026-06-30").sum())
    rows = [dict(rule="Fares weighted by passengers", quarter=r.quarter, received=f"{r.fare_rows:.0f} fares", used=r.fare, rows=int(r.fare_rows))
            for r in q.dropna(subset="fare").itertuples()]
    rows += [dict(rule="Weekly fuel prices averaged", quarter=r.quarter, received=f"{r.fuel_weeks:.0f} prices", used=r.fuel, rows=int(r.fuel_weeks))
             for r in q.dropna(subset="fuel").itertuples()]
    rows += [dict(rule="Price index with a month missing", quarter=r.quarter, received=f"{r.price_index_months:.0f} months", used=r.price_index,
                  rows=int(r.price_index_months)) for r in q[q.quarter.isin(SHORT)].itertuples()]
    rows += [dict(rule="Repeated rows kept", quarter=f"{r.year}Q{r.quarter}", received=f"row {getattr(r, '_1')}, {r.city1} to {r.city2}", used="kept", rows=1)
             for r in repeats(fares).itertuples()]
    rows.append(dict(rule="Later months left out", quarter="after 2026Q2", received=f"{late} prices", used="not used", rows=late))
    return pd.DataFrame(rows)


THEIRS = {("outlook", "as_printed"): "EIA's, unchanged", ("trips", "fare"): "the source's, unchanged", ("trips", "source_row"): "the source's row ID"}
OURS = {"quarter": "the year and quarter", "city": "our short name for the other end of the trip", "fare": "fare x passengers, added up, over passengers",
        "fare_rows": "rows behind the average", "passengers_a_day": "passengers added up", "fuel": "average for the quarter, dollars a gallon",
        "fuel_weeks": "weekly prices averaged", "price_index": "average of the months there are", "price_index_months": "months averaged"}


def write_log(t, tables, fares, source, status, out=CHANGES):
    out.mkdir(parents=True, exist_ok=True)
    log = change_log(t, tables, fares)
    log.to_csv(out / "change_log.csv", index=False)
    counts = log.groupby("rule")["rows"].sum()
    pd.DataFrame([dict(rule=r, action=a, what_we_do=w, why=y, approved_by=b, rows_affected=int(counts[r]))
                  for r, (a, w, y, b) in RULES.items()]).to_csv(out / "rules.csv", index=False)
    pd.DataFrame([(k, c, "The source's" if (k, c) in THEIRS else "Calculated by us", THEIRS.get((k, c)) or OURS[c]) for k, v in t.items() for c in v],
                 columns=["table", "column", "origin", "how"]).to_csv(out / "column_guide.csv", index=False)
    write_history(out / "history.jsonl", log, source, code_version(), status)


def main():
    try:
        tables = keep.preserve()
        fares, t = pr.clean(tables)
        results = run(tables, fares, t)
    except (ParseError, FileNotFoundError) as e:
        sys.exit(f"FAILED: {e}")
    for c in results:
        print(f"{c.status:9}  {c.name}: {c.detail}")
    failed = {c.name for c in results if c.status != "PASS"}
    status = "stopped" if failed - REPORTED else "provisional" if failed else "passed"
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "checks.json").write_text(json.dumps({"source": keep.PULL.name, "load": status, "checks": [asdict(c) for c in results]}, indent=2) + "\n")
    print(f"\nLoad: {status}")
    if status == "stopped":
        sys.exit("clean tables not written")
    pr.write(t)
    write_log(t, tables, fares, keep.PULL.name, status)


if __name__ == "__main__":
    main()
