"""The Texas checks: each one must pass on good data and catch the error it's there for."""
from decimal import Decimal

import pandas as pd
import pytest

from pipeline import checks as ck
from pipeline import parse_texas as pt
from texas_rows import bid, estimate, item, raw, simple

needs_data = pytest.mark.skipif(not pt.RAW.exists(), reason="the raw download is only on the owner's computer")


def results(rows, previous=None):
    return {c.name: c for c in ck.run_checks(rows, pt.clean(rows), previous)}


def failed(rows, previous=None):
    return {n for n, c in results(rows, previous).items() if c.status == "FAIL"}


def caught(rows):
    """Checks that failed, or that found something an approved rule repairs."""
    return {n for n, c in results(rows).items() if c.status in ("FAIL", "FIXED")}


GOOD = raw(simple(), simple(contract="6002-01-001", project_type="Maintenance",
                            project_classification="Routine Maintenance Project"))
# The estimate in simple() adds up to its sealed value: 10 x 5 + 5 x 10 = 100.


def test_good_data_has_no_failures():
    assert failed(GOOD) == set()


def test_extension_check_is_never_called_passed():
    c = results(GOOD)["Quantity x price = extension"]
    assert c.status == "CAN'T RUN" and c.detail == "can't be run, Texas publishes no extension column"


# ---- injected errors: each must be caught by the named check ----

def change(rows, i, **values):
    rows = [dict(r) for r in rows]
    rows[i] |= values
    return rows


def renamed_copy(rows, rank):
    return [r | {"vendor_name": "COPY CO", "bid_rank_sequence_number": rank} for r in rows[2:4]]


@pytest.mark.parametrize("rows,check", [
    (simple()[:3] + simple()[4:], "Every bidder has the same items"),
    (simple()[:3] + simple()[4:], "Lines add up to the bid total, each line rounded"),
    (simple()[2:], "Every bidder line has an estimate line"),
    (simple()[1:], "Every bidder line has an estimate line"),
    (simple(sealed_engineer_s_estimate="999.0"), "Sealed estimates agree, contract and projects"),
    (change(simple(), 3, bid_total_amount="999.0"), "Values that should agree across rows do"),
    (change(simple(), 3, bid_rank_sequence_number="3"), "Values that should agree across rows do"),
    (change(simple(), 3, low_bidder_flag="false"), "Values that should agree across rows do"),
    (change(simple(), 0, sealed_engineer_s_estimate="7.0"), "Values that should agree across rows do"),
    (change(simple(), 3, bid_item_unit_price_amount="10.05"), "Lines add up to the bid total, each line rounded"),
    (simple() + simple()[2:4], "No duplicate bidder rows in the raw file"),
    (simple() + renamed_copy(simple(), "1"), "Shared ranks have been reviewed"),
    (change(simple(), 2, bid_item_quantity="11.0", bid_item_unit_price_amount="0.0"), "Every bidder has the same items"),
    (change(simple(), 4, low_bidder_flag="true"), "One low bidder per letting, at rank 1"),
    (change(simple(), 0, bid_item_quantity="11.0"), "Estimate lines add up to the sealed estimate"),
    (change(simple(), 0, bid_item_quantity="11.0"), "Estimate quantities match the bidders'"),
    (change(simple(), 0, bid_code="999-7001"), "Estimate lines match a bidder line"),
    (change(simple(), 4, engineer_s_estimate_unit="6.0"), "Engineer's price is the same for every bidder"),
    (change(simple(), 0, bid_item_unit_price_amount="6.0"), "Engineer's price matches the estimate line"),
    (change(simple(), 2, measurement_unit="FURLONG"), "Schema"),
    (change(simple(), 2, bid_item_unit_price_amount="-1.0"), "Schema"),
    (change(simple(), 2, bid_rank_sequence_number="9"), "Schema"),
    (simple() + change(simple(), 2, bid_item_description="X")[2:3], "Schema"),
    (simple(prices=((7, 12), (5, 10))), "Ranks follow price"),
    (simple(contract="6001-01-001"), "project_type splits construction from maintenance"),
    (simple(project_type="Special"), "project_type splits construction from maintenance"),
], ids=lambda v: v if isinstance(v, str) else "")
def test_injected_errors_are_caught(rows, check):
    assert check in caught(raw(rows)) and check not in caught(GOOD)


