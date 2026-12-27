"""The wide tables must hold exactly what the state tables hold, and a damaged copy must never be saved."""
import pandas as pd
import pytest

from pipeline import wide_tables as w


def oregon():
    items = pd.DataFrame([
        ["15602", "1", "0001", "0070", "0222-0167500E", "", "RADAR SPEED TRAILER", "EACH", "False", "2.000", "16500.00", "33000.00", "False", "15602.pdf", "2"],
        ["15602", "2", "0001", "0070", "0222-0167500E", "", "RADAR SPEED TRAILER", "EACH", "False", "2.000", "2500.00", "5000.00", "False", "15602.pdf", "2"],
        ["15602", "1", "0001", "0080", "0310-0113000A", "", "REMOVAL OF GUARDRAIL", "FOOT", "True", "45.0", "1950.00", "1950.00", "True", "15602.pdf", "2"],
        ["15602", "2", "0001", "0080", "0310-0113000A", "", "REMOVAL OF GUARDRAIL", "FOOT", "True", "45.0", "0", "0", "False", "15602.pdf", "2"]],
        columns=["contract", "rank", "section", "line", "item", "alt", "description", "unit", "lump_sum", "quantity", "unit_price",
                 "amount", "flag_price_wrapped", "raw_file", "page"])
    bidders = pd.DataFrame([["15602", "1", "CV1", "BROWN", "34950.00"], ["15602", "2", "CV2", "WILDISH", "5000.00"]],
                           columns=["contract", "rank", "vendor_id", "bidder", "total"])
    contracts = pd.DataFrame([["15602", "2025-01-09", "Lane", "OR 126", "False"]],
                             columns=["contract", "listed_opened", "counties", "project", "flag_opened_differs"])
    return dict(bid_items=items, bidders=bidders, contracts=contracts)


def texas():
    row = dict(contract="A-1", letting_id="A-1_2025-01-07", let_date="2025-01-07", work="Construction", district_division="Waco",
               project_name="SH 6", vendor="ACME", bid_rank_sequence_number="1", bid_total_amount="100.0", item_sequence="1",
               bid_code="500-7001", bid_item_description="MOBILIZATION", measurement_unit="LS", bid_item_quantity="1.0",
               bid_item_unit_price_amount="100.0", extension_rounded="100.00", engineer_s_estimate_unit="90.0",
               alternative_bid_code="", flag_time_line="False", flag_unselected_alternate="False", flag_nominal_bid="False",
               raw_file="page_1.csv", raw_line="2")
    rows = [row, row | dict(item_sequence="2", bid_code="800-6001", measurement_unit="$/D", extension_rounded="500.00",
                            flag_time_line="True", raw_line="3")]
    lettings = pd.DataFrame([dict(letting_id="A-1_2025-01-07", sealed_estimate="90.0", flag_no_bidders="False", flag_rebid_later="True")])
    bids = pd.DataFrame([dict(letting_id="A-1_2025-01-07", rank="1", bid_total="100.0", flag_joint="False")])
    return dict(bid_items=pd.DataFrame(rows), lettings=lettings, bids=bids)


def washington():
    items = pd.DataFrame([[c, n, line, part, "", name, unit, lump, q, price, amount, f"{c}.pdf", "1"] for c, n, line, part, name, unit, lump, q, price, amount in [
        ("XE1", "1", "1", "BASE", "MOBILIZATION", "L.S.", "True", "1", "500.00", "500.00"), ("XE1", "1", "2", "BASE", "GRAVEL", "TON", "False", "10", "2.00", "20.00"),
        ("XE1", "1", "3", "A1", "EXTRA", "EACH", "False", "1", "7.00", "7.00"),
        ("XE1", "101", "1", "BASE", "MOBILIZATION", "L.S.", "True", "1", "400.00", "400.00"), ("XE1", "101", "2", "BASE", "GRAVEL", "TON", "False", "10", "1.00", "10.00"),
        ("XE1", "101", "3", "A1", "EXTRA", "EACH", "False", "1", "9.00", "9.00")]],
        columns=["contract", "bid_no", "line", "part", "section", "description", "unit", "lump_sum", "quantity", "unit_price", "amount", "raw_file", "page"])
    bidders = pd.DataFrame([["XE1", "1", "1", "900", "ACME", "520.00", "BASE", "False"], ["XE1", "101", "", "901", "BUILDER", "419.00", "BASE + A1", "True"]],
                           columns=["contract", "bid_no", "rank", "vendor_id", "bidder", "total", "total_covers", "rejected"])
    contracts = pd.DataFrame([["XE1", "2025-01-09", "KING", "SR 1 PAVING", "530.00", "True"]],
                             columns=["contract", "opened", "counties", "title", "estimate", "flag_item_number_skipped"])
    estimates = pd.DataFrame([["XE1", "1", "450.00"], ["XE1", "2", "8.00"], ["XE1", "3", "6.00"]], columns=["contract", "line", "unit_price"])
    totals = pd.DataFrame([["XE1", "1", "0.00"], ["XE1", "101", "0.00"]], columns=["contract", "bid_no", "total_minus_lines"])
    return dict(bid_items=items, bidders=bidders, contracts=contracts, estimate_items=estimates, part_totals=totals)


