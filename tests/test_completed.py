"""The completed-project parser, log and checks, on small made-up workbooks. The last tests use the real files."""
import json
import stat
from datetime import date, datetime
from decimal import Decimal

import openpyxl
import pandas as pd
import pytest

from pipeline import checks_completed as cc
from pipeline import completed_golden, completed_log, completed_report
from pipeline import parse_completed as pc
from pipeline import preserve_completed as pr
from pipeline.parse_texas import ParseError

D = Decimal
NEW = ["DISTRICT", "CCSJ", "COUNTY", "HIGHWAY", "DATE FINAL ESTIMATE PAID", "CONTRACT AWARD AMOUNT", "CHANGE ORDERS",
       "CO BY THRD PRTY", "AMOUNT PAID", "UNDER OVER BUDGET", "CONTRACT DAYS", "CHARGED DAYS", "DAYS ADDED",
       "THIRD PARTY DAYS ADDED", "UNDER OVER SCHEDULE"]
OLD = ["DISTRICT", "COUNTY", "HIGHWAY", "C C S J", "DATE FINAL ESTIMATE PAID", "CONTRACT AWARD", "CHANGE ORDERS",
       "AMOUNT PAID", "UNDER/OVER BUDGET", "CONTRACT DAYS", "DAYS ADDED", "DAYS USED", "UNDER/OVER SCHEDULE"]


def new_row(ccsj="0001-02-003", day=datetime(2023, 10, 2), award=100.0, changes=10.0, third=4.0, paid=115.0):
    return ["WACO", ccsj, "HILL", "SH  6 ", day, award, changes, third, paid, "=1+1", 50, 60, 5, 0, 5]


def old_row(ccsj=102003, day=datetime(2017, 4, 3), award=100, changes=0, paid=100):
    return ["WACO", "HILL", "IH 35", ccsj, day, award, changes, paid, 0, 50, 0, 40, -10]


def make(folder, name, headings, rows, hide=(), secret=False):
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "OTOB"
    sheet.append(["BUDGET = CONTRACT AWARD PLUS CHANGE ORDERS"])
    sheet.append(headings)
    for row in rows:
        sheet.append(row)
    for number in hide:
        sheet.row_dimensions[number].hidden = True
    if secret:
        extra = book.create_sheet("Summary")
        extra["A1"] = "internal"
        extra.sheet_state = "veryHidden"
    path = folder / f"sunset-completed-projects-{name}.xlsx"
    book.save(path)
    return path


def load(tmp_path, *books):
    """Read made-up files the way the pipeline does. books: (name, headings, rows[, options])."""
    out = tmp_path / "source"
    out.mkdir(exist_ok=True)
    preserved = []
    for i, (name, headings, rows, *options) in enumerate(books):
        path = make(tmp_path, name, headings, rows, **(options[0] if options else {}))
        preserved.append((pr.preserve_file((path, out)), {"file": f"txdot_completed/{path.name}",
                                                         "downloaded_at": f"2026-12-23T00:00:{i:02d}Z"}))
    return preserved


def tables(tmp_path, *books):
    return pc.clean(pc.read_all(load(tmp_path, *books)))


# ---- the untouched copy ----

def test_untouched_table_keeps_hidden_parts_formulas_and_exact_text(tmp_path):
    path = make(tmp_path, "090123", NEW, [new_row(award=5447354.4000000004)], hide=[3], secret=True)
    table = pr.preserve_file((path, tmp_path))
    cells = {(c["sheet"], c["column"] + c["row"]): c for c in pr.read_cells(table)}
    assert cells["Summary", "A1"]["sheet_state"] == "veryHidden"
    assert cells["OTOB", "A3"]["row_hidden"] == "yes" and cells["OTOB", "A2"]["row_hidden"] == ""
    assert cells["OTOB", "J3"]["formula"] == "1+1"
    assert cells["OTOB", "D3"]["stored"] == "SH  6 "
    assert not table.stat().st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)


def test_untouched_table_is_never_overwritten(tmp_path):
    path = make(tmp_path, "090123", NEW, [new_row()])
    pr.preserve_file((path, tmp_path))
    pr.preserve_file((path, tmp_path))
    make(tmp_path, "090123", NEW, [new_row(paid=1.0)])
    with pytest.raises(ParseError, match="not overwritten"):
        pr.preserve_file((path, tmp_path))


def test_a_file_missing_from_the_manifest_or_changed_on_disk_stops_the_load(tmp_path):
    folder = tmp_path / "txdot_completed"
    folder.mkdir()
    path = make(folder, "090123", NEW, [new_row()])
    (tmp_path / "manifest.jsonl").write_text(json.dumps({"file": f"txdot_completed/{path.name}", "sha256": "0"}) + "\n")
    with pytest.raises(ParseError, match="SHA-256"):
        pr.files(tmp_path)
    (tmp_path / "manifest.jsonl").write_text("")
    with pytest.raises(ParseError, match="manifest"):
        pr.files(tmp_path)


