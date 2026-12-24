"""The parser must reproduce the golden files exactly. A draft counts only once the owner confirms it."""
import csv
import json
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest

from pipeline import parse_texas as pt
from pipeline import texas_golden as tg

FILES = sorted((Path(__file__).parent / "golden" / "texas").glob("*.json"))
needs_data = pytest.mark.skipif(not pt.RAW.exists(), reason="the raw download is only on the owner's computer")


@pytest.fixture(scope="module")
def items():
    raw = pt.read_raw()
    contracts = {json.loads(p.read_text())["contract"] for p in FILES}
    return pt.clean(raw[raw.controlling_project_id_ccsj.isin(contracts)].reset_index(drop=True))


# Totals read from TxDOT's Bid Tabulations dashboard on Dec 23, 2026, in rank order.
DASHBOARD = {
    "0527-03-025_2026-01-07": ["1089638.37", "1114906.53", "1132861.71", "1147523.92", "1156978.37", "1177116.46",
                               "1178853.83", "1335952.99", "1364189.73", "1454222.12", "1609717.95"],
    "6501-52-001_2026-10-14": ["160931.00", "158714.27", "164369.00", "168207.50", "182004.50", "266575.03",
                               "276290.00", "351277.00"]}


def test_there_are_two_golden_files():
    assert len(FILES) == 2


@needs_data
@pytest.mark.parametrize("letting", DASHBOARD)
def test_totals_equal_the_dashboard(items, letting):
    bids = items["bids"][items["bids"].letting_id == letting].sort_values("rank")
    assert bids.bid_total_with_time.tolist() == [Decimal(x) for x in DASHBOARD[letting]]


def test_the_grid_shows_both_totals_only_where_time_is_bid(tmp_path):
    for path in FILES:
        golden = json.loads(path.read_text())
        rows = {r[2]: r[5:] for r in csv.reader(open(tg.write_sheet(golden, tmp_path)))}
        shown = rows.get("TOTAL WITH TIME COST (our calculation)")
        if golden["contract"] == "0527-03-025":
            assert [Decimal(x) for x in shown] == [Decimal(x) for x in DASHBOARD[path.stem]]
        else:
            assert shown is None


@needs_data
@pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)
def test_parser_reproduces_the_golden_file(items, path):
    golden = json.loads(path.read_text())
    letting = f"{golden['contract']}_{golden['let_date']}"
    bids = items["bids"][items["bids"].letting_id == letting]
    assert [(b.bidder, b.rank, str(b.bid_total)) for b in bids.itertuples()] == [
        (b["bidder"], b["rank"], b["bid_total"]) for b in golden["bidders"]]
    lines = items["bid_items"][items["bid_items"].letting_id == letting]
    got = {(r.item_sequence, r.vendor): (r.bid_code, r.bid_item_description, r.measurement_unit,
                                         r.bid_item_quantity, r.bid_item_unit_price_amount)
           for r in lines.itertuples()}
    assert got == {(i["item"], name): (i["code"], i["description"], i["unit"], i["quantity"], price)
                   for i in golden["items"] for name, price in i["unit_prices"].items()}
    if not golden["confirmed_by_owner"]:
        pytest.skip("matches the parser, but NOT CONFIRMED by the owner against the official tabulation")


def test_a_confirmed_golden_file_is_never_overwritten(tmp_path, monkeypatch):
    monkeypatch.setattr(tg, "GOLDEN", tmp_path / "golden")
    monkeypatch.setattr(tg, "CHECKS", tmp_path / "checks")
    monkeypatch.setattr(tg, "LETTINGS", {("0001-01-001", "2026-01-07"): "test"})
    (tmp_path / "golden").mkdir()
    (tmp_path / "checks").mkdir()
    (tmp_path / "checks" / "bidtabs_spotcheck.csv").write_text("filled in by hand")
    mine = {"contract": "0001-01-001", "confirmed_by_owner": "2026-12-24", "bidders": [], "items": []}
    file = tmp_path / "golden" / "0001-01-001_2026-01-07.json"
    file.write_text(json.dumps(mine))
    tg.main()
    assert json.loads(file.read_text()) == mine
    assert (tmp_path / "checks" / "bidtabs_spotcheck.csv").read_text() == "filled in by hand"


def test_spot_check_has_twenty_different_contracts_and_blank_answers():
    sheet = tg.CHECKS / "bidtabs_spotcheck.csv"
    if not sheet.exists():
        pytest.skip("the sheet is only on the owner's computer")
    s = pd.read_csv(sheet, dtype=str)
    assert len(s) == 20 and s.contract.nunique() == 20
    assert s.chosen_because.value_counts()["ordinary"] == 13