def tennessee():
    items = pd.DataFrame([[c, d, line, "ROADWAY", "303-01", name, unit, "2.000", b, price, amount, priced, f"{d}.pdf", "4"] for c, d, line, name, unit, b, price, amount, priced in [
        ("CN1", "2025-01-10", "1", "GRAVEL", "TON", "ACME", "10.00", "20.00", "True"), ("CN1", "2025-01-10", "1", "GRAVEL", "TON", "BUILDER", "11.00", "22.00", "True"),
        ("CN1", "2025-01-10", "2", "PIPE", "L.F.", "ACME", "5.00", "10.00", "True"), ("CN1", "2025-01-10", "2", "PIPE", "L.F.", "BUILDER", "", "", "False"),
        ("CN1", "2025-02-07", "1", "GRAVEL", "TON", "ACME", "9.00", "18.00", "True")]],
        columns=["contract", "opened", "line", "category", "item", "description", "unit", "quantity", "bidder", "unit_price", "amount", "priced", "raw_file", "page"])
    bidders = pd.DataFrame([["CN1", "2025-01-10", "BUILDER", "1", "122.00", "22.00", "False", "False"], ["CN1", "2025-01-10", "ACME", "2", "230.00", "30.00", "False", "False"],
                            ["CN1", "2025-01-10", "CHEAP", "", "5.00", "", "False", "True"], ["CN1", "2025-02-07", "ACME", "1", "18.00", "18.00", "False", "False"],
                            ["CN2", "2025-02-07", "ACME", "1", "77.00", "77.00", "True", "False"]],
                           columns=["contract", "opened", "bidder", "rank", "total", "cost", "rejected", "left_out"]).assign(raw_file="r.pdf")
    contracts = pd.DataFrame([["CN1", "2025-01-10", "KNOX COUNTY", "PAVING", "25.00", "True", "1", "False"], ["CN1", "2025-02-07", "KNOX COUNTY", "PAVING", "19.00", "False", "0", "True"],
                              ["CN2", "2025-02-07", "POLK COUNTY", "SIGNS", "", "False", "0", "False"]],
                             columns=["contract", "opened", "counties", "description", "estimate", "time_bid", "left_out_bidders", "flag_set_dollar"])
    return dict(bid_items=items, bidders=bidders, contracts=contracts)


STATES = {"tennessee": (w.tennessee, tennessee), "oregon": (w.oregon, oregon), "texas": (w.texas, texas), "washington": (w.washington, washington)}


@pytest.mark.parametrize("state", STATES)
def test_same_columns_and_every_check_passes(state):
    build, tables = STATES[state]
    wide = build(tables())
    assert list(wide) == list(w.COLUMNS)
    assert w.problems(state, wide, tables()) == ([], [])


def test_a_lump_sum_price_is_marked_even_when_the_unit_is_feet():
    wide = w.oregon(oregon())
    assert wide.price_covers.tolist() == ["one unit", "one unit", "whole line", "whole line"]
    assert wide.unit.tolist()[2] == "FOOT" and wide.standard_unit.tolist()[2] == "foot"


def test_blank_and_zero_stay_different():
    wide = w.oregon(oregon())
    assert wide.unit_price.tolist()[3] == "0"
    assert set(wide.estimate_unit_price) == {""}


def test_the_estimate_for_the_whole_job_is_copied_or_blank():
    assert set(w.texas(texas()).estimate_total) == {"90.0"} and set(w.oregon(oregon()).estimate_total) == {""}


def test_time_lines_stay_in_the_table_but_out_of_the_total():
    wide = w.texas(texas())
    assert wide.counts_in_total.tolist() == ["True", "False"]
    assert wide["flags"].tolist() == ["rebid_later", "rebid_later; time_line"]


def test_a_unit_we_have_not_defined_is_left_blank_and_reported():
    t = texas()
    t["bid_items"].loc[0, "measurement_unit"] = "FURLONG"
    wide = w.texas(t)
    assert wide.standard_unit.tolist()[0] == ""
    assert any("FURLONG" in p for p in w.problems("texas", wide, t)[0])


def swap(d):
    d = d.copy()
    d.loc[[0, 1], "unit_price"] = d.loc[[1, 0], "unit_price"].values
    return d


DAMAGE = {"row lost": lambda d: d.drop(index=1), "row doubled": lambda d: pd.concat([d, d.iloc[[0]]]),
          "lost and doubled": lambda d: pd.concat([d.drop(index=1), d.iloc[[0]]]), "prices swapped": swap,
          "name changed": lambda d: d.assign(item_name="X"), "bidder changed": lambda d: d.assign(bidder="X"),
          "unit changed": lambda d: d.assign(unit="TON"), "quantity reformatted": lambda d: d.assign(quantity="2"),
          "zero blanked": lambda d: d.assign(unit_price=d.unit_price.replace("0", ""))}