# ---- parsing ----

@pytest.mark.parametrize("text, value", [("5447354.4000000004", "5447354.40"), ("8999249.6699999999", "8999249.67"),
                                         ("-25425.850000000002", "-25425.85"), ("0", "0.00"), ("1E-3", None),
                                         ("12.345", None), ("", None), ("n/a", None)])
def test_money(text, value):
    assert pc.money(text) == (None if value is None else D(value))


@pytest.mark.parametrize("text, value", [("18102029", "0181-02-029"), ("505102", "0005-05-102"),
                                         ("0014-07-101", "0014-07-101"), ("14-07-101", None), ("", None)])
def test_contract_id(text, value):
    assert pc.contract_id(text) == value


def test_periods_and_fiscal_years():
    assert pc.period("sunset-completed-projects-090123.xlsx") == (date(2023, 9, 1), date(2024, 2, 29))
    assert pc.period("a/sunset-completed-projects-030126__2027-01-05.xlsx") == (date(2026, 3, 1), date(2026, 8, 31))
    assert pc.excel_date("45172") == date(2023, 9, 3)
    assert [pc.fiscal_year(date(2023, m, 1)) for m in (8, 9)] == [2023, 2024]


def test_columns_are_matched_by_name_and_unknown_names_stop_the_load(tmp_path):
    t = tables(tmp_path, ("030117", OLD, [old_row()]))
    r = t["contracts"].iloc[0]
    assert (r.contract, r.award, r.days_charged, r.finished) == ("0001-02-003", D("100.00"), 40, date(2017, 4, 3))
    assert r.third_party is None and r.txdot_ccsj == "102003"
    with pytest.raises(ParseError, match="unknown column names"):
        tables(tmp_path, ("090118", [*OLD[:-1], "SURPRISE"], [old_row(day=datetime(2018, 10, 1))]))
    with pytest.raises(ParseError, match="outside the named columns"):
        tables(tmp_path, ("090119", OLD, [[*old_row(day=datetime(2019, 10, 1)), "stray"]]))


def test_latest_file_wins_and_older_rows_say_what_changed(tmp_path):
    first = [new_row(), new_row("0009-09-009", changes=1.0)]
    second = [new_row(), new_row("0009-09-009", changes=9.0), new_row("0005-05-005", datetime(2024, 5, 1))]
    t = tables(tmp_path, ("030124", NEW, second, {"hide": [3, 4]}), ("090123", NEW, first))
    assert len(t["contracts"]) == 3 and len(t["superseded_rows"]) == 2
    kept = t["contracts"].set_index("contract")
    assert kept.loc["0009-09-009"].change_orders == D("9.00") and kept.loc["0009-09-009"].flag_hidden_row
    assert set(kept.raw_file) == {"txdot_completed/sunset-completed-projects-030124.xlsx"}
    old = t["superseded_rows"].set_index("contract")
    assert old.superseded_because.to_dict() == {"0001-02-003": "repeated unchanged", "0009-09-009": "amounts changed"}


def test_a_reissued_file_replaces_the_first_version(tmp_path):
    t = tables(tmp_path, ("030124", NEW, [new_row(paid=1.0), new_row("0005-05-005")]),
               ("030124__2026-12-24", NEW, [new_row(paid=2.0)]))
    assert t["contracts"].paid.tolist() == [D("2.00")]
    assert t["quarantine"].contract.tolist() == ["0005-05-005"]         # dropped by the reissue: held for review


def test_an_unreadable_id_stops_the_load(tmp_path):
    with pytest.raises(ParseError, match="unreadable contract IDs"):
        tables(tmp_path, ("090123", NEW, [new_row("0009-09-009")]), ("030124", NEW, [new_row("9-09-009")]))


def test_changes_outside_the_amounts_are_not_called_unchanged(tmp_path):
    later = new_row()
    later[12] = 9
    t = tables(tmp_path, ("090123", NEW, [new_row()]), ("030124", NEW, [later]))
    old = t["superseded_rows"].iloc[0]
    assert (old.superseded_because, old.changed_since) == ("other details changed", "days_added")


def test_blank_values_reach_quarantine_without_crashing_the_reports(tmp_path):
    blank_budget = new_row("0005-05-005")
    blank_budget[9] = None
    t = tables(tmp_path, ("030124", NEW, [new_row(paid=None), blank_budget]))
    rows = pc.every_row(t)
    assert len(t["quarantine"]) == 1 and len(pc.as_published(rows, "-030124")) == 1
    assert cc.budget_column(rows).iloc[0].paid_minus_award_minus_third_party == 0


