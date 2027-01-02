"""Write site/chart-data/trips/forecast-2027.json, the locked forecast of 2027 airfares.

Run from the repository root:  python -m pipeline.airfare_data      (after python -m pipeline.checks_airfares)

The file is written once. If it's already there and this would change a single byte, the script stops: a published
forecast never changes. Fares are whole dollars each way, and misses are fractions to one decimal of a percent. That
rounding is part of what's locked.
"""
import json
import math
import sys
from pathlib import Path

from pipeline import airfare_forecast as af
from pipeline import parse_airfares as pr
from pipeline import preserve_airfares as keep
from pipeline.checks_airfares import MADE_ON, released

OUT = Path(__file__).resolve().parent.parent / "site" / "chart-data" / "trips" / "forecast-2027.json"
CHECKS = Path("data/checks/airfares/checks.json")
MONTHS = ["January to March", "April to June", "July to September", "October to December"]
WHAT_IFS = {        # 2027 fuel by quarter, dollars a gallon; approved Jan 1, 2027
    "stays_at_3_85": ("Fuel stays at its summer 2026 price all year", [3.85, 3.85, 3.85, 3.85]),
    "back_to_2025_prices_by_summer": ("Fuel falls back to its average 2025 price by summer", [3.00, 2.40, 2.18, 2.18])}
METHOD = [
    "Changes are measured against the same quarter a year before, in logs.",
    "January 2020 to June 2023 is left out: the fits don't try to explain any quarter in it.",
    "Summer and fall 2026 come from the airfare part of the consumer price index, which is published months sooner than fares.",
    "The four quarters of 2027 come from the price of jet fuel, using the energy outlook's own yearly changes.",
    "The range is how far off 8 in 10 practice runs stayed. One run starts from each quarter since 2011, skipping the pandemic.",
    "A trip's fare is its usual share of the national fare in that season, averaged over 2024 and 2025."]
LIMITS = [
    "The practice runs used the real price of fuel. Each one is also scored without it, with fuel left where it was.",
    "Fuel rose faster in 2026 than in any earlier season the practice runs cover, so the real range is probably wider.",
    "No single trip's 2026 fare was looked at."]


def dollars(value):
    return math.floor(value + .5)


def rate(value):
    return round(value, 3)


def between(value, miss):
    low, high = af.ends(value, miss)
    return {"from": dollars(low), "to": dollars(high)}


def season(q):
    return {"year": q // 4, "months": MONTHS[q % 4]}


def column(table, field):
    return {af.quarter(q): float(v) for q, v in zip(table.quarter, table[field]) if v == v}


def sources(pull=keep.PULL):
    listed, days = keep.manifest(pull), released(pull)

    def source(what, publisher, day, names):
        return {"what": what, "publisher": publisher, "released": days[day].isoformat(),
                "files": [{"url": listed[n]["url"], "sha256": listed[n]["sha256"]} for n in names]}
    return {
        "fares": source("Average fares between pairs of cities, 1996 on (Consumer Airfare Report, table 6)", "U.S. Department of Transportation",
                        "fares", sorted(n for n in listed if n.startswith("fares_page_"))),
        "jet_fuel": source("Jet fuel, U.S. Gulf Coast, weekly (WJFUELUSGULF)", "U.S. Energy Information Administration, from FRED",
                           "WJFUELUSGULF", ["WJFUELUSGULF.csv"]),
        "airfare_price_index": source("Consumer price index for airline fares, monthly (CUUR0000SETG01)", "U.S. Bureau of Labor Statistics, from FRED",
                                      "CUUR0000SETG01", ["CUUR0000SETG01.csv"]),
        "jet_fuel_outlook": source("Short-Term Energy Outlook, December 2026, table 2: wholesale jet fuel by quarter",
                                   "U.S. Energy Information Administration", "outlook", [keep.PDF])}


def build(t, where):
    q = t["quarters"]
    fares, fuel, index, outlook = column(q, "fare"), column(q, "fuel"), column(q, "price_index"), column(t["outlook"], "fuel")
    last = max(fares)
    known, blind = (af.practice(fares, index, fuel, outlook, x) for x in (True, False))
    miss = {ahead: af.within(m) for ahead, m in known.items()}

    def run(path=None):
        prices = outlook if path is None else {k: v for k, v in outlook.items() if k < af.quarter("2027Q1")} | {
            af.quarter("2027Q1") + i: v for i, v in enumerate(path)}
        return af.forecast(fares, index, af.fuel_changes(fuel, prices, last), last)

    base = run()
    near, year = [k for k in base if k // 4 == 2026], [k for k in base if k // 4 == 2027]
    nashville = {}
    for city in pr.CITIES:
        trip = column(t["trips"][t["trips"].city == city], "fare")
        nashville[city] = {}
        for k in year:
            value, off = af.trip(trip, fares, base[k], miss[k - last], k)
            nashville[city][af.name(k)] = {"fare": dollars(value), "range": between(value, off)}
    return {
        "what": "A forecast of the average US airfare in 2027. Dollars each way, with taxes, without bag or seat fees.",
        "made_on": MADE_ON.isoformat(),
        "last_real_fares": {"quarter": af.name(last), **season(last), "fare": dollars(fares[last])},
        "national": {af.name(k): {**season(k), "fare": dollars(base[k]), "range": between(base[k], miss[k - last])} for k in year},
        "fuel_used": {"what": "Jet fuel, dollars a gallon, from the energy outlook", "prices": {af.name(k): outlook[k] for k in near + year}},
        "fuel_what_ifs": {key: {"what": words, "prices": dict(zip(map(af.name, year), path)),
                                "fares": {af.name(k): dollars(v) for k, v in run(path).items() if k in year}}
                          for key, (words, path) in WHAT_IFS.items()},
        "estimated_2026": {af.name(k): {**season(k), "fare": dollars(base[k])} for k in near},
        "from_nashville": nashville,
        "practice": {af.name(k): {
            "quarters_ahead": k - last, "tries": len(known[k - last]), "eight_in_ten_within": rate(miss[k - last]),
            "typical_miss": rate(sum(known[k - last]) / len(known[k - last])),
            "typical_miss_without_knowing_fuel": rate(sum(blind[k - last]) / len(blind[k - last]))} for k in year},
        "trip_error": {"eight_in_ten_within": af.TRIP_ERROR,
                       "where_from": "Guessing 2025 from 2022 and 2023 on trips with 100 or more passengers a day. Worked out in December 2026, "
                                     "before this file's own pipeline was built, and used here as given."},
        "method": METHOD, "limits": LIMITS, "sources": where}


def as_text(data):
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def write_locked(text, out=OUT):
    if out.exists():
        if out.read_text(encoding="utf-8") != text:
            raise ValueError(f"{out.name} is locked and this would change it; nothing written")
        return "already there, and identical"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    return "written"


def main():
    load = json.loads(CHECKS.read_text())["load"]
    if load == "stopped":
        sys.exit("the airfare checks didn't pass")
    try:
        print(f"{OUT.name}: {write_locked(as_text(build(pr.read(), sources())))} (load {load})")
    except ValueError as e:
        sys.exit(f"FAILED: {e}")


if __name__ == "__main__":
    main()
