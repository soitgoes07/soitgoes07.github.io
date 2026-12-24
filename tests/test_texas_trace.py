"""TxDOT's rows are preserved untouched, and everything we change afterwards is logged."""
import csv
import gzip
import hashlib
import json

import pytest

from pipeline import checks as ck
from pipeline import parse_texas as pt
from pipeline import preserve_texas as keep
from pipeline import texas_log as tl
from texas_rows import bid, estimate, item, raw, simple


# ---- the untouched table ----

@pytest.fixture
def download(tmp_path):
    """Two downloaded pages and their manifest, with awkward text."""
    folder = tmp_path / "raw" / "texas" / "backfill-1"
    folder.mkdir(parents=True)
    rows = simple(project_limits_from=' AT  "DRAW", N. ') + simple(contract="0002-02-002", highway="FM\u201c1\u201d")
    entries = []
    for n, part in enumerate((rows[:9], rows[9:]), 1):
        page = folder / f"page_{n:03d}.csv"
        with open(page, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, list(rows[0]), quoting=csv.QUOTE_ALL, lineterminator="\n")
            w.writeheader()
            w.writerows(part)
        entries.append({"file": f"texas/backfill-1/{page.name}", "sha256": hashlib.sha256(page.read_bytes()).hexdigest()})
    (tmp_path / "raw" / "manifest.jsonl").write_text("".join(json.dumps(e) + "\n" for e in entries))
    return folder, rows, tmp_path / "source"


def test_the_untouched_table_has_every_row_and_column_and_nothing_else(download):
    folder, rows, out = download
    path = keep.preserve(folder, out)
    with gzip.open(path, "rt", newline="", encoding="utf-8") as f:
        assert list(csv.DictReader(f)) == [{k: str(v) for k, v in r.items()} for r in rows]


def test_it_is_byte_for_byte_and_read_only(download):
    folder, _, out = download
    path = keep.preserve(folder, out)
    one, two = ((folder / f"page_00{n}.csv").read_bytes() for n in (1, 2))
    assert gzip.decompress(path.read_bytes()) == one + two.split(b"\n", 1)[1]
    assert not path.stat().st_mode & 0o222


def test_running_again_changes_nothing_and_a_different_table_is_never_overwritten(download):
    folder, _, out = download
    path = keep.preserve(folder, out)
    before = path.read_bytes()
    assert keep.preserve(folder, out) == path and path.read_bytes() == before
    path.chmod(0o644)
    path.write_bytes(gzip.compress(b"something else\n"))
    with pytest.raises(pt.ParseError, match="differs"):
        keep.preserve(folder, out)
    assert gzip.decompress(path.read_bytes()) == b"something else\n"


def test_a_page_changed_since_the_download_is_refused(download):
    folder, _, out = download
    page = folder / "page_001.csv"
    page.write_bytes(page.read_bytes().replace(b"Overlay", b"overlay", 1))
    with pytest.raises(pt.ParseError, match="SHA-256"):
        keep.preserve(folder, out)
    assert not list(out.glob("*"))


@pytest.mark.parametrize("column", ["vendor_name", "project_limits_from", "bid_total_amount", ":id"])
def test_a_changed_txdot_value_is_caught_on_every_load(column):
    rows = raw(simple())
    t = pt.clean(rows)
    assert ck.unchanged(rows, t).status == "PASS"
    t["bid_items"].loc[2, column] = "different"
    assert ck.unchanged(rows, t).status == "FAIL"
    assert "TxDOT's own values are unchanged" not in ck.OPEN_QUESTIONS       # so a failure stops the load


def test_a_changed_field_on_disk_is_caught(download, tmp_path):
    folder, rows, out = download
    path = keep.preserve(folder, out)
    tables = tmp_path / "clean"
    pt.write_tables(pt.clean(raw(rows)), tables)
    files = [tables / f"{n}.csv.gz" for n in pt.ROW_TABLES]
    assert keep.fields_that_differ(path, files) == (len(rows), 0, 0)
    text = gzip.decompress(files[0].read_bytes()).replace(b"Overlay", b"overlay", 1)
    files[0].write_bytes(gzip.compress(text))
    assert keep.fields_that_differ(path, files)[1] == 1
    files[1].write_bytes(gzip.compress(gzip.decompress(files[1].read_bytes()).rsplit(b"\n", 2)[0] + b"\n"))
    assert keep.fields_that_differ(path, files)[2] == 1