def test_a_lost_or_doubled_row_breaks_the_reconciliation():
    t = pt.clean(GOOD)
    assert ck.reconcile(GOOD, t)[0].status == "PASS"
    lost = t | {"bid_items": t["bid_items"].iloc[1:]}
    twice = t | {"bid_items": pd.concat([t["bid_items"].iloc[1:], t["bid_items"].iloc[1:2]])}
    assert ck.reconcile(GOOD, lost)[0].status == "FAIL"
    assert ck.reconcile(GOOD, twice)[0].status == "FAIL"        # the count agrees, the rows don't


# ---- size alarms ----

def baseline(rows=100, codes=("1",), units=("EA",)):
    return dict(source="earlier", rows=rows, codes=list(codes), units=list(units))


@pytest.mark.parametrize("now,status", [(100, "PASS"), (80, "PASS"), (120, "PASS"), (79, "FAIL"), (121, "FAIL")])
def test_feed_size_alarm(now, status):
    assert ck.feed_size(now, baseline()).status == status


def test_the_first_pull_has_nothing_to_compare_with():
    assert ck.feed_size(100, None).status == "NOT YET"
    assert ck.new_codes({"1"}, None).status == "NOT YET"


def test_each_pull_is_compared_with_the_one_before_it():
    saved = []
    for source, rows in (("a", 80), ("b", 96), ("c", 112)):
        previous = ck.previous_pull(saved, source)
        assert ck.feed_size(rows, previous).status == ("NOT YET" if source == "a" else "PASS")
        saved = ck.save_pull(saved, dict(source=source, rows=rows, codes=[], units=[]))
    assert ck.previous_pull(saved, "c")["source"] == "b"            # a pull is never its own baseline


def test_only_known_open_questions_leave_a_load_provisional():
    known, new = sorted(ck.OPEN_QUESTIONS)[0], "Every raw row is in exactly one table"
    assert ck.load_status([ck.Check(known, "PASS", "")]) == "passed"
    assert ck.load_status([ck.Check(known, "FAIL", "")]) == "provisional"
    assert ck.load_status([ck.Check(known, "FAIL", ""), ck.Check(new, "FAIL", "")]) == "stopped"


def test_a_new_code_is_caught():
    assert ck.new_codes({"1"}, baseline()).status == "PASS"
    assert ck.new_codes({"1", "2"}, baseline()).status == "FAIL"


def month_table(rows, lettings):
    return pd.DataFrame({"month": ["2025-05"], "rows": [rows], "lettings": [lettings], "complete": [True]})


@pytest.mark.parametrize("rows,lettings,status", [
    (ck.MONTH_ROWS[0], 200, "PASS"), (ck.MONTH_ROWS[0] - 1, 200, "FAIL"), (ck.MONTH_ROWS[1] + 1, 200, "FAIL"),
    (40_000, ck.MONTH_LETTINGS[1], "PASS"), (40_000, ck.MONTH_LETTINGS[1] + 1, "FAIL"),
    (40_000, ck.MONTH_LETTINGS[0] - 1, "FAIL")])
def test_month_bands(rows, lettings, status):
    assert ck.month_bands(month_table(rows, lettings)).status == status


def test_partial_months_are_shown_but_not_judged():
    assert ck.month_bands(month_table(1, 1).assign(complete=False)).status == "NOT YET"


def test_a_month_that_vanishes_is_caught():
    months = ck.month_table(raw(simple(day="2026-01-07"), simple(day="2026-03-07")))
    assert months.rows.tolist() == [8, 0, 8] and months.complete.tolist() == [True, True, False]
    assert "2026-02" in ck.month_bands(months).detail


# ---- benchmark ----