def test_a_bad_row_quarantines_the_contract_instead_of_falling_back(tmp_path):
    t = tables(tmp_path, ("090123", NEW, [new_row(), new_row("0005-05-005")]),
               ("030124", NEW, [new_row(paid=None), new_row("0005-05-005")]))
    assert t["contracts"].contract.tolist() == ["0005-05-005"]
    assert len(t["quarantine"]) == 2 and "paid is missing" in " ".join(t["quarantine"].quarantined_because)


def test_three_budgets_and_the_bridge():
    r = pc.budgets(dict(award=D("100.00"), change_orders=D("10.00"), third_party=D("4.00"), paid=D("114.40")))
    assert (r["ok_award"], r["ok_third_party"], r["ok_all_changes"]) == (False, True, True)     # 114.40 = 104 x 1.10
    assert (r["other_change_orders"], r["everything_else"], r["growth"]) == (D("6.00"), D("4.40"), D("14.40"))
    assert pc.budgets(dict(award=D(100), change_orders=D(0), third_party=None, paid=D(90)))["under_award"] is False
    assert pc.budgets(dict(award=D(100), change_orders=D(0), third_party=None, paid=D("89.99")))["under_award"] is True
    assert r["under_award"] is False and pc.budgets(
        dict(award=D(100), change_orders=D(0), third_party=None, paid=D(1)))["ok_third_party"] is None


# ---- the log ----

def test_every_change_is_logged_and_every_column_labeled(tmp_path):
    t = tables(tmp_path, ("030117", OLD, [old_row()]), ("090123", NEW, [new_row(award=5447354.4000000004)], {"hide": [3]}))
    log = completed_log.change_log(t)
    seen = log.groupby("rule")["rows"].sum()
    assert seen["Contract ID rebuilt"] == 1 and seen["Hidden row used"] == 1
    assert seen["Third-party change orders left blank"] == 1 and seen["Place text standardized"] == 1
    assert set(completed_log.column_guide(t).origin) == {"TxDOT, unchanged", "Calculated by us"}
    with pytest.raises(KeyError):
        completed_log.column_guide({"contracts": t["contracts"].assign(mystery=1)})


# ---- the checks catch planted faults ----

@pytest.fixture
def good(tmp_path):
    preserved = load(tmp_path, ("090123", NEW, [new_row()]),
                     ("030124", NEW, [new_row(), new_row("0005-05-005", datetime(2024, 5, 1), paid=100.0)]))
    return preserved, pc.read_all(preserved), pc.clean(pc.read_all(preserved))


def test_checks_pass_on_good_tables(good):
    preserved, received, t = good
    rows = pc.every_row(t)
    results = [cc.reconcile(received, t), cc.unchanged(preserved, t), cc.schema(t), cc.dates(rows), cc.full_years(rows),
               cc.third_party_blank(rows), cc.bridge(t["contracts"])]
    assert {c.status for c in results} == {"PASS"}, results


def changed(t, table, column, value):
    copy = {k: v.copy() for k, v in t.items()}
    copy[table].at[0, column] = value
    return copy


def test_checks_catch_planted_faults(good):
    preserved, received, t = good
    lost = t | {"superseded_rows": t["superseded_rows"].iloc[:0]}
    assert cc.reconcile(received, lost).status == "FAIL"
    assert cc.unchanged(preserved, lost).status == "FAIL"
    assert cc.unchanged(preserved, changed(t, "contracts", "txdot_amount_paid", "1")).status == "FAIL"
    for column, value in (("contract", "1-2-3"), ("district", "MARS"), ("award", D("1.234")), ("paid", 1.0)):
        assert cc.schema(changed(t, "contracts", column, value)).status == "FAIL", column
    twice = t | {"contracts": pd.concat([t["contracts"]] * 2, ignore_index=True)}
    assert cc.schema(twice).status == "FAIL"
    assert cc.bridge(changed(t, "contracts", "everything_else", D("0.01"))["contracts"]).status == "FAIL"
    rows = pc.every_row(t)
    assert cc.dates(rows.assign(finished=date(2020, 1, 1))).status == "FAIL"
    assert cc.third_party_blank(rows.assign(third_party=None)).status == "FAIL"
    only_late = rows[~((rows.contract == "0001-02-003") & rows.raw_file.str.contains("030124"))]
    assert cc.full_years(only_late).status == "FAIL"
    assert cc.one_row_per_file(pd.concat([rows, rows])).status == "FAIL"
    assert cc.one_row_per_file(rows).status == "PASS"
    assert cc.file_sizes(rows).status == "FAIL"                         # two or three rows is far too few
    assert cc.row_change(100, 79).status == "FAIL" and cc.row_change(100, 90).status == "PASS"
    assert cc.row_change(100, None).status == "NOT YET"


