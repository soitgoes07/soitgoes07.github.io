"""The Texas parser and its cleaning rules, on small made-up lettings."""
import csv
import hashlib
import json
from decimal import Decimal

import pytest

from pipeline import parse_texas as pt
from texas_rows import bid, estimate, item, raw, row, simple


def write_page(tmp_path, rows, header=None, name="page_001.csv"):
    folder = tmp_path / "texas" / "pull"
    folder.mkdir(parents=True, exist_ok=True)
    header = header or pt.SYSTEM_COLUMNS + pt.SOURCE_COLUMNS
    with open(folder / name, "w", newline="") as f:
        w = csv.DictWriter(f, header, extrasaction="ignore", restval="", quoting=csv.QUOTE_ALL)
        w.writeheader()
        w.writerows(rows)
    digest = hashlib.sha256((folder / name).read_bytes()).hexdigest()
    (tmp_path / "manifest.jsonl").write_text(json.dumps(
        {"file": f"texas/pull/{name}", "sha256": digest, "rows": len(rows)}) + "\n")
    return folder


# ---- reading ----

def test_every_row_points_at_its_raw_line(tmp_path):
    folder = write_page(tmp_path, simple())
    got = pt.read_raw(folder)
    lines = (folder / "page_001.csv").read_text().splitlines()
    assert len(got) == 8
    for r in got.itertuples():
        assert f'"{r.vendor_name}"' in lines[r.raw_line - 1]
        assert r.raw_file == "texas/pull/page_001.csv"


def test_a_changed_raw_file_stops_the_load(tmp_path):
    folder = write_page(tmp_path, simple())
    with open(folder / "page_001.csv", "a") as f:
        f.write("\n")
    with pytest.raises(pt.ParseError, match="SHA-256"):
        pt.read_raw(folder)


@pytest.mark.parametrize("header", [
    pt.SYSTEM_COLUMNS + pt.SOURCE_COLUMNS[:-1],
    pt.SYSTEM_COLUMNS + pt.SOURCE_COLUMNS + ["award_amount"]], ids=["missing", "new"])
def test_a_missing_or_new_column_stops_the_load(tmp_path, header):
    with pytest.raises(pt.ParseError, match="columns"):
        pt.read_raw(write_page(tmp_path, simple(), header))


def test_a_line_break_inside_a_value_stops_the_load(tmp_path):
    rows = simple()
    rows[0]["project_name"] = "two\nlines"
    with pytest.raises(pt.ParseError, match="line"):
        pt.read_raw(write_page(tmp_path, rows))


@pytest.mark.parametrize("bad", ["1e5", "N/A", "1,000.0", "$5"])
def test_an_odd_number_stops_the_load(tmp_path, bad):
    rows = simple()
    rows[3]["bid_item_unit_price_amount"] = bad
    with pytest.raises(pt.ParseError, match="bid_item_unit_price_amount"):
        pt.read_raw(write_page(tmp_path, rows))


# ---- splitting and duplicates ----

def test_rows_split_by_kind():
    t = pt.clean(raw(simple(), estimate([dict(force_account_amount="500.0", measurement_unit="",
                                              force_account_description="SAFETY")])))
    assert (len(t["bid_items"]), len(t["estimate_items"]), len(t["force_account"])) == (6, 2, 1)


def test_only_exact_duplicate_bidder_rows_are_removed():
    rows = simple()
    copy = rows[2] | {":id": "another-id"}                                   # same but for Socrata's ID
    near = rows[3] | {":id": "x", "bid_item_unit_price_amount": "10.01"}     # one cent apart
    t = pt.clean(raw(rows, [copy, near]))
    assert len(t["bid_items"]) + len(t["quarantine"]) == 9      # the near-copy breaks the bid's total
    assert t["removed_rows"].removed_because.tolist() == ["exact duplicate bidder row"]
    assert t["removed_rows"].raw_line.tolist() == [10]