def test_benchmark_counts_with_and_without_no_bidder_lettings():
    one = simple(prices=((5, 10),))
    t = pt.clean(raw(one, simple(contract="0002-01-001"),
                     simple(contract="6003-01-001", prices=(), project_type="Maintenance"),
                     simple(contract="6004-01-001", prices=((5, 10),), project_type="Maintenance"),
                     simple(contract="0005-01-001", day="2026-07-01", prices=((5, 10),))))    # outside the period
    b = ck.benchmark(t["lettings"]).set_index(["work", "no_bidder_lettings"])
    assert tuple(b.loc[("All", "left out"), ["single", "lettings"]]) == (2, 3)
    assert tuple(b.loc[("All", "counted"), ["single", "lettings"]]) == (2, 4)
    assert tuple(b.loc[("Construction", "left out"), ["single", "lettings"]]) == (1, 2)
    assert tuple(b.loc[("Maintenance", "counted"), ["single", "lettings"]]) == (1, 2)


@pytest.mark.parametrize("rate,words", [("8.6", "consistent with"), ("9.9", "consistent with"), ("10.0", "not consistent with")])
def test_benchmark_wording_comes_from_the_numbers(rate, words):
    table = pd.DataFrame([dict(work="All", no_bidder_lettings="left out", single=1, lettings=10, rate=float(rate),
                               first="2024-09-06", last="2026-06-30")])
    text = ck.benchmark_sentence(table)
    assert f"{rate}%" in text and "8.9%" in text and "confirmed" not in text
    assert ("not consistent with" in text) is (words == "not consistent with")


# ---- the real download ----

@pytest.fixture(scope="module")
def real_raw():
    return pt.read_raw()


@needs_data
def test_month_bands_come_from_the_backfills_complete_months(real_raw):
    months = ck.month_table(real_raw)
    full = months[months.complete]
    assert (full.month.min(), full.month.max(), len(full)) == ("2025-01", "2026-11", 23)
    assert ck.MONTH_ROWS == (-(-full.rows.min() * 8 // 10), full.rows.max() * 12 // 10)
    assert ck.MONTH_LETTINGS == (-(-full.lettings.min() * 8 // 10), full.lettings.max() * 12 // 10)


@needs_data
@pytest.mark.parametrize("contract", ["6501-52-001", "0527-03-025"])
def test_injected_errors_are_caught_on_real_lettings(real_raw, contract):
    rows = real_raw[real_raw.controlling_project_id_ccsj == contract].reset_index(drop=True)
    bids = rows.index[rows.bid_rank_sequence_number == "2"]
    target = max(bids, key=lambda i: float(rows.bid_item_unit_price_amount[i]) * float(rows.bid_item_quantity[i]))
    deleted = rows.drop(index=target)
    assert "Every bidder has the same items" in failed(deleted)
    letting = lambda t: pd.concat([t["bids"], t["quarantined_bids"]]).set_index("rank")
    assert not letting(pt.clean(rows)).flag_misses_total[2] and letting(pt.clean(deleted)).flag_misses_total[2]
    changed = rows.copy()
    changed.loc[target, "bid_item_unit_price_amount"] = "0.01"
    assert not pt.clean(changed)["quarantine"].empty
    copied = pd.concat([rows, rows.loc[bids].assign(raw_line=range(10**6, 10**6 + len(bids)))], ignore_index=True)
    assert "No duplicate bidder rows in the raw file" in caught(copied)
    assert len(pt.clean(copied)["bids"]) == len(pt.clean(rows)["bids"])


def fractions(total):
    """One bid of three half-cent lines: 0.015 unrounded, 0.03 with each line rounded."""
    lines = [item(n, "0.5", "0.01") for n in (1, 2, 3)]
    return raw(estimate(lines), bid("A", 1, lines, total))


def test_the_bid_total_check_rounds_each_line_and_still_reports_the_unrounded_rate():
    name = "Lines add up to the bid total, each line rounded"
    good, bad = results(fractions("0.03"))[name], results(fractions("0.0"))[name]
    assert (good.status, bad.status) == ("PASS", "FAIL")
    assert "without rounding" in good.detail and "0 of 1" in good.detail
    assert pt.TOTAL_TOLERANCE == Decimal("0.01")      # rounding is a definition, not a wider tolerance