def test_tie_out_needs_the_right_figure_and_a_confirmed_source(good):
    rows = pc.every_row(good[2])
    want = dict(fiscal_year=2024, budget="third_party", published_percent="50.00", confirmed_on_txdot=None, note="not seen")
    assert cc.tieout(rows, want).status == "NOT YET"                    # 115 is over 104 x 1.10; the other passes
    assert cc.tieout(rows, want | {"confirmed_on_txdot": "Dec 24, 2026"}).status == "PASS"
    assert cc.tieout(rows, want | {"published_percent": "50.01", "confirmed_on_txdot": "x"}).status == "FAIL"


def match(*pairs):
    t = pd.DataFrame([dict(contract=c, letting_id=c, bid_total=b, award=D(a)) for c, a, b in pairs])
    return t.assign(difference=t.award - t.bid_total.map(D))


def test_only_the_known_award_gap_may_fail():
    known = ("0500-01-155", "709916.99", "709916.95")
    fine = ("0001-02-003", "5.00", "5.00")
    status = lambda m: cc.load_status([cc.award_check(m)], m)
    assert cc.award_check(match(fine)).status == "PASS" and status(match(fine)) == "passed"
    assert cc.award_check(match(fine, known)).status == "FAIL" and status(match(fine, known)) == "provisional"
    assert status(match(known, ("0001-02-003", "5.01", "5.00"))) == "stopped"
    assert status(match(("0500-01-155", "9709916.99", "709916.95"))) == "stopped"       # not the known gap
    other = cc.Check("Schema", "FAIL", "")
    assert cc.load_status([other], match(fine)) == "stopped"


def test_notes_figures_are_compared_at_the_precision_they_were_written():
    table = completed_report.compare([("a", "95.1", D("95.0861")), ("b", "164", 163)])
    assert table.result.tolist() == ["matches", "DIFFERS"]


# ---- the real files ----

real = pytest.mark.skipif(not (pr.RAW / "txdot_completed").exists(), reason="the downloads are only on the owner's computer")


@pytest.fixture(scope="module")
def all_tables():
    """The first 19 files only: later files may move a contract to another year."""
    return pc.clean(pc.read_all([(t, e) for t, e in pr.preserve() if e["downloaded_at"] < "2026-12-24"]))


@real
def test_second_reader_agrees_and_notices_a_changed_cell(tmp_path):
    preserved = pr.preserve()[:1]
    assert cc.second_reader(preserved).status == "PASS"
    table = tmp_path / "x.cells.csv.gz"
    cells = pd.read_csv(preserved[0][0], dtype=str, keep_default_na=False)
    cells.loc[cells.column.eq("F") & cells.row.eq("4"), "stored"] = "1"
    cells.to_csv(table, index=False)
    assert cc.second_reader([(table, preserved[0][1])]).status == "FAIL"


GOLDEN = json.loads(completed_golden.GOLDEN.read_text())


@real
@pytest.mark.parametrize("golden", GOLDEN["contracts"], ids=lambda g: g["contract"])
def test_parser_reproduces_the_golden_contracts(all_tables, golden):
    r = all_tables["contracts"].set_index("contract").loc[golden["contract"]]
    assert (r.raw_file, r.raw_row) == (f"txdot_completed/{golden['file']}", golden["row"])
    assert (r.finished.isoformat(), str(r.award), str(r.change_orders), str(r.paid)) == (
        golden["final_date"], golden["award"], golden["change_orders"], golden["paid"])
    assert (None if r.third_party is None else str(r.third_party)) == golden["third_party"]
    for ours, theirs in (("award", "award"), ("third_party", "award + third-party changes"),
                         ("all_changes", "award + all changes")):
        base, over = r[f"budget_{ours}"], golden["percent_over"][theirs]
        assert (base is None) == (over is None)
        if base is not None:
            assert pc.rate(r.paid - base, base) == D(over)
            assert r[f"ok_{ours}"] == (D(over) <= 10)


def test_the_owner_confirmed_the_golden_contracts():
    if GOLDEN["confirmed_by_owner"] is None:
        pytest.skip("a draft until the owner compares it with TxDOT's Excel files")


@real
def test_the_three_budgets_on_the_real_files(all_tables):
    """The figures the owner approved the plan on."""
    c = all_tables["contracts"]
    three = c[c.third_party.notna()]
    assert [pc.score(three, b) for b in ("award", "third_party", "all_changes")] == [
        (2581, 3354), (2595, 3354), (3157, 3354)]
    assert set(three.fiscal_year) == {2023, 2024, 2025, 2026}