def test_flags_that_dont_apply_to_a_removed_row_are_false():
    rows = simple()
    t = pt.clean(raw(rows, rows[2:3], rows[:1]))
    assert len(t["removed_rows"]) == 2
    assert not t["removed_rows"].flag_unselected_alternate.any()
    assert t["removed_rows"].flag_quantity_differs.dtype == bool


def test_duplicate_force_account_rows_are_flagged_and_kept():
    fa = dict(force_account_amount="500.0", measurement_unit="", force_account_description="SAFETY")
    t = pt.clean(raw(simple(), estimate([fa, fa])))
    assert t["force_account"].flag_exact_duplicate.tolist() == [False, True]


def test_let_dates_ignore_the_time_of_day():
    a, b = simple(day="2026-01-07"), simple(day="2026-01-07")
    for r in b:
        r["project_actual_let_date"] = "2026-01-07T00:00:00.000"
        r["controlling_project_id_ccsj"] = "0002-01-001"
    assert set(pt.clean(raw(a, b))["lettings"].let_date) == {"2026-01-07"}


# ---- doubled estimate lines ----

def with_estimate(*lines):
    return pt.clean(raw(estimate(lines),
                        bid("A", 1, [item(1, "10.0", "5.0")], "50.0")))


def test_doubled_estimate_lines_are_removed_when_the_bidders_quantity_shows_it():
    t = with_estimate(item(1, "10.0", "5.0"), item(1, "10.0", "5.0"))
    assert len(t["estimate_items"]) == 1
    assert t["removed_rows"].removed_because.tolist() == ["doubled estimate line"]


def test_one_extra_identical_copy_goes_when_that_gives_the_bidders_quantity():
    # Two projects share the item; one project's line was copied once too often (as in 3136-01-207).
    lines = [item(1, "6.0", "5.0"), item(1, "4.0", "5.0", project_id="P2"), item(1, "6.0", "5.0")]
    t = with_estimate(*lines)
    assert t["estimate_items"].bid_item_quantity.tolist() == ["6.0", "4.0"]
    assert len(t["removed_rows"]) == 1


def test_an_alternate_is_unselected_only_if_nobody_chose_it_whatever_the_row_order():
    lines = [item(1, "1.0", "5.0", alternative_bid_code="1A"), item(2, "1.0", "5.0", alternative_bid_code="1B"),
             item(3, "1.0", "5.0", alternative_bid_code="1C")]
    no = lambda i: i | {"bid_item_quantity": "0.0", "bid_item_unit_price_amount": "0.0"}
    groups = [estimate(lines), bid("A", 1, [lines[0], no(lines[1]), no(lines[2])], "5.0"),
              bid("B", 2, [no(lines[0]), lines[1], no(lines[2])], "5.0")]
    for order in (groups, groups[::-1]):
        t = pt.clean(raw(*order))
        flags = t["estimate_items"].set_index("item_sequence").flag_unselected_alternate
        assert flags.to_dict() == {1: False, 2: False, 3: True}
        assert t["lettings"].flag_alternates_split.tolist() == [True]


def test_real_repeats_stay():
    t = with_estimate(item(1, "5.0", "5.0"), item(1, "5.0", "5.0"))
    assert len(t["estimate_items"]) == 2 and t["removed_rows"].empty
    assert t["estimate_items"].flag_exact_duplicate.tolist() == [False, True]


def test_real_repeats_that_were_also_doubled_lose_only_the_copies():
    assert len(with_estimate(*[item(1, "5.0", "5.0")] * 4)["estimate_items"]) == 2


def test_a_doubled_quantity_on_two_different_projects_stays_and_is_flagged():
    t = with_estimate(item(1, "10.0", "5.0"), item(1, "10.0", "5.0", project_id="P2"))
    assert len(t["estimate_items"]) == 2
    assert t["estimate_items"].flag_quantity_differs.all()


def test_duplicates_without_a_bidder_line_stay():
    t = pt.clean(raw(estimate([item(1, "10.0", "5.0")] * 2)))
    assert len(t["estimate_items"]) == 2


# ---- matching estimate lines to bidder lines ----