# ---- the change log ----

def entries(t, rule):
    log = tl.change_log(t)
    return log[log.rule == rule]


def test_moved_rows_are_logged_one_by_one():
    rows = simple()
    log = entries(pt.clean(raw(rows, rows[2:3])), "Duplicate bidder row set aside")
    assert log.raw_line.tolist() == [10] and log.now_in.tolist() == ["removed_rows"]
    off = pt.clean(raw([r | {"bid_total_amount": "500.0"} for r in simple()]))
    assert len(entries(off, "Bid opening held in quarantine")) == len(off["quarantine"]) == 8


def test_changed_values_show_what_txdot_sent_and_what_we_use():
    t = pt.clean(raw(simple(project_limits_from="At  Draw", nbi_number="12345.0")))
    where = entries(t, "Start location text standardized").iloc[0]
    assert (where.txdot_column, where.as_received, where.our_column, where.used, where.rows) == (
        "project_limits_from", "At  Draw", "limits_from", "AT DRAW", 8)
    bridge = entries(t, "Bridge number repaired").iloc[0]
    assert (bridge.as_received, bridge.used) == ("12345.0", "000000000012345")


def test_time_lines_and_joint_bids_are_logged():
    lines = [item(1, "1.0", "100.0"), item(2, "3819.0", "40.0", unit="$/D")]
    t = pt.clean(raw(estimate([item(1, "1.0", "100.0")]), bid("A", 1, lines, "100.0"), bid("B", 1, lines, "100.0")))
    assert entries(t, "Time cost left out of the sum of lines").as_received.tolist() == ["3819.0 x 40.0"] * 2
    assert entries(t, "Two companies counted as one bid").as_received.tolist() == ["A / B"]


def test_lines_rounded_to_the_cent_are_logged_with_the_exact_amount():
    lines = [item(1, "0.5", "0.01"), item(2, "1.0", "0.02")]
    log = entries(pt.clean(raw(estimate(lines), bid("A", 1, lines, "0.03"))), "Line amount rounded to the cent")
    assert log[["as_received", "our_column", "used"]].values.tolist() == [
        ["0.5 x 0.01 = 0.005", "extension_rounded", "0.01"]]


def test_lines_cut_off_before_2025_are_logged_as_their_own_rule():
    lines = [item(1, "0.9", "0.01")]
    rows = [r | {"project_actual_let_date": "2024-12-03T00:00:00.000"} for r in estimate(lines) + bid("A", 1, lines, "0.0")]
    t = pt.clean(raw(rows))
    assert entries(t, "Line amount cut off at the cent, before 2025").used.tolist() == ["0.00"]
    assert entries(t, "Line amount rounded to the cent").empty


def test_untouched_data_has_an_empty_log_and_every_rule_is_explained():
    assert tl.change_log(pt.clean(raw(simple()))).empty
    for action, what, why, approved in tl.RULES.values():
        assert action and what and why and approved


def test_every_column_that_isnt_txdots_is_labeled():
    tables = pt.clean(raw(simple(), simple()[2:3]))
    labels = tl.column_guide(tables)
    assert set(labels.origin) == {"TxDOT, unchanged", "Copied from TxDOT", "Calculated by us"}
    ours = labels[labels.origin != "TxDOT, unchanged"]
    assert (ours.how != "").all()
    assert labels.set_index(["table", "column"]).origin["bids", "bid_total_with_time"] == "Calculated by us"
    tables["bids"]["mystery"] = 1
    with pytest.raises(KeyError, match="mystery"):
        tl.column_guide(tables)


def test_history_grows_only_when_something_changed(tmp_path):
    log = tl.change_log(pt.clean(raw(simple(project_limits_from="At  Draw"))))
    for status in ("provisional", "provisional", "passed"):
        tl.write_history(tmp_path / "history.jsonl", log, "texas/backfill-1", "abc", status)
    lines = [json.loads(x) for x in (tmp_path / "history.jsonl").read_text().splitlines()]
    assert [x["load"] for x in lines] == ["provisional", "passed"]
    assert lines[0]["rows_affected"] == {"Start location text standardized": 8} and lines[0]["when"]
