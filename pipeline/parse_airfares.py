"""Turn the untouched airfare downloads into the three small tables the 2027 forecast reads. Reads only data/source/.

  quarters  the average US fare, jet fuel and the airfare price index, one row a quarter
  outlook   EIA's wholesale jet fuel price by quarter, 2025 to 2027, as printed in its December 2026 outlook
  trips     the average fare between Nashville and five cities, by quarter, 2024 and 2025 only

The Spirit test is locked, so no single trip's 2026 fare is ever picked out: rows outside TRIP_YEARS are dropped
before a trip is looked for. The 2026 rows are used only inside the national average.
"""
import re
from pathlib import Path

import pandas as pd

from pipeline.airfare_forecast import TRIP_YEARS, name, quarter
from pipeline.parse_texas import ParseError

CLEAN = Path("data/clean/airfares")
FIRST, LAST = quarter("1996Q1"), quarter("2026Q2")          # the fares used
INDEX_FIRST, INDEX_LAST = quarter("1995Q1"), quarter("2026Q4")
HOME = "Nashville, TN"
CITIES = {"New York": "New York City, NY (Metropolitan Area)", "Miami": "Miami, FL (Metropolitan Area)",
          "Los Angeles": "Los Angeles, CA (Metropolitan Area)", "Orlando": "Orlando, FL", "Denver": "Denver, CO"}


def read_fares(path):
    """Only the columns used. Text, so nothing is converted before the checks see it."""
    return pd.read_csv(path, dtype=str, keep_default_na=False,
                       usecols=[":id", "year", "quarter", "citymarketid_1", "citymarketid_2", "city1", "city2", "passengers", "fare"])


def national(fares):
    """Every row's fare x passengers, added up and divided by all the passengers."""
    f = pd.DataFrame({"q": fares.year.astype(int) * 4 + fares.quarter.astype(int) - 1,
                      "passengers": fares.passengers.astype(float), "money": fares.fare.astype(float) * fares.passengers.astype(float)})
    g = f.groupby("q").agg(fare_rows=("money", "size"), passengers_a_day=("passengers", "sum"), money=("money", "sum"))
    g["fare"] = g.money / g.passengers_a_day
    return g.drop(columns="money")


def by_quarter(path, series, first, last):
    """FRED's prices averaged over each quarter. A blank is left out, not guessed."""
    d = pd.read_csv(path, dtype=str, keep_default_na=False)
    if list(d) != ["observation_date", series]:
        raise ParseError(f"{path} has columns {list(d)}")
    d = d[~d[series].isin(["", "."])]
    when = pd.to_datetime(d.observation_date, format="%Y-%m-%d")
    q = when.dt.year * 4 + when.dt.quarter - 1
    g = d[series].astype(float).groupby(q).agg(["mean", "size"])
    return g[(g.index >= first) & (g.index <= last)]


def quarters(fares, fuel_path, index_path):
    fare = national(fares)
    fare = fare[(fare.index >= FIRST) & (fare.index <= LAST)]
    fuel = by_quarter(fuel_path, "WJFUELUSGULF", FIRST, LAST).set_axis(["fuel", "fuel_weeks"], axis=1)
    index = by_quarter(index_path, "CUUR0000SETG01", INDEX_FIRST, INDEX_LAST).set_axis(["price_index", "price_index_months"], axis=1)
    t = index.join(fare, how="outer").join(fuel, how="outer").sort_index()
    t.insert(0, "quarter", [name(q) for q in t.index])
    return t.reset_index(drop=True)


def trips(fares):
    known = fares[fares.year.isin([str(y) for y in TRIP_YEARS])]        # first, so a 2026 trip is never looked up
    rows = []
    for city, full in CITIES.items():
        some = known[((known.city1 == HOME) & (known.city2 == full)) | ((known.city2 == HOME) & (known.city1 == full))]
        rows += [dict(city=city, quarter=f"{year}Q{q}", fare=float(fare), source_row=row_id)
                 for row_id, year, q, fare in zip(some[":id"], some.year, some.quarter, some.fare)]
    return pd.DataFrame(rows).sort_values(["city", "quarter"], ignore_index=True)


def outlook(text_path):
    """Table 2 of the outlook: the line "Jet Fuel" under wholesale prices, under its own row of quarters."""
    t = pd.read_csv(text_path, dtype=str, keep_default_na=False)
    pages = set(t[t.text == "Table 2. Energy Prices"].page)
    lines = t[t.page.isin(pages)].text.tolist()
    found = [re.fullmatch(r"Jet Fuel \.+ ([\d. ]+)", x) for x in lines]
    prices = [m[1].split() for m in found if m]
    heads = "2025 2026 2027 Year", "Q1 Q2 Q3 Q4 " * 3 + "2025 2026 2027"
    if len(pages) != 1 or len(prices) != 1 or len(prices[0]) != 15 or not set(heads) <= set(lines):
        raise ParseError("the outlook's Table 2 isn't laid out as expected")
    first = quarter("2025Q1")
    return pd.DataFrame([dict(quarter=name(first + i), fuel=float(v), as_printed=v) for i, v in enumerate(prices[0][:12])])


def clean(tables):
    fares = read_fares(tables["fares"])
    return fares, {"quarters": quarters(fares, tables["WJFUELUSGULF"], tables["CUUR0000SETG01"]),
                   "outlook": outlook(tables["outlook_text"]), "trips": trips(fares)}


def write(t, out=CLEAN):
    out.mkdir(parents=True, exist_ok=True)
    for name_, table in t.items():
        table.to_csv(out / f"{name_}.csv", index=False)


def read(out=CLEAN):
    return {k: pd.read_csv(out / f"{k}.csv", dtype={"as_printed": str}) for k in ("quarters", "outlook", "trips")}