@pytest.mark.parametrize("line,status", [
    (item(1, "10.0", "5.0"), "matched"),
    (item(1, "10.0", "5.0", code="999-7001"), "code or unit differs"),
    (item(1, "10.0", "5.0", unit="LF"), "code or unit differs"),
    (item(9, "10.0", "5.0"), "no bidder line"),
    (item(1, "10.0", "5.0") | {"bid_item_sequence_number": ""}, "no sequence number")])
def test_a_match_needs_sequence_code_and_unit(line, status):
    assert with_estimate(line)["estimate_items"].match_status.tolist() == [status]


def test_estimates_without_bidders_say_so():
    assert pt.clean(raw(estimate([item(1, "1.0", "5.0")])))["estimate_items"].match_status[0] == "no bidders"


# ---- bids and totals ----

def test_time_lines_stay_out_of_the_total_and_count_toward_rank():
    t = pt.clean(raw(estimate([item(1, "1.0", "100.0")]),
                     bid("A", 1, [item(1, "1.0", "110.0"), item(2, "10.0", "1.0", unit="$/D")], "110.0"),
                     bid("B", 2, [item(1, "1.0", "100.0"), item(2, "10.0", "9.0", unit="$/D")], "100.0")))
    b = t["bids"]
    assert b.line_sum.tolist() == [Decimal("110.0"), Decimal("100.0")]
    assert b.ab_amount.tolist() == [Decimal("10.0"), Decimal("90.0")]
    assert b.bid_total.tolist() == [Decimal("110.0"), Decimal("100.0")]              # as in the download
    assert b.bid_total_with_time.tolist() == [Decimal("120.0"), Decimal("190.0")]    # as on the dashboard
    assert not b.flag_misses_total.any() and not b.flag_out_of_order.any()
    assert t["bid_items"].flag_time_line.sum() == 2


def test_each_line_is_rounded_and_the_unrounded_sum_is_kept_beside_it():
    # 3 lines of 0.005 exactly: 0.015 unrounded, 0.03 when each rounds half up
    lines = [item(n, "0.5", "0.01") for n in (1, 2, 3)]
    b = pt.clean(raw(estimate(lines), bid("A", 1, lines, "0.03")))["bids"].iloc[0]
    assert (b.line_sum, b.line_sum_rounded) == (Decimal("0.015"), Decimal("0.03"))
    assert b.total_diff == Decimal("-0.015") and b.flag_misses_total and not b.flag_misses_total_rounded


@pytest.mark.parametrize("day, used", [("2024-12-31", "0.00"), ("2025-01-01", "0.01")])
def test_fractions_of_a_cent_are_cut_off_before_2025_and_rounded_after(day, used):
    lines = [item(1, "0.9", "0.01")]
    rows = estimate(lines) + bid("A", 1, lines, used)
    t = pt.clean(raw([r | {"project_actual_let_date": f"{day}T00:00:00.000"} for r in rows]))
    assert t["bid_items"].extension_rounded.tolist() == [Decimal(used)]
    assert not t["bids"].flag_misses_total_rounded.any()
    assert t["bid_items"].extension.tolist() == [Decimal("0.009")]      # the exact amount stays


def test_money_is_exact():
    lines = [item(n, "3.0", "0.1") for n in range(1, 11)]
    b = pt.clean(raw(estimate(lines), bid("A", 1, lines, "3.0")))["bids"].iloc[0]
    assert isinstance(b.line_sum, Decimal) and b.total_diff == 0


def test_one_cent_passes_and_more_does_not():
    lines = [item(1, "1.0", "5.0")]
    t = pt.clean(raw(estimate(lines), bid("A", 1, lines, "5.01"), bid("B", 2, lines, "5.011")))
    assert t["bids"].flag_misses_total.tolist() == [False, True]


@pytest.mark.parametrize("total,held", [("6.0", False), ("6.01", True)])
def test_a_miss_over_one_dollar_quarantines_the_whole_letting(total, held):
    lines = [item(1, "1.0", "5.0")]
    t = pt.clean(raw(estimate(lines), bid("A", 1, lines, total), bid("B", 2, lines, "5.0"),
                     simple(contract="0002-01-001")))
    assert len(t["quarantine"]) == (3 if held else 0)
    assert ("0001-01-001_2026-01-07" in set(t["bids"].letting_id)) is not held
    if held:
        assert "$1.01" in t["quarantine"].quarantined_because.iloc[0]


