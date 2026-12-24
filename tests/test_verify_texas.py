"""The independent row check must notice anything dropped, added or changed. No network."""
import csv
import gzip

import httpx
import pytest

from pipeline import verify_texas as vt
from tests.texas_rows import simple


def write(path, rows, opener=open):
    with opener(path, "wt", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def tallies(tmp_path, raw_rows, clean_rows):
    write(tmp_path / "page_001.csv", raw_rows)
    write(tmp_path / "bid_items.csv.gz", clean_rows, gzip.open)
    return vt.tally([tmp_path / "page_001.csv"]), vt.tally([tmp_path / "bid_items.csv.gz"])


def changed(rows, i, **values):
    return [r | values if n == i else r for n, r in enumerate(rows)]


def test_the_same_rows_in_any_order_agree(tmp_path):
    raw, clean = tallies(tmp_path, simple(), simple()[::-1])
    assert vt.differ(raw, clean) == [] and raw[("0001-01-001", "2026-01-07")][0] == 8


@pytest.mark.parametrize("clean", [
    simple()[1:], simple() + simple()[:1], simple()[1:] + simple()[1:2],
    changed(simple(), 3, bid_item_unit_price_amount="10.01"), changed(simple(), 3, bid_item_quantity="6.0"),
    changed(simple(), 3, controlling_project_id_ccsj="0002-02-002")],
    ids=["dropped", "added", "one dropped and another doubled", "price", "quantity", "wrong contract"])
def test_a_dropped_or_changed_row_is_noticed(tmp_path, clean):
    raw, clean = tallies(tmp_path, simple(), clean)
    assert ("0001-01-001", "2026-01-07") in vt.differ(raw, clean)


def test_the_servers_answer_is_read_like_the_files(tmp_path):
    raw, _ = tallies(tmp_path, simple(), simple())
    answer = [{"c": "0001-01-001", "d": "2026-01-07T13:00:00.000", "n": "8", "q": "60.0", "p": "66.0"}]
    client = httpx.Client(base_url="https://test", transport=httpx.MockTransport(lambda r: httpx.Response(200, json=answer)))
    assert vt.differ(vt.from_server(vt.ask_server(client)), raw) == []


def test_an_answer_that_may_be_cut_off_is_refused():
    with pytest.raises(SystemExit, match="cut off"):
        vt.from_server([{}] * vt.LIMIT)


def test_new_and_expired_lettings_are_not_errors_but_a_changed_one_is():
    server, raw = {"a": 1, "new": 1, "both": 2}, {"a": 1, "old": 1, "both": 3}
    assert vt.differ(server, raw, only_shared=True) == ["both"]
