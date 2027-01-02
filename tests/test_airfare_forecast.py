"""The 2027 airfare forecast: locked, rebuilt from the saved downloads, and never built on a single trip's 2026 fare."""
import hashlib
import json
import math
import re
from datetime import date

import pandas as pd
import pytest

from pipeline import airfare_data as ad
from pipeline import airfare_forecast as af
from pipeline import checks_airfares as ca
from pipeline import parse_airfares as pr
from pipeline import preserve_airfares as keep

LOCKED = "3cdd97f18b33978645f4c8dbf2279728647fa454927c904966fd0bd18f6457e1"
FILE = json.loads(ad.OUT.read_text(encoding="utf-8"))
Q = af.quarter


# ---- the lock ----

def test_the_published_forecast_never_changes():
    """Rule 12. If this fails, put the file back; never change the hash."""
    assert hashlib.sha256(ad.OUT.read_bytes()).hexdigest() == LOCKED


def test_the_script_refuses_to_change_a_locked_file(tmp_path):
    out = tmp_path / "trips" / "forecast.json"
    assert ad.write_locked("a\n", out) == "written"
    assert ad.write_locked("a\n", out) == "already there, and identical"
    with pytest.raises(ValueError, match="locked"):
        ad.write_locked("b\n", out)
    assert out.read_text() == "a\n"


# ---- the method ----

def made_up(first="1995Q1", last="2026Q4"):
    """Three made-up series that wander, each its own way. Not real prices."""
    def series(level, size, pace):
        return {q: level * math.exp(size * math.sin(pace * i) + .005 * i) for i, q in enumerate(range(Q(first), Q(last) + 1))}
    return series(180, .06, .9), series(250, .05, .61), series(2, .3, .37)


def test_a_quarter_reads_both_ways():
    assert [af.name(Q(x)) for x in ("1996Q1", "2026Q4")] == ["1996Q1", "2026Q4"] and Q("2027Q1") - Q("2026Q4") == 1


def test_it_finds_a_rule_that_is_really_there():
    _, _, fuel = made_up()
    f = af.growth(fuel)
    fares = {q: 180.0 for q in range(Q("1995Q1"), Q("1996Q1"))}
    y = {q: .01 for q in range(Q("1996Q1"), Q("1997Q1"))}
    for q in range(Q("1996Q1"), Q("2026Q4") + 1):
        y[q] = y.get(q, .01) if q < Q("1997Q1") else .002 + .5 * y[q - 1] + .2 * f[q] - .1 * f[q - 1]
        fares[q] = fares[q - 4] * math.exp(y[q])
    a, b, d, e = af.fit(af.growth(fares), f, af.FIRST_FUEL_FIT, Q("2026Q2"))
    assert [round(float(v), 6) for v in (a, b, d, e)] == [.002, .5, .2, -.1]


def test_nothing_after_the_last_known_fare_is_used():
    fares, index, fuel = made_up()
    last = Q("2018Q2")
    later = {q: v * (3 if q > last else 1) for q, v in fares.items()}
    change = af.growth(fuel)
    assert af.forecast(fares, index, change, last) == af.forecast(later, index, change, last)
    assert list(af.forecast(fares, index, change, last)) == list(range(last + 1, last + 7))


def test_the_pandemic_is_never_explained():
    fares, _, fuel = made_up()
    y, x = af.growth(fares), af.growth(fuel)
    odd = {q: v + (5 if Q("2020Q1") <= q < Q("2023Q2") else 0) for q, v in y.items()}       # 2023Q2 is still a lag for 2023Q3
    assert list(af.fit(y, x, Q("1998Q2"), Q("2026Q2"))) == list(af.fit(odd, x, Q("1998Q2"), Q("2026Q2")))


def test_practice_skips_the_pandemic_and_never_peeks_when_fuel_is_unknown():
    fares, index, fuel = made_up(last="2027Q4")
    fares = {q: v for q, v in fares.items() if q <= Q("2026Q2")}
    outlook = {q: v for q, v in fuel.items() if q >= Q("2025Q1")}
    known, blind = (af.practice(fares, index, fuel, outlook, x) for x in (True, False))
    assert [len(known[a]) for a in range(1, 7)] == [len(blind[a]) for a in range(1, 7)] == [38, 37, 36, 35, 34, 33]
    assert known[1] == blind[1] and known[6] != blind[6]


def test_a_trip_is_its_usual_share_with_both_errors():
    fares = {Q(f"{y}Q{k}"): 200.0 for y in (2024, 2025) for k in range(1, 5)}
    trip = {q: 100.0 if q < Q("2025Q1") else 140.0 for q in fares}
    value, miss = af.trip(trip, fares, 300.0, .05, Q("2027Q3"))
    assert value == pytest.approx(180) and miss == pytest.approx(math.sqrt(.172 ** 2 + .05 ** 2))


# ---- the Spirit test stays locked ----

def rows(*some):
    return pd.DataFrame(some, columns=[":id", "year", "quarter", "city1", "city2", "passengers", "fare"])