def test_joint_ventures_count_once_and_keep_both_names():
    lines = [item(1, "1.0", "5.0"), item(2, "1.0", "6.0")]
    t = pt.clean(raw(estimate(lines), bid("Y CO", 1, lines, "11.0"), bid("X CO", 1, lines, "11.0"),
                     bid("Z CO", 2, lines, "11.0")))
    assert t["bids"].bidder.tolist() == ["X CO / Y CO", "Z CO"]
    assert t["bids"].flag_joint.tolist() == [True, False]
    assert (t["lettings"].bids[0], t["lettings"].vendors[0]) == (2, 3)
    assert len(t["bid_items"]) == 6


def test_a_shared_rank_with_one_different_price_is_not_merged():
    t = pt.clean(raw(estimate([item(1, "1.0", "5.0")]),
                     bid("A", 1, [item(1, "1.0", "5.0"), item(2, "1.0", "6.0")], "11.0"),
                     bid("B", 1, [item(1, "1.0", "6.0"), item(2, "1.0", "5.0")], "11.0")))
    assert len(t["bids"]) == 2 and t["bids"].flag_shared_rank_not_joint.all()
    assert t["bids"].bid_id.is_unique


def test_out_of_order_bids_are_flagged():
    b = pt.clean(raw(simple(prices=((7, 12), (5, 10)))))["bids"]
    assert b.flag_out_of_order.all() and b.flag_out_of_order_total_only.all()


# ---- lettings ----

def test_rebid_flags_only_the_earlier_letting():
    t = pt.clean(raw(simple(day="2026-01-07"), simple(day="2026-05-07", prices=((4, 9),))))
    assert t["lettings"].flag_rebid_later.tolist() == [True, False]
    assert not t["lettings"].flag_same_bidders_and_items.any()


@pytest.mark.parametrize("second,prices_match", [(((5, 10), (6, 11), (7, 12)), True), (((5, 9), (6, 11), (7, 12)), False)])
def test_same_bidders_and_items_on_two_dates_is_flagged(second, prices_match):
    t = pt.clean(raw(simple(day="2026-01-07"), simple(day="2026-01-08", prices=second)))
    assert t["lettings"].flag_same_bidders_and_items.all()
    assert t["lettings"].same_prices_too.tolist() == [prices_match] * 2


def test_no_bidder_and_weekend_lettings_are_flagged():
    let = pt.clean(raw(simple(prices=(), day="2026-01-10")))["lettings"].iloc[0]
    assert let.flag_no_bidders and let.flag_weekend and let.weekday == "Saturday" and let.bids == 0


def test_a_letting_with_a_zero_sealed_estimate_is_flagged():
    t = pt.clean(raw(simple(sealed_engineer_s_estimate="0.0"), simple(contract="0002-01-001")))
    assert t["lettings"].flag_zero_estimate.tolist() == [True, False]


def test_a_blank_required_amount_stops_the_load_and_names_the_column():
    with pytest.raises(pt.ParseError, match="sealed_engineer_s_estimate"):
        pt.clean(raw(simple(sealed_engineer_s_estimate="")))


def test_a_letting_in_two_districts_shows_both():
    rows = simple(district_division="Waco")
    rows[0]["district_division"] = "Austin"
    assert pt.clean(raw(rows))["lettings"].district_division.tolist() == ["Austin / Waco"]


# ---- the smaller fixes ----

@pytest.mark.parametrize("value,fixed,why", [
    ("141500057704014.0", "141500057704014", "decimal"),
    ("20890027106010", "020890027106010", "padded"),
    ("20890027106010.0", "020890027106010", "decimal, padded"),
    ("132350AA0252001", "132350AA0252001", ""),
    ("inf", "", "unrecoverable"), ("", "", "")])
