"""Replacing whole lettings when a new pull arrives, with the owner's safeguards."""
import pytest

from pipeline.texas_update import apply_pull
from texas_rows import bid, estimate, item, raw, simple

A, B = "0001-01-001_2026-01-07", "0002-01-001_2026-01-07"
SIX = tuple((5 + n, 10 + n) for n in range(6))


def second(**more):
    return simple(contract="0002-01-001", **more)


def test_a_letting_missing_from_a_pull_stays():
    result = apply_pull(raw(simple(), second()), raw(simple()))
    assert set(result.rows.letting_id) == {A, B}
    assert result.missing == [B] and result.unchanged == [A] and result.history.empty


def test_a_new_letting_is_added():
    result = apply_pull(raw(simple()), raw(second()))
    assert result.added == [B] and set(result.rows.letting_id) == {A, B}


def test_a_correction_replaces_the_letting_and_keeps_the_old_version():
    changed = simple(prices=((5, 10), (6, 11), (7, 13)))
    result = apply_pull(raw(simple(), second()), raw(changed))
    assert result.replaced == [A] and len(result.rows) == 16
    assert set(result.history.letting_id) == {A} and len(result.history) == 8
    assert result.history.replaced_by_hash.nunique() == 1
    changes = result.differences.set_index("column")
    assert (changes.old["bid_item_unit_price_amount"], changes.new["bid_item_unit_price_amount"]) == ("12.0", "13.0")
    assert changes.vendor["bid_item_unit_price_amount"] == "BIDDER 3"


def test_the_same_rows_in_another_order_with_new_socrata_ids_are_unchanged():
    again = raw(list(reversed(simple())))
    result = apply_pull(raw(simple()), again)
    assert result.unchanged == [A] and result.differences.empty


def test_fewer_bidders_is_held_for_review():
    old = raw(simple(prices=SIX))
    fewer = simple(prices=SIX[:5]) + estimate([item(3, "1.0", "1.0"), item(4, "1.0", "1.0")])  # same row count
    result = apply_pull(old, raw(fewer))
    assert result.held[A] == "fewer bidders: 5, was 6"
    assert len(result.rows) == len(old) and result.replaced == []


@pytest.mark.parametrize("drop,held", [(1, False), (2, True)])      # 10 rows: 9 is exactly 10% fewer
def test_more_than_ten_percent_fewer_rows_is_held(drop, held):
    lines = [item(n, "1.0", "1.0") for n in range(1, 10)]
    old = estimate(lines) + bid("A", 1, lines[:1], "1.0")
    result = apply_pull(raw(old), raw(old[:9 - drop] + old[9:]))     # estimate lines no bidder has
    assert (A in result.held) is held
    assert (A in result.replaced) is not held


def test_a_new_version_that_fails_its_own_checks_is_held():
    broken = simple()
    broken[2]["bid_item_unit_price_amount"] = "6.0"                 # total no longer adds up
    result = apply_pull(raw(simple()), raw(broken))
    assert "differ from their lines" in result.held[A]


@pytest.mark.parametrize("line,values,why", [
    (4, dict(low_bidder_flag="true"), "One low bidder"),
    (2, dict(measurement_unit="FURLONG"), "Schema"),
    (0, dict(sealed_engineer_s_estimate="0.0"), "Values that should agree"),
    (0, dict(bid_item_quantity="11.0"), "Estimate lines add up")])
def test_a_new_version_that_newly_fails_any_check_is_held(line, values, why):
    broken = simple()
    broken[line] |= values
    result = apply_pull(raw(simple()), raw(broken))
    assert result.replaced == [] and why in result.held[A]


def test_a_failure_the_old_version_already_had_does_not_block_a_correction():
    old = simple()
    for r in old:
        r["sealed_engineer_s_estimate"] = r["sealed_engineer_s_estimate_1"] = "150.0"   # already doesn't add up
    new = [r | {"county": "Travis"} for r in old]
    assert apply_pull(raw(old), raw(new)).replaced == [A]


def test_losing_the_whole_estimate_is_held_even_if_the_row_count_hides_it():
    old = simple(prices=SIX + SIX)
    assert "estimate" in apply_pull(raw(old), raw(old[2:])).held[A]
    padded = simple()[2:] + simple()[2:4]                       # two bidder copies replace two estimate rows
    assert "estimate" in apply_pull(raw(simple()), raw(padded)).held[A]


def test_removing_copies_is_not_a_loss():
    good = simple()
    assert apply_pull(raw(good + good[2:4]), raw(good)).replaced == [A]


def test_an_old_letting_with_a_correction_is_caught_by_a_full_pull():
    old = simple(day="2025-01-07")
    corrected = [dict(r) for r in old]
    corrected[0]["county"] = "Travis"
    assert apply_pull(raw(old), raw(corrected)).replaced == ["0001-01-001_2025-01-07"]


def test_a_respelled_bidder_is_named_in_the_differences():
    renamed = [r | ({"vendor_name": "BIDDER ONE"} if r["vendor_name"] == "BIDDER 1" else {}) for r in simple()]
    result = apply_pull(raw(simple()), raw(renamed))
    assert result.replaced == [A]
    assert set(result.differences.change) == {"row added", "row removed"}
    assert set(result.differences.vendor) == {"BIDDER 1", "BIDDER ONE"}


def test_a_changed_let_date_on_the_same_bids_is_flagged():
    result = apply_pull(raw(simple(day="2026-01-07")), raw(simple(day="2026-01-08")))
    assert result.possible_date_corrections == ["0001-01-001"]