@pytest.mark.parametrize("damage", DAMAGE)
def test_damage_is_caught_and_nothing_is_saved(damage, tmp_path):
    tables, bad = oregon(), DAMAGE[damage](w.oregon(oregon()))
    assert w.problems("oregon", bad, tables)[0]
    with pytest.raises(w.ParseError):
        w.save("oregon", bad, tables, tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_a_bid_that_misses_its_printed_total_is_reported():
    t = oregon()
    t["bidders"].loc[0, "total"] = "34950.02"
    assert w.problems("oregon", w.oregon(t), t)[1] == [("15602", "BROWN", "-0.02")]


def test_only_the_exact_bid_already_reported_may_miss(tmp_path):
    t = texas()
    t["bid_items"]["bid_total_amount"] = "100.5"
    t["bids"] = t["bids"].assign(bidder="ACME", flag_misses_total_rounded="True")
    assert w.save("texas", w.texas(t), t, tmp_path)[1] == [("A-1_2025-01-07", "ACME", "-0.50")]
    t["bids"]["bidder"] = "SOMEONE ELSE"
    with pytest.raises(w.ParseError):
        w.save("texas", w.texas(t), t, tmp_path)


def test_saved_file_reads_back_the_same(tmp_path):
    t = oregon()
    w.save("oregon", w.oregon(t), t, tmp_path)
    back, wide = w.read(tmp_path / "oregon.csv.gz"), w.oregon(t)
    assert list(back) == list(wide) and (back.values == wide.values).all()


def test_washington_keeps_rejected_bids_marked_and_unranked():
    wide = w.washington(washington())
    assert wide["rank"].tolist() == ["1"] * 3 + [""] * 3
    assert wide["flags"].tolist() == ["item_number_skipped"] * 3 + ["item_number_skipped; rejected_bid"] * 3
    assert wide.estimate_unit_price.tolist() == ["450.00", "8.00", "6.00"] * 2 and set(wide.estimate_total) == {"530.00"}


def test_an_alternate_counts_only_if_the_total_covers_it():
    assert w.washington(washington()).counts_in_total.tolist() == ["True", "True", "False", "True", "True", "True"]


@pytest.mark.parametrize("damage", ["row lost", "row doubled", "prices swapped", "name changed", "bidder changed"])
def test_damage_to_washington_is_caught(damage):
    assert w.problems("washington", DAMAGE[damage](w.washington(washington())), washington())[0]


def test_a_washington_total_may_miss_only_where_the_load_accepted_it(tmp_path):
    t = washington()
    t["bidders"].loc[0, "total"] = "520.02"
    with pytest.raises(w.ParseError):
        w.save("washington", w.washington(t), t, tmp_path)
    t["part_totals"].loc[0, "total_minus_lines"] = "0.02"
    assert w.save("washington", w.washington(t), t, tmp_path)[1] == [("XE1", "ACME", "-0.02")]


def test_a_tennessee_contract_opened_twice_stays_two_openings():
    wide = w.tennessee(tennessee())
    assert wide.opening_id.tolist() == ["CN1_2025-01-10"] * 4 + ["CN1_2025-02-07"]
    assert wide.estimate_total.tolist() == ["25.00"] * 4 + ["19.00"]
    assert wide["flags"].tolist() == ["time_bid; bid_left_out"] * 4 + ["set_dollar"]


def test_a_tennessee_total_leaves_out_time_and_unpriced_alternates():
    wide = w.tennessee(tennessee())
    assert wide.bid_total.tolist() == ["30.00", "22.00", "30.00", "22.00", "18.00"] and wide["rank"].tolist() == ["2", "1", "2", "1", "1"]
    assert wide.counts_in_total.tolist() == ["True", "True", "True", "False", "True"]


def test_tennessee_bids_with_only_a_total_are_kept_apart_with_a_reason():
    alone = w.totals_only(tennessee())
    assert list(alone) == w.TOTALS_ONLY and alone[["opening_id", "bidder", "bid_total", "why"]].values.tolist() == [
        ["CN1_2025-01-10", "CHEAP", "5.00", "bid_left_out"], ["CN2_2025-02-07", "ACME", "77.00", "rejected_bid"]]
    t = tennessee()
    t["bidders"].loc[4, "rejected"] = "False"
    with pytest.raises(w.ParseError, match="no reason"):
        w.totals_only(t)


@pytest.mark.parametrize("damage", ["row lost", "row doubled", "prices swapped", "name changed", "bidder changed"])
def test_damage_to_tennessee_is_caught(damage):
    assert w.problems("tennessee", DAMAGE[damage](w.tennessee(tennessee())), tennessee())[0]