def test_bridge_numbers(value, fixed, why):
    assert pt.fix_bridge_number(value) == (fixed, why)


@pytest.mark.parametrize("value,fixed", [(".", ""), ("0", ""), ("-", ""), (" At  Sh 71 ", "AT SH 71"), ("0.5 MI N", "0.5 MI N")])
def test_locations(value, fixed):
    assert pt.fix_location(value) == fixed


def test_item_flags():
    t = pt.clean(raw(
        estimate([item(1, "1.0", "5.0"), item(2, "4.0", "5.0"), item(3, "1.0", "0.01"), item(4, "1.0", "1.0", unit="LS")]),
        *[bid(v, n, [item(1, "1.0", p), item(2, "0.0", "0.0", alternative_bid_code="1A"),
                     item(3, "1.0", "0.005", engineer_s_estimate_unit="0.01"),
                     item(4, "1.0", "1.0", unit="LS", engineer_s_estimate_unit="1.0")], "0.0")
          for n, (v, p) in enumerate([("A", "1.0"), ("B", "1.0"), ("C", "101.0"), ("D", "1.0"), ("E", "0.009")], 1)]))
    q = t["quarantine"]                      # totals are made up, so the letting is quarantined whole
    items = q[q.row_kind == "bidder"].set_index(["vendor", "item_sequence"])
    assert items.flag_price_over_100x[("C", 1)] and items.flag_price_over_100x.sum() == 1
    assert items.flag_price_under_100th[("E", 1)] and items.flag_price_under_100th.sum() == 1
    assert items.flag_unselected_alternate.sum() == 5
    assert items.flag_fraction_of_cent.sum() == 6                 # five at 0.005 and one at 0.009
    assert items.flag_placeholder_estimate.sum() == 10
    est = q[q.row_kind == "estimate"].set_index("item_sequence")
    assert est.flag_unselected_alternate[2] and not est.flag_unselected_alternate[1]


def test_raw_values_are_never_changed():
    before = raw(simple(), estimate([item(9, "1.0", "5.0", nbi_number="inf", project_limits_from=".")]))
    t = pt.clean(before.copy())
    parts = [t[k][["raw_line"] + pt.SOURCE_COLUMNS] for k in pt.ROW_TABLES]
    after = pt.pd.concat(parts).sort_values("raw_line").reset_index(drop=True)
    pt.pd.testing.assert_frame_equal(after, before[["raw_line"] + pt.SOURCE_COLUMNS])


def test_the_alias_table_holds_only_the_pairs_the_owner_approved():
    table = json.loads(pt.ALIASES.read_text())
    assert {(a["from"], a["to"]) for a in table} == {
        ("AUSTIN TRAFFIC SIGNAL CONSTRUCTION CO., INC.", "AUSTIN TRAFFIC SIGNAL CONSTRUCTION CO., LLC"),
        ("FERROVIAL CONSTRUCTION US CORP.", "FERROVIAL CONSTRUCTION US CORP"),
        ("HORIZONE CONSTRUCTION I, LTD", "Horizone Construction I, Ltd"),
        ("LUMIN8 TRANSPORTATION TECHNOLOGIES", "Lumin8 Transportation Technologies, LLC"),
        ("SHORT-LINE CORPORATION", "SHORT-LINE, LLC"),
        ("TISEO PAVING CO.", "TISEO PAVING COMPANY, LLC")}
    assert len(table) == 6 and {a["approved"] for a in table} == {"2026-12-23"}


def test_an_approved_alias_changes_the_name_column_and_flags_it():
    t = pt.clean(raw(simple()), aliases={"BIDDER 1": "FIRST"})
    named = t["bid_items"][t["bid_items"].flag_alias]
    assert set(named.vendor) == {"FIRST"} and set(named.vendor_name) == {"BIDDER 1"}


def test_an_alias_never_merges_two_bidders_in_one_letting():
    with pytest.raises(pt.ParseError, match="alias"):
        pt.clean(raw(simple()), aliases={"BIDDER 1": "BIDDER 2"})