def test_a_single_trip_from_2026_is_never_picked_out():
    both = [(f"{y}-{k}-{c}", str(y), str(k), full, pr.HOME, "10", "100") for y in (2023, 2024, 2025, 2026) for k in range(1, 5)
            for c, full in pr.CITIES.items()]
    some = rows(*[r if r[1] != "2026" else (*r[:6], "a 2026 trip was read") for r in both])
    assert {q[:4] for q in pr.trips(some).quarter} == {"2024", "2025"} and af.TRIP_YEARS == (2024, 2025)


def test_the_national_average_weights_by_passengers():
    got = pr.national(rows(("a", "2026", "1", "x", "y", "30", "100"), ("b", "2026", "1", "x", "z", "10", "300")))
    assert got.fare.tolist() == [150] and got.fare_rows.tolist() == [2]


# ---- the file ----

def test_every_range_holds_its_fare_and_the_fuel_choices_are_in_order():
    for block in [FILE["national"], *FILE["from_nashville"].values()]:
        assert list(block) == ["2027Q1", "2027Q2", "2027Q3", "2027Q4"]
        assert all(x["range"]["from"] < x["fare"] < x["range"]["to"] for x in block.values())
    more, less = (FILE["fuel_what_ifs"][k]["fares"] for k in ("stays_at_3_85", "back_to_2025_prices_by_summer"))
    assert all(less[q] < x["fare"] < more[q] for q, x in FILE["national"].items())


def test_every_source_was_out_before_the_forecast_was_made():
    assert FILE["made_on"] == "2027-01-01" and FILE["last_real_fares"]["quarter"] == "2026Q2"
    for s in FILE["sources"].values():
        assert date.fromisoformat(s["released"]) < date.fromisoformat(FILE["made_on"])
        assert all(re.fullmatch("[0-9a-f]{64}", f["sha256"]) for f in s["files"])
    assert FILE["sources"]["jet_fuel_outlook"]["released"] == "2026-12-08"


# ---- the saved downloads ----

real = pytest.mark.skipif(not keep.PULL.exists(), reason="the downloads are only on the owner's Mac")


@pytest.fixture(scope="module")
def loaded():
    tables = keep.preserve()                    # also proves the untouched tables still equal the downloads
    fares, t = pr.clean(tables)
    return tables, fares, t


@real
def test_the_file_follows_from_the_saved_downloads(loaded):
    assert ad.as_text(ad.build(loaded[2], ad.sources())) == ad.OUT.read_text(encoding="utf-8")


@real
def test_the_checks_pass_except_the_two_known_repeats(loaded):
    results = {c.name: c for c in ca.run(*loaded)}
    assert len(results) == 9 and {n for n, c in results.items() if c.status != "PASS"} == ca.REPORTED
    assert ca.repeats(loaded[1])[["year", "quarter"]].values.tolist() == [["2019", "1"]] * 2


@real
def test_real_errors_are_caught(loaded):
    """Change one thing at a time; the check that should notice must fail."""
    tables, fares, t = loaded

    def changed(table, column, row, value):
        return t | {table: t[table].assign(**{column: [value if i == row else v for i, v in enumerate(t[table][column])]})}
    assert ca.national_again(changed("quarters", "fare", 40, 200.0), keep.PULL).status == "FAIL"
    assert ca.no_gaps(changed("quarters", "fuel", 40, float("nan"))).status == "FAIL"
    assert ca.no_gaps(changed("quarters", "price_index_months", 40, 2)).status == "FAIL"
    assert ca.outlook_again(changed("outlook", "fuel", 6, 3.87), tables["outlook_cells"]).status == "FAIL"
    assert ca.trips_in_place(changed("trips", "fare", 3, 1.0), fares).status == "FAIL"
    assert ca.trips_in_place(changed("trips", "quarter", 3, "2026Q1"), fares).status == "FAIL"
    assert ca.every_row(fares.iloc[1:], keep.PULL).status == "FAIL"
    assert ca.schema(fares.iloc[:50].assign(fare="0")).status == "FAIL"
    assert ca.in_time({"fares": date(2027, 1, 8), "outlook": date(2026, 12, 8)}).status == "FAIL"
    assert ca.in_time({"outlook": date(2027, 1, 12)}).status == "FAIL"


@real
def test_fuel_rose_faster_in_2026_than_in_any_earlier_practice_season(loaded):
    """The sentence in the file's limits."""
    fuel, outlook = ad.column(loaded[2]["quarters"], "fuel"), ad.column(loaded[2]["outlook"], "fuel")
    change = af.fuel_changes(fuel, outlook, Q("2026Q2"))
    earlier = [v for q, v in change.items() if Q("2011Q1") < q < Q("2026Q1") and q not in af.PANDEMIC]
    assert min(change[Q("2026Q2")], change[Q("2026Q3")], change[Q("2026Q4")]) > max(earlier)
    assert any("rose faster in 2026" in x for x in FILE["limits"])


@real
def test_every_column_is_labeled_and_every_rule_is_used(loaded, tmp_path):
    tables, fares, t = loaded
    ca.write_log(t, tables, fares, "test", "provisional", tmp_path)
    assert (pd.read_csv(tmp_path / "rules.csv").rows_affected > 0).all()
    guide = pd.read_csv(tmp_path / "column_guide.csv")
    assert len(guide) == sum(len(v.columns) for v in t.values())
